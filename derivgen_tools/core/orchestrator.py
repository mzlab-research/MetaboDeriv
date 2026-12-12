import os
import re
import sys
import pandas as pd
import sqlite3
import json
from concurrent.futures import ProcessPoolExecutor
import rdkit
from rdkit import RDLogger
RDLogger.DisableLog('rdApp.*')

from .database_cleaner import MetaboliteCleaner
from .reaction_engine import DerivatizationEngine
from .visualizer import DerivVisualizer
from .storage_manager import StorageManager
from .manager import ConfigurationManager
from .project_manager import ProjectManager
from .naming import (
    build_derivative_id,
    extract_reagents_summary,
    format_derivative_name,
    infer_export_adduct,
)

def _parallel_clean(smi):
    """Static helper for multiprocessing cleaning."""
    cleaner = MetaboliteCleaner()
    return cleaner.clean_smiles(smi)

# Global worker engine to prevent massive initialization overhead
_worker_engine = None

def _parallel_react(args):
    """Static helper for multiprocessing reaction. Uses a singleton engine per core."""
    global _worker_engine
    if _worker_engine is None:
        _worker_engine = DerivatizationEngine()
        
    accession, smiles_clean, rule_spec, max_iters = args
    results = _worker_engine.run_derivatization(smiles_clean, rule_spec, max_iters)
    return accession, results

class Orchestrator:
    """
    The High-Level Controller.
    Coordinates between Cleaning, Reaction Generation, Visualization, and Storage.
    Enhanced with Multiprocessing and Memory-Safe Streaming.
    """
    def __init__(self, workspace_dir):
        self.workspace_dir = workspace_dir
        self.db_dir = os.path.join(workspace_dir, "data")
        self.output_dir = os.path.join(workspace_dir, "outputs")
        
        # Ensure directories exist
        os.makedirs(self.db_dir, exist_ok=True)
        os.makedirs(self.output_dir, exist_ok=True)
        
        # Default database
        self.current_db_name = "HMDB.db"
        self.storage = StorageManager(os.path.join(self.db_dir, self.current_db_name))
        self.config = ConfigurationManager(self.db_dir)
        self.projects = ProjectManager(self.output_dir)
        self.visualizer = DerivVisualizer()

    def _sanitize_db_name(self, db_name):
        base = os.path.basename(str(db_name or "").strip())
        if base.lower().endswith(".db"):
            base = base[:-3]
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._-")
        if not cleaned:
            raise ValueError(f"Invalid database name: {db_name!r}")
        return cleaned + ".db"

    def prepare_target_library(self, target_db_name, source_db_name=None):
        """Creates an isolated copy of the base metabolites DB for Scheme A if needed, then switches to it."""
        target_name = self._sanitize_db_name(target_db_name)
        if target_name == self.current_db_name:
            return self.current_db_name

        source_name = self._sanitize_db_name(source_db_name) if source_db_name else self.current_db_name
        source_path = os.path.join(self.db_dir, source_name)
        target_path = os.path.join(self.db_dir, target_name)

        if not os.path.exists(target_path):
            if os.path.exists(source_path):
                src_conn = sqlite3.connect(source_path)
                dst_conn = sqlite3.connect(target_path)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
            st = StorageManager(target_path)
            st.clear_derivatives()
            st.set_metadata({"base_library": source_name.replace(".db", "")})

        self.current_db_name = target_name
        self.storage = StorageManager(target_path)
        return self.current_db_name

    def switch_database(self, db_name):
        """Switches the active database file."""
        if not db_name.endswith(".db"):
            db_name += ".db"
        
        db_path = os.path.join(self.db_dir, db_name)
        self.current_db_name = db_name
        self.storage = StorageManager(db_path)
        return db_path

    def import_and_clean_database(self, csv_path, target_db="UserImport.db", chunk_size=5000, progress_callback=None):
        """Loads a raw CSV in chunks and reports progress. Saves to target_db."""
        # CRITICAL: Default to UserImport.db to protect HMDB.db, but allow override for built-in build
        self.switch_database(target_db)
        
        # Pre-calculate total rows for better progress tracking
        try:
            total_rows = sum(1 for _ in open(csv_path, 'r', encoding='utf-8', errors='ignore')) - 1
        except:
            total_rows = 1000 # Fallback
            
        self.storage.clear_metabolites()
        total_valid = 0
        first_chunk = True
        
        # Stream the CSV
        reader = pd.read_csv(csv_path, chunksize=chunk_size)
        
        # Leave at least 2 cores free for the OS and UI
        workers = max(1, os.cpu_count() - 2)
        with ProcessPoolExecutor(max_workers=workers) as executor:
            for i, chunk in enumerate(reader):
                # 1. Identify key columns case-insensitively
                col_map = {c.lower(): c for c in chunk.columns}
                smi_col = col_map.get('smiles')
                if not smi_col:
                    continue
                
                # 2. Parallel clean SMILES
                chunk['smiles_clean'] = list(executor.map(_parallel_clean, chunk[smi_col], chunksize=100))
                
                # 3. Map standard names
                rename_map = {}
                if 'accession' in col_map: rename_map[col_map['accession']] = 'accession'
                if 'name' in col_map: rename_map[col_map['name']] = 'name'
                if 'chemical_formula' in col_map: rename_map[col_map['chemical_formula']] = 'formula'
                elif 'formula' in col_map: rename_map[col_map['formula']] = 'formula'
                
                chunk.rename(columns=rename_map, inplace=True)
                chunk['smiles_original'] = chunk[smi_col]
                
                # 4. Handle missing mandatory columns
                if 'accession' not in chunk.columns:
                    chunk['accession'] = [f"ID_{i*chunk_size + j}" for j in range(len(chunk))]
                if 'name' not in chunk.columns:
                    chunk['name'] = chunk['accession']
                if 'formula' not in chunk.columns:
                    chunk['formula'] = "Unknown"
                if 'inchikey' not in chunk.columns:
                    chunk['inchikey'] = ""
                
                valid_chunk = chunk.dropna(subset=['smiles_clean']).drop_duplicates(subset=['smiles_clean'])
                
                # 4b. Calculate exact_mass
                from rdkit import Chem
                from rdkit.Chem import Descriptors
                
                masses = []
                for smi in valid_chunk['smiles_clean']:
                    mass = 0.0
                    if smi:
                        try:
                            mol = Chem.MolFromSmiles(smi)
                            if mol: mass = Descriptors.ExactMolWt(mol)
                        except: pass
                    masses.append(mass)
                valid_chunk['exact_mass'] = masses
                
                # 5. Append to SQLite
                cols = ['accession', 'name', 'formula', 'inchikey', 'smiles_original', 'smiles_clean', 'exact_mass']
                self.storage.save_metabolites(valid_chunk[cols], append=(not first_chunk))
                
                total_valid += len(valid_chunk)
                processed_so_far = (i + 1) * chunk_size
                first_chunk = False
                
                # Report progress
                if progress_callback:
                    progress_callback(processed_so_far, total_rows)
        
        return total_valid

    def _resolve_rule_specs(self, rules_list, selected_targets=None):
        """Resolves reagent names to structured rules while preserving site metadata."""
        from .rules import PRESET_RULES

        specs = []
        for rule_name in rules_list:
            targets = selected_targets.get(rule_name) if selected_targets else None
            preset = PRESET_RULES.get(rule_name)
            if preset:
                target_map = preset.get("targets", {})
                selected = targets or list(target_map)
                specs.extend({
                    "reagent": rule_name, "target": target, "smirks": target_map[target]
                } for target in selected if target in target_map)
                continue

            reagent_info = self.config.get_reagent_info(rule_name)
            if reagent_info:
                rule_map = reagent_info.get("rules", {})
                selected = targets or list(rule_map)
                specs.extend({
                    "reagent": rule_name, "target": target, "smirks": rule_map[target]
                } for target in selected if target in rule_map)
                continue

            specs.append({"reagent": "Custom", "target": "Custom Rule", "smirks": rule_name})
        return specs

    def _resolve_smirks(self, rules_list, selected_targets=None):
        return [spec["smirks"] for spec in self._resolve_rule_specs(rules_list, selected_targets)]

    def preview_derivatization(self, rules_list, selected_targets=None, max_iters=1, limit=100, max_items=10):
        """只读预览:取前 limit 个母体在内存中生成衍生物,**不写库、不清空 derivatives**。
        返回 [{parent_name, parent_smiles, smiles, level, exact_mass, mass_shift}, ...](最多 max_items 条)。"""
        from .reaction_engine import DerivatizationEngine
        processed_rules = self._resolve_rule_specs(rules_list, selected_targets)
        conn = sqlite3.connect(f"file:{self.storage.db_path}?mode=ro", uri=True)
        metabolites = pd.read_sql_query(
            f"SELECT accession, name, smiles_clean FROM metabolites LIMIT {int(limit)}", conn)
        conn.close()
        engine = DerivatizationEngine()
        out = []
        for _, row in metabolites.iterrows():
            for rule_spec in processed_rules:
                try:
                    res = engine.run_derivatization(row['smiles_clean'], rule_spec, max_iters)
                except Exception:
                    continue
                for r in res:
                    trace_json = r.get('reaction_trace_json', '')
                    site_remark = r.get('site_remark', '')
                    inchikey = r.get('inchikey', '')
                    deriv_name = format_derivative_name(
                        row['name'], level=r['level'],
                        reaction_trace_json=trace_json, site_remark=site_remark,
                        inchikey=inchikey, is_derivative=True,
                    )
                    deriv_id = build_derivative_id(
                        row['accession'], level=r['level'],
                        reaction_trace_json=trace_json, site_remark=site_remark,
                        inchikey=inchikey, is_derivative=True,
                    )
                    out.append({"parent_name": row['name'], "parent_accession": row['accession'],
                                "derivative_name": deriv_name, "derivative_id": deriv_id,
                                "reagent": extract_reagents_summary(trace_json, site_remark),
                                "smiles": r['smiles'], "level": r['level'],
                                "formula": r.get('formula', ''), "inchikey": inchikey,
                                "exact_mass": r['exact_mass'], "mass_shift": r['mass_shift'],
                                "site_remark": site_remark,
                                "reaction_trace_json": trace_json})
                if len(out) >= max_items:
                    return out[:max_items]
        return out

    def run_derivatization_workflow(self, rules_list, selected_targets=None, max_iters=2, limit=None,
                                    progress_callback=None, target_db_name=None):
        """Runs reaction engine on metabolites using atomic staged writes (and optional Scheme A target DB)."""
        from datetime import datetime
        source_db = self.current_db_name
        if target_db_name:
            self.prepare_target_library(target_db_name, source_db_name=source_db)

        processed_rules = self._resolve_rule_specs(rules_list, selected_targets)
        self.storage.begin_staged_derivatives()

        # Fetch from SQLite with optional limit
        conn = sqlite3.connect(self.storage.db_path)
        query = "SELECT accession, smiles_clean FROM metabolites"
        if limit:
            query += f" LIMIT {limit}"

        metabolites = pd.read_sql_query(query, conn)
        conn.close()

        total_mols = len(metabolites)
        print(f"Generating derivatized library for {total_mols} molecules...", file=sys.stderr)

        total_generated = 0
        completed_mols = 0
        SUB_CHUNK_SIZE = 100
        workers = max(1, os.cpu_count() - 2)

        try:
            with ProcessPoolExecutor(max_workers=workers) as executor:
                for i in range(0, total_mols, SUB_CHUNK_SIZE):
                    sub_chunk = metabolites.iloc[i : i + SUB_CHUNK_SIZE]
                    tasks = []

                    for _, row in sub_chunk.iterrows():
                        for rule_spec in processed_rules:
                            tasks.append((row['accession'], row['smiles_clean'], rule_spec, max_iters))

                    batch_results = []
                    for accession, results in executor.map(_parallel_react, tasks, chunksize=20):
                        if results:
                            batch_results.append((accession, results))
                            total_generated += len(results)

                    if batch_results:
                        self.storage.save_derivatives_batch(batch_results, table="derivatives_staging")

                    completed_mols += len(sub_chunk)
                    percent = round((completed_mols / total_mols) * 100, 2) if total_mols else 100.0
                    if progress_callback:
                        progress_callback(completed_mols, total_mols)
                    else:
                        msg = {"type": "progress", "current": completed_mols, "total": total_mols, "percent": percent}
                        print(json.dumps(msg))
                        sys.stdout.flush()

            self.storage.commit_staged_derivatives()
            self.storage.set_metadata({
                "base_library": source_db.replace(".db", ""),
                "reagents": list(rules_list or []),
                "selected_targets": selected_targets or {},
                "max_iters": int(max_iters),
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "rdkit_version": rdkit.__version__,
            })
        except Exception:
            self.storage.abort_staged_derivatives()
            raise

        return total_generated

    def save_identification_session(self, data, parameters):
        from datetime import datetime
        payload = {
            "schema_version": 1,
            "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "parameters": parameters,
            "data": data,
        }
        session_path = os.path.join(self.output_dir, "last_identification.json")
        temp_path = os.path.join(self.output_dir, "last_identification.tmp")
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, session_path)
        return {**payload, "path": session_path}

    def load_identification_session(self):
        session_path = os.path.join(self.output_dir, "last_identification.json")
        if not os.path.exists(session_path):
            return None
        with open(session_path, encoding="utf-8") as handle:
            session = json.load(handle)
        if (session.get("schema_version") != 1 or
                not isinstance(session.get("parameters"), dict) or
                not isinstance(session.get("data"), list)):
            raise ValueError("Invalid identification session file")
        return {**session, "path": session_path}

    def export_to_msp(self, target_dir, output_filename="virtual_library.msp"):
        """Exports the generated library from SQLite to NIST MSP format."""
        df = self.storage.get_all_derivatives()
        if df.empty:
            return None
        
        os.makedirs(target_dir, exist_ok=True)
        output_path = os.path.join(target_dir, output_filename)
        with open(output_path, "w", encoding="utf-8") as f:
            for _, row in df.iterrows():
                adduct = infer_export_adduct(
                    formula=row.get("formula", ""),
                    mass_shift=row.get("mass_shift", 0.0),
                    level=row.get("level", 1),
                    reaction_trace_json=row.get("reaction_trace_json", ""),
                    site_remark=row.get("site_remark", ""),
                )
                f.write(f"NAME: {row['derivative_name']}\n")
                f.write(f"DERIVATIVE_ID: {row['derivative_id']}\n")
                f.write(f"PRECURSORMZ: {row['exact_mass']}\n")
                f.write(f"PRECURSORTYPE: {adduct}\n")
                f.write(f"FORMULA: {row['formula']}\n")
                f.write(f"INCHIKEY: {row['inchikey']}\n")
                f.write(f"SMILES: {row['smiles']}\n")
                f.write(
                    f"COMMENT: derivative_id={row['derivative_id']} parent_accession={row['accession']} "
                    f"parent_name={row['parent_name']} reagent={row['reagent']} level={row['level']} "
                    f"mass_shift={row['mass_shift']} derivatization_site={row.get('site_remark', '')}\n"
                )
                f.write("Num Peaks: 0\n")
                f.write("\n")
        return output_path

    def export_to_mvp(self, target_dir):
        """
        Exports the generated library in MVP input format:
        - data.mgf (Precursor information)
        - identifier_to_candidates.json (ID -> SMILES mapping)
        - metadata.tsv (ID, m/z, adduct mapping)
        - library_sirius.csv (SIRIUS / MVP candidates lookup)
        """
        df = self.storage.get_all_derivatives()
        if df.empty:
            return None
        
        os.makedirs(target_dir, exist_ok=True)
        mgf_path = os.path.join(target_dir, "data.mgf")
        json_path = os.path.join(target_dir, "identifier_to_candidates.json")
        tsv_path = os.path.join(target_dir, "metadata.tsv")
        csv_path = os.path.join(target_dir, "library_sirius.csv")
        
        import json
        id_map = {}
        
        with open(mgf_path, "w", encoding="utf-8") as f_mgf, \
             open(tsv_path, "w", encoding="utf-8") as f_tsv, \
             open(csv_path, "w", encoding="utf-8") as f_csv:
            
            # TSV Header (Internal tracking)
            f_tsv.write("identifier\tderivative_name\treagent\tprecursor_mz\tadduct\tformula\tmass_shift\tlevel\tderivatization_site\tparent_accession\tparent_name\tparent_smiles\tproduct_smiles\tinchikey\treaction_trace_json\n")
            
            # CSV Header (For SIRIUS/MVP Pipeline)
            f_csv.write("chemical_formula,inchikey,smiles,name\n")
            
            for _, row in df.iterrows():
                uid = row['derivative_id']
                display_name = row['derivative_name']
                adduct = infer_export_adduct(
                    formula=row.get("formula", ""),
                    mass_shift=row.get("mass_shift", 0.0),
                    level=row.get("level", 1),
                    reaction_trace_json=row.get("reaction_trace_json", ""),
                    site_remark=row.get("site_remark", ""),
                )
                
                # 1. Write MGF block
                f_mgf.write("BEGIN IONS\n")
                f_mgf.write(f"TITLE={uid}\n")
                f_mgf.write(f"PRECURSOR_MZ={row['exact_mass']}\n")
                f_mgf.write(f"ADDUCT={adduct}\n")
                f_mgf.write(f"FORMULA={row['formula']}\n")
                f_mgf.write(f"{row['exact_mass']} 1.0\n")
                f_mgf.write("END IONS\n\n")
                
                # 2. Write TSV line
                f_tsv.write(
                    f"{uid}\t{display_name}\t{row['reagent']}\t{row['exact_mass']}\t{adduct}\t"
                    f"{row['formula']}\t{row['mass_shift']}\t{row['level']}\t{row.get('site_remark', '')}\t"
                    f"{row['accession']}\t{row['parent_name']}\t{row['parent_smiles']}\t{row['smiles']}\t"
                    f"{row['inchikey']}\t{row.get('reaction_trace_json', '')}\n"
                )
                
                # 3. Write CSV line (SIRIUS/MVP Format)
                safe_name = f'"{display_name}"' if ',' in display_name else display_name
                f_csv.write(f"{row['formula']},{row['inchikey']},{row['smiles']},{safe_name}\n")
                
                # 4. Update JSON map
                id_map[uid] = [row['smiles']]
        
        with open(json_path, "w", encoding="utf-8") as f_json:
            json.dump(id_map, f_json, indent=4)
            
        return target_dir

    def export_to_csv(self, target_dir, output_filename=None):
        """Exports the generated derivatized library to a clean UTF-8-SIG CSV table."""
        df = self.storage.get_all_derivatives()
        if df.empty:
            return None
        os.makedirs(target_dir, exist_ok=True)
        stem = self.current_db_name.replace(".db", "")
        fname = output_filename or f"{stem}_derivatives.csv"
        out_path = os.path.join(target_dir, fname)
        out_df = df[[
            "derivative_id", "derivative_name", "accession", "parent_name",
            "reagent", "level", "site_remark", "formula", "exact_mass",
            "mass_shift", "smiles", "inchikey", "parent_smiles",
            "reaction_trace_json", "id",
        ]].rename(columns={
            "accession": "parent_accession",
            "level": "derivatization_level",
            "site_remark": "derivatization_sites",
            "smiles": "derivative_smiles",
            "inchikey": "derivative_inchikey",
            "id": "row_id",
        })
        out_df.to_csv(out_path, index=False, encoding="utf-8-sig")
        return out_path

    def export_to_sdf(self, target_dir, output_filename=None):
        """Exports the generated derivatized library to an SDF file for external chemoinformatics tools."""
        from rdkit import Chem
        df = self.storage.get_all_derivatives()
        if df.empty:
            return None
        os.makedirs(target_dir, exist_ok=True)
        stem = self.current_db_name.replace(".db", "")
        fname = output_filename or f"{stem}_derivatives.sdf"
        out_path = os.path.join(target_dir, fname)
        writer = Chem.SDWriter(out_path)
        try:
            for _, row in df.iterrows():
                mol = Chem.MolFromSmiles(str(row["smiles"]))
                if mol is None:
                    continue
                mol.SetProp("_Name", str(row["derivative_name"]))
                mol.SetProp("Derivative_ID", str(row["derivative_id"]))
                mol.SetProp("Derivative_Name", str(row["derivative_name"]))
                mol.SetProp("HMDB_ID", str(row["accession"] or ""))
                mol.SetProp("Parent_Name", str(row["parent_name"] or ""))
                mol.SetProp("Reagent", str(row.get("reagent") or ""))
                mol.SetProp("Derivatization_Level", str(row["level"]))
                mol.SetProp("Level", str(row["level"]))
                mol.SetProp("Formula", str(row["formula"] or ""))
                mol.SetProp("Exact_Mass", str(row["exact_mass"]))
                mol.SetProp("Mass_Shift", str(row["mass_shift"]))
                mol.SetProp("Derivatization_Site", str(row.get("site_remark") or ""))
                mol.SetProp("Reaction_Trace_JSON", str(row.get("reaction_trace_json") or ""))
                mol.SetProp("Parent_SMILES", str(row.get("parent_smiles") or ""))
                mol.SetProp("Derivative_SMILES", str(row["smiles"] or ""))
                mol.SetProp("InChIKey", str(row.get("inchikey") or ""))
                writer.write(mol)
        finally:
            writer.close()
        return out_path

    def export_db_snapshot(self, target_dir, output_filename=None):
        """Safely backs up the current SQLite library via sqlite3.backup() for sharing/reuse."""
        os.makedirs(target_dir, exist_ok=True)
        stem = self.current_db_name.replace(".db", "")
        fname = output_filename or f"{stem}_snapshot.db"
        out_path = os.path.join(target_dir, fname)
        src = sqlite3.connect(self.storage.db_path)
        dst = sqlite3.connect(out_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return out_path

    def get_comparison_image(self, parent_smi, product_smi):
        """Generates an SVG for the UI."""
        return self.visualizer.get_comparison_svg(parent_smi, product_smi)

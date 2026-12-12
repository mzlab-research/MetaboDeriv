import sys
import os
import json
import traceback
import tempfile
import importlib

from core.orchestrator import Orchestrator

def send_progress(current, total):
    """Helper to send progress updates as JSON to stdout."""
    msg = {
        "type": "progress",
        "current": current,
        "total": total,
        "percent": round((current / total) * 100, 2) if total > 0 else 0
    }
    print(json.dumps(msg))
    sys.stdout.flush()

def main():
    """
    Entry point for the Tauri Sidecar.
    Maintains state and handles JSON RPC-style commands.
    """
    import multiprocessing
    is_main_process = multiprocessing.current_process().name == 'MainProcess'

    # 1. Detect base directory for PERSISTENT storage (next to EXE)
    if getattr(sys, 'frozen', False):
        # Running as a PyInstaller bundle: base_dir is the permanent EXE location
        base_dir = os.path.dirname(sys.executable)
        # bundle_dir is the temporary extraction folder for internal resources
        bundle_dir = getattr(sys, '_MEIPASS', base_dir)
    else:
        # Running as a normal script in development
        base_dir = os.path.dirname(os.path.abspath(__file__))
        bundle_dir = base_dir

    # 3. AUTO-UNPACK: If running as EXE, check if we need to extract bundled databases
    if getattr(sys, 'frozen', False) and is_main_process:
        import shutil
        import glob
        import sqlite3
        # Look for built-in .db files inside the internal bundle
        bundled_dbs = glob.glob(os.path.join(bundle_dir, "data", "*.db"))
        for bdb in bundled_dbs:
            target = os.path.join(base_dir, "data", os.path.basename(bdb))
            
            # Check if we need to refresh the database
            needs_unpack = not os.path.exists(target)
            
            if not needs_unpack:
                # INTEGRITY CHECK: Only refresh if database is genuinely corrupt or has 0 rows in metabolites
                try:
                    conn = sqlite3.connect(target)
                    count = conn.execute("SELECT COUNT(*) FROM metabolites").fetchone()[0]
                    # Also check if it contains custom derivatives so we don't wipe user workspace
                    has_derivs = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='derivatives'").fetchone()[0] > 0
                    if has_derivs:
                        deriv_count = conn.execute("SELECT COUNT(*) FROM derivatives").fetchone()[0]
                    else:
                        deriv_count = 0
                    conn.close()
                    
                    db_name = os.path.basename(bdb)
                    # If target metabolites table has 0 rows, it's corrupt
                    if count == 0:
                        needs_unpack = True
                        print(f"DEBUG: Local {db_name} is empty, forcing refresh.", file=sys.stderr)
                except Exception:
                    needs_unpack = True
            
            if needs_unpack:
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.copy2(bdb, target)
                    print(f"DEBUG: Unpacked/Refreshed bundled database {os.path.basename(bdb)}", file=sys.stderr)
                except Exception as e:
                    print(f"DEBUG: Failed to unpack {bdb}: {e}", file=sys.stderr)

    # 2. Setup Orchestrator in the persistent directory
    if is_main_process:
        orch = Orchestrator(base_dir)

        # Signal to Tauri that the backend is ready
        print(json.dumps({"status": "ready", "message": "DerivGen Engine Initialized"}))
        sys.stdout.flush()
        
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
                cmd = request.get("command")
                params = request.get("params", {})
                response = None

                if cmd == "import_db":
                    count = orch.import_and_clean_database(
                        params.get("path"), 
                        progress_callback=send_progress
                    )
                    response = {"status": "success", "count": count}
                
                elif cmd == "run_reaction":
                    total = orch.run_derivatization_workflow(
                        params.get("rules", []), 
                        selected_targets=params.get("selected_targets", {}),
                        max_iters=params.get("max_iters", 2),
                        limit=params.get("limit"),
                        progress_callback=send_progress,
                        target_db_name=params.get("target_db_name"),
                    )
                    response = {"status": "success", "total": total, "current_db": orch.current_db_name}
                
                elif cmd == "add_custom_reagent":
                    orch.config.add_reagent(
                        params.get("name"),
                        params.get("targets"),
                        params.get("rules"),
                        description=params.get("description"),
                        ms2_context=params.get("ms2_context"),
                    )
                    response = {"status": "success"}
                    
                elif cmd == "preview_reaction":
                    # 只读预览:不写库、不清空 derivatives
                    items = orch.preview_derivatization(
                        params.get("rules", []),
                        selected_targets=params.get("selected_targets", {}),
                        max_iters=params.get("max_iters", 1),
                        limit=params.get("limit", 100),
                        max_items=params.get("max_items", 10))
                    response = {"status": "success", "data": items}

                elif cmd == "get_deriv_status":
                    response = {"status": "success", "db": orch.current_db_name,
                                **orch.storage.get_derivative_status()}

                elif cmd == "delete_custom_reagent":
                    success = orch.config.delete_reagent(params.get("name"))
                    if success:
                        response = {"status": "success"}
                    else:
                        response = {"status": "error", "message": "Reagent not found or cannot be deleted."}
                
                elif cmd == "add_custom_fg":
                    orch.config.add_functional_group(
                        params.get("name"),
                        params.get("smarts")
                    )
                    response = {"status": "success"}

                elif cmd == "get_db_info":
                    import sqlite3
                    target_db = params.get("name", orch.current_db_name)
                    if not target_db.endswith(".db"): target_db += ".db"
                    db_path = os.path.join(orch.db_dir, target_db)
                    
                    count = 0
                    if os.path.exists(db_path):
                        try:
                            conn = sqlite3.connect(db_path)
                            count = conn.execute("SELECT COUNT(*) FROM metabolites").fetchone()[0]
                            conn.close()
                        except:
                            pass
                    response = {"status": "success", "count": count, "name": target_db}

                elif cmd == "list_databases":
                    import glob
                    from core.storage_manager import StorageManager
                    db_files = sorted(glob.glob(os.path.join(orch.db_dir, "*.db")))
                    databases = []
                    for f in db_files:
                        name = os.path.basename(f)
                        try:
                            info = StorageManager.inspect_db_summary(f)
                        except Exception:
                            continue
                        meta = info.get("metadata") or {}
                        databases.append({
                            "name": name.replace(".db", ""),
                            "count": info["metabolites"],
                            "derivatives_count": info["derivatives"],
                            "reagents": meta.get("reagents") or [],
                            "max_iters": meta.get("max_iters"),
                            "generated_at": meta.get("generated_at") or "",
                            "base_library": meta.get("base_library") or "",
                        })
                    response = {"status": "success", "databases": databases}

                elif cmd == "select_database":
                    db_name = params.get("name")
                    orch.switch_database(db_name)
                    response = {"status": "success", "current": orch.current_db_name}

                elif cmd == "get_preset_rules":
                    from core.rules import list_rules
                    presets = list_rules()
                    customs_raw = orch.config.list_all().get("reagents", {})
                    customs = []
                    for name, info in customs_raw.items():
                        if any(p['name'] == name for p in presets):
                            continue
                        customs.append({
                            "name": name,
                            "description": info.get("description", "User-defined custom reagent."),
                            "targets": info.get("targets", ["Custom"]),
                            "rules": info.get("rules", {}),
                            "ms2_context": info.get("ms2_context"),
                            "is_custom": True
                        })
                    response = {"status": "success", "data": {"reagents": presets + customs}}

                elif cmd == "get_results":
                    if "page" in params or "page_size" in params:
                        page_data = orch.storage.get_derivatives_page(
                            page=params.get("page", 0),
                            page_size=params.get("page_size", 50),
                            search=params.get("search", ""),
                            level=params.get("level"),
                        )
                        response = {
                            "status": "success",
                            "db": orch.current_db_name,
                            "metadata": orch.storage.get_metadata(),
                            "data": page_data["rows"],
                            **page_data,
                        }
                    else:
                        df = orch.storage.get_all_derivatives()
                        response = {"status": "success", "db": orch.current_db_name, "data": df.to_dict(orient="records")}
                
                elif cmd == "get_image":
                    svg = orch.get_comparison_image(params.get("parent_smi"), params.get("product_smi"))
                    response = {"status": "success", "svg": svg}

                elif cmd == "get_fragment_highlight":
                    # ★ 碎片↔结构高亮联动：kind=tag/loss/semantic，
                    #   试剂报告离子走确定性 SMARTS；中性丢失/语义行走官能团
                    #   SMARTS 多位点全高亮（解释性标注，非断言断裂位点）。
                    smi = params.get("smiles")
                    kind = params.get("kind", "semantic")
                    label = params.get("label")
                    mz = params.get("mz")
                    if not smi:
                        response = {"status": "error", "message": "SMILES required"}
                    else:
                        hl = orch.visualizer.get_fragment_highlight_svg(smi, kind, label=label, mz=mz)
                        if hl is None:
                            response = {"status": "error", "message": "Invalid SMILES"}
                        else:
                            # 回带命令名与请求键，供前端校验高亮响应内容。
                            response = {"status": "success", "command": "get_fragment_highlight",
                                        "req_kind": kind, "req_mz": mz, **hl}
                    
                elif cmd == "export_library":
                    fmt = params.get("format", "msp").lower()
                    out_dir = params.get("target_dir", os.path.join(base_dir, "outputs"))

                    if fmt == "msp":
                        path = orch.export_to_msp(out_dir)
                    elif fmt == "mvp":
                        path = orch.export_to_mvp(out_dir)
                    elif fmt == "csv":
                        path = orch.export_to_csv(out_dir)
                    elif fmt == "sdf":
                        path = orch.export_to_sdf(out_dir)
                    elif fmt == "db":
                        path = orch.export_db_snapshot(out_dir)
                    else:
                        path = None
                    if path:
                        response = {"status": "success", "path": path, "format": fmt}
                    else:
                        response = {"status": "error", "message": f"No derivatives to export or unsupported format: {fmt}"}

                elif cmd == "get_csv_columns":
                    import pandas as pd
                    csv_path = params.get("path")
                    if os.path.exists(csv_path):
                        df = pd.read_csv(csv_path, nrows=0)
                        response = {"status": "success", "columns": list(df.columns)}
                    else:
                        response = {"status": "error", "message": f"File not found: {csv_path}"}

                elif cmd == "run_identification":
                    # LAZY IMPORT to prevent crash if scikit-learn is missing
                    from core.identi_engine import IdentificationEngine
                    import pandas as pd
                    peak_path = params.get("peak_table")
                    mgf_path = params.get("mgf_path")
                    db_mode = params.get("db_mode", "hybrid")
                    ion_mode = params.get("mode", "pos")
                    ppm_tol = params.get("ppm_tol", 15)
                    ms2_tol = params.get("ms2_tol", 20)
                    mapping = params.get("mapping")
                    # P1：MS2 排序方法可选（ms2agent / matcher / ms1）
                    ms2_method = params.get("ms2_method", "ms2agent")
                    ms2agent_options = params.get("ms2agent_options")
                    reagent_hint = params.get("reagent")
                    if not reagent_hint and db_mode != "original":
                        lib_reagents = (orch.storage.get_metadata() or {}).get("reagents") or []
                        if len(lib_reagents) == 1:
                            reagent_hint = lib_reagents[0]
                    custom_reagents = orch.config.list_all().get("reagents", {})

                    if not os.path.exists(peak_path):
                        response = {"status": "error", "message": "Peak table file not found"}
                    else:
                        identi = IdentificationEngine(orch.storage.db_path)
                        df_peaks = pd.read_csv(peak_path)
                        raw_results = identi.run_identification(
                            df_peaks, mgf_path=mgf_path, mode=ion_mode, db_mode=db_mode,
                            ppm_tol=ppm_tol, ms2_tol=ms2_tol, manual_mapping=mapping,
                            ms2_method=ms2_method, ms2agent_options=ms2agent_options,
                            custom_reagents=custom_reagents, reagent_hint=reagent_hint,
                            progress_callback=send_progress
                        )
                        structured_data = []
                        for i, c in enumerate(raw_results):
                            if c:
                                # 峰级 MS2 有无标记（前端 Data 徽章 / 峰级谱图空态用）
                                _mp = c[0].get("ms2_peaks") or []
                                structured_data.append({
                                    "peak_idx": i,
                                    "mz_exp": c[0].get("mz_exp"),
                                    "has_ms2": len(_mp) > 0,
                                    "n_ms2_peaks": len(_mp),
                                    "candidates": c,
                                    "best_score": c[0].get("total_score", 0),
                                    "count": len(c)
                                })
                        response = {"status": "success", "data": structured_data}
                        session_parameters = {
                            "peak_table": peak_path, "mgf_path": mgf_path,
                            "db_mode": db_mode, "mode": ion_mode,
                            "ppm_tol": ppm_tol, "ms2_tol": ms2_tol,
                            "mapping": mapping, "ms2_method": ms2_method,
                            "ms2agent_options": {
                                "no_scaffold_guard": bool((ms2agent_options or {}).get("no_scaffold_guard", False))
                            },
                            "peak_columns": list(df_peaks.columns),
                            "database": orch.current_db_name,
                        }
                        try:
                            saved = orch.save_identification_session(structured_data, session_parameters)
                            response["session_saved_at"] = saved["saved_at"]
                            response["session_path"] = saved["path"]
                        except Exception as save_error:
                            response["session_save_error"] = str(save_error)
                            print(f"Failed to save identification session: {save_error}", file=sys.stderr)
                        try:
                            proj_meta = orch.projects.save_project(
                                structured_data,
                                session_parameters,
                                name=params.get("project_name"),
                                project_id=params.get("project_id"),
                                run_name=params.get("run_name"),
                            )
                            response["project_id"] = proj_meta["id"]
                            response["project_name"] = proj_meta["name"]
                            response["run_id"] = proj_meta.get("run_id")
                            response["run_name"] = proj_meta.get("run_name")
                        except Exception as proj_error:
                            response["project_save_error"] = str(proj_error)
                            print(f"Failed to save project snapshot: {proj_error}", file=sys.stderr)

                elif cmd == "load_identification":
                    try:
                        response = {"status": "success", "session": orch.load_identification_session()}
                    except Exception as load_error:
                        response = {"status": "error", "message": str(load_error)}
                
                elif cmd == "export_identification":
                    import csv
                    import export_html_reports as ehr
                    from core.naming import resolve_candidate_naming
                    path = params.get("path")
                    data = params.get("data", [])
                    mode = str(params.get("mode") or "full").lower()
                    try:
                        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                            writer = csv.writer(f)
                            if mode == "top1":
                                writer.writerow([
                                    "Peak Index", "Experimental m/z", "Derivative ID", "Candidate Name",
                                    "Parent Name", "HMDB ID", "Reagent", "Derivatization Level",
                                    "Derivatization Site", "Derivative Formula", "Derivative SMILES",
                                    "Derivative InChIKey", "Parent SMILES", "Final Rank (LLM)",
                                    "Confidence", "MS1 Only Score", "Matcher Score", "Combined Score",
                                    "Mass Error (ppm)", "L1 Audit Conflicts", "L2 Fragment Coverage",
                                    "Reaction Trace JSON",
                                ])
                                for peak in data:
                                    peak_idx = peak.get("peak_idx")
                                    mz_exp = peak.get("mz_exp")
                                    metrics = ehr.peak_summary_metrics(peak)
                                    top1 = metrics["top1"] or {}
                                    naming = resolve_candidate_naming(top1)
                                    final_rank = (top1.get("final_rank")
                                        if top1.get("rerank_status") != "fallback" else None)
                                    writer.writerow([
                                        f"Peak_{peak_idx}", mz_exp, naming["derivative_id"], naming["derivative_name"],
                                        naming["parent_name"], top1.get("accession"), naming["reagent"], naming["level"],
                                        top1.get("site_remark"), top1.get("formula"), top1.get("smiles"),
                                        naming["inchikey"], top1.get("parent_smiles"), final_rank,
                                        top1.get("rerank_confidence"), top1.get("ms1_score"), top1.get("ms2_score"),
                                        top1.get("total_score"), top1.get("err_ppm"),
                                        metrics["l1_conflicts"], metrics["l2_coverage"],
                                        top1.get("reaction_trace_json"),
                                    ])
                            else:
                                writer.writerow([
                                    "Peak Index", "Experimental m/z", "Candidate UID", "Deriv ID",
                                    "Derivative ID", "Candidate Name", "Parent Name", "HMDB ID",
                                    "Reagent", "Derivatization Level", "Derivatization Site",
                                    "Derivative Formula", "Derivative SMILES", "Derivative InChIKey",
                                    "Parent SMILES", "Final Rank (LLM)", "Matcher Rank", "Rerank Status",
                                    "Theoretical m/z", "Adduct", "Mass Error (ppm)",
                                    "Isotope Score", "MS1 Only Score", "Matcher Score", "Combined Score",
                                    "L1 Audit Conflicts", "L2 Fragment Coverage", "Reaction Trace JSON",
                                ])
                                for peak in data:
                                    peak_idx = peak.get("peak_idx")
                                    mz_exp = peak.get("mz_exp")
                                    candidates = peak.get("candidates", [])
                                    for cand in candidates:
                                        naming = resolve_candidate_naming(cand)
                                        final_rank = (cand.get("final_rank")
                                            if cand.get("rerank_status") != "fallback" else None)
                                        c_metrics = ehr.peak_summary_metrics(peak, top_candidate=cand)
                                        writer.writerow([
                                            f"Peak_{peak_idx}", mz_exp, cand.get("candidate_uid"), cand.get("deriv_id"),
                                            naming["derivative_id"], naming["derivative_name"], naming["parent_name"],
                                            cand.get("accession"), naming["reagent"], naming["level"],
                                            cand.get("site_remark"), cand.get("formula"), cand.get("smiles"),
                                            naming["inchikey"], cand.get("parent_smiles"), final_rank,
                                            cand.get("initial_rank"), cand.get("rerank_status"),
                                            cand.get("mz_theo"), cand.get("adduct"), cand.get("err_ppm"),
                                            cand.get("iso_score"), cand.get("ms1_score"), cand.get("ms2_score"),
                                            cand.get("total_score"),
                                            c_metrics["l1_conflicts"], c_metrics["l2_coverage"],
                                            cand.get("reaction_trace_json"),
                                        ])
                        response = {"status": "success", "path": path, "mode": mode, "ms2_column": "Matcher Score"}
                    except Exception as e:
                        response = {"status": "error", "message": str(e)}

                elif cmd == "validate_reagent":
                    # ★ P3：保存前 RDKit 校验。逐条 SMIRKS 编译 + 示例分子试跑，
                    #   返回逐行 ok/error 与示例产物 SMILES（前端预览用）。
                    from rdkit import Chem
                    from rdkit.Chem import AllChem
                    rules = params.get("rules", {}) or {}
                    EXAMPLES = [
                        ("Tyramine", "NCCc1ccc(O)cc1"),
                        ("Acetic acid", "CC(=O)O"),
                        ("Acetone", "CC(C)=O"),
                        ("Cysteine", "N[C@@H](CS)C(=O)O"),
                        ("Ethanol", "CCO"),
                        ("Acetamide", "CC(N)=O"),
                        ("Methylamine", "CN"),
                        ("Phenol", "Oc1ccccc1"),
                        ("Methyl phosphate", "COP(=O)(O)O"),
                    ]
                    mols = [(n, Chem.MolFromSmiles(s)) for n, s in EXAMPLES]
                    out = []
                    for tname, smirks in rules.items():
                        entry = {"target": tname, "ok": False, "error": None,
                                 "example_parent": None, "example_product": None}
                        try:
                            if not smirks or ">>" not in smirks:
                                raise ValueError("SMIRKS must contain '>>'")
                            # ★ 引擎对非法 SMIRKS 静默跳过（reaction_engine except:continue），
                            #   弹窗模板的 [Tag] 占位符从未真正可跑。校验时把 [Tag] 替换为
                            #   合法占位基团 [CH3] 再编译/试跑，并向前端明示占位语义。
                            has_tag = "[Tag]" in smirks
                            test_smirks = smirks.replace("[Tag]", "[CH3]")
                            rxn = AllChem.ReactionFromSmarts(test_smirks)
                            if rxn is None:
                                raise ValueError("RDKit cannot parse this SMIRKS")
                            rxn.Initialize()
                            if has_tag:
                                entry["tag_placeholder"] = True
                            hit = None
                            for ename, m in mols:
                                if m is None:
                                    continue
                                prods = rxn.RunReactants((m,))
                                if not prods:
                                    continue
                                for p in prods[0]:
                                    try:
                                        Chem.SanitizeMol(p)
                                        hit = (ename, Chem.MolToSmiles(m),
                                               Chem.MolToSmiles(p, canonical=True))
                                        break
                                    except Exception:
                                        continue
                                if hit:
                                    break
                            if hit:
                                entry.update(ok=True, example_parent=hit[1],
                                             example_product=hit[2], example_name=hit[0])
                            else:
                                entry.update(ok=True, warn="parses OK, but no example molecule reacts")
                        except Exception as e:
                            entry["error"] = f"{e.__class__.__name__}: {str(e)[:160]}"
                        out.append(entry)
                    response = {"status": "success", "results": out}

                elif cmd == "match_fragments":
                    # ★ P2：理论特征碎片 × 实测峰 ppm 匹配（全方法通用）。
                    from core.identi_engine import IdentificationEngine
                    smiles = params.get("smiles")
                    peaks = params.get("peaks", []) or []
                    tol = float(params.get("tol", 20))
                    if not smiles:
                        response = {"status": "error", "message": "SMILES required"}
                    else:
                        identi = IdentificationEngine(orch.storage.db_path)
                        frags = identi.generate_theoretical_fragments(smiles)
                        rows = []
                        n_hit = 0
                        for f in frags:
                            tmz = float(f["mz"])
                            best = None
                            for p in peaks:
                                pmz = float(p["mz"]) if isinstance(p, dict) else float(p[0])
                                dppm = (pmz - tmz) / tmz * 1e6
                                if abs(dppm) <= tol and (best is None or abs(dppm) < abs(best[1])):
                                    pint = float(p["intensity"]) if isinstance(p, dict) else float(p[1])
                                    best = (pmz, dppm, pint)
                            if best:
                                n_hit += 1
                            rows.append({"theo_mz": tmz, "annotation": f.get("annotation"),
                                         "obs_mz": best[0] if best else None,
                                         "dppm": round(best[1], 2) if best else None,
                                         "obs_int": best[2] if best else None,
                                         "matched": best is not None})
                        response = {"status": "success", "rows": rows,
                                    "explained": n_hit, "total": len(rows)}

                elif cmd == "get_theoretical_ms2":
                    from core.identi_engine import IdentificationEngine
                    smiles = params.get("smiles")
                    if not smiles:
                        response = {"status": "error", "message": "SMILES required"}
                    else:
                        identi = IdentificationEngine(orch.storage.db_path)
                        fragments = identi.generate_theoretical_fragments(smiles)
                        response = {"status": "success", "fragments": fragments}

                elif cmd == "analyze_candidate_fragments":
                    from core import fragment_analysis as fa
                    smiles = params.get("smiles")
                    formula = params.get("formula") or ""
                    evidence_items = params.get("evidence_items") or []
                    peaks = params.get("peaks", []) or []
                    nominal_mz = params.get("precursor_mz")
                    tol = float(params.get("tol", 20.0))
                    max_solutions = int(params.get("max_solutions", 3))
                    if not smiles:
                        response = {"status": "error", "message": "SMILES required"}
                    else:
                        norm_peaks = [
                            {"mz": float(p["mz"]), "intensity": float(p.get("intensity") or 0.0)}
                            if isinstance(p, dict)
                            else {"mz": float(p[0]), "intensity": float(p[1])}
                            for p in peaks
                        ]
                        if nominal_mz is None and norm_peaks:
                            nominal_mz = max(p["mz"] for p in norm_peaks)
                        precursor_mz = (
                            fa.infer_observed_precursor_mz(norm_peaks, float(nominal_mz))
                            if nominal_mz is not None else 0.0
                        )
                        processed = fa.preprocess_spectrum(norm_peaks, precursor_mz) if norm_peaks else []
                        diagnostic = fa.select_diagnostic_peaks(
                            processed, precursor_mz, top_n=12, high_mass_n=3
                        ) if processed else []
                        diag_out = []
                        explained_direct = 0
                        bg_count = 0
                        matched_mzs = []
                        for peak in diagnostic:
                            sols = fa.enumerate_fragment_hypotheses(
                                smiles, peak["mz"], precursor_mz,
                                max_solutions=max_solutions, ppm=tol,
                            )
                            bg = None if sols else fa.match_reagent_background_ion(peak["mz"], smiles)
                            if sols:
                                explained_direct += 1
                                status_str = "single" if len(sols) == 1 else "ambiguous"
                                matched_mzs.append(round(float(peak["mz"]), 6))
                            elif bg:
                                bg_count += 1
                                status_str = "background"
                            else:
                                status_str = "unmatched"
                            serial_sols = []
                            for sol in sols:
                                s_copy = dict(sol)
                                s_copy["keep_atoms"] = list(sol["keep_atoms"])
                                s_copy["lost_atoms"] = list(sol["lost_atoms"])
                                s_copy["broken_bond_idxs"] = list(sol.get("broken_bond_idxs") or ())
                                serial_sols.append(s_copy)
                            diag_out.append({
                                "peak_id": peak["peak_id"],
                                "mz": peak["mz"],
                                "intensity": peak["intensity"],
                                "relative_intensity": peak["relative_intensity"],
                                "observed_loss": round(precursor_mz - peak["mz"], 6),
                                "status": status_str,
                                "background": bg,
                                "solutions": serial_sols,
                            })

                        l1_audits = []
                        cited_mzs = []
                        if isinstance(evidence_items, list):
                            for item in evidence_items:
                                audit = fa.audit_evidence_item(
                                    smiles, formula, precursor_mz, processed, item, ppm=tol
                                )
                                l1_audits.append(audit)
                                if audit.get("matched_mz") is not None:
                                    cmz = round(float(audit["matched_mz"]), 6)
                                    if cmz not in cited_mzs:
                                        cited_mzs.append(cmz)
                                elif isinstance(item, dict) and item.get("observed_mz") is not None:
                                    try:
                                        cmz = round(float(item["observed_mz"]), 6)
                                        if cmz not in cited_mzs:
                                            cited_mzs.append(cmz)
                                    except (TypeError, ValueError):
                                        pass
                        l1_conflicts = sum(
                            1 for a in l1_audits if a.get("status") in ("conflict", "isotope", "missing")
                        )
                        l1_consistent = sum(1 for a in l1_audits if a.get("status") == "consistent")

                        response = {
                            "status": "success",
                            "command": "analyze_candidate_fragments",
                            "req_smiles": smiles,
                            "precursor_mz": precursor_mz,
                            "summary": {
                                "raw_count": len(norm_peaks),
                                "merged_count": len(processed),
                                "fragment_count": sum(1 for p in processed if p["status"] == "fragment"),
                                "isotope_count": sum(1 for p in processed if p["status"] == "isotope"),
                                "sidelobe_count": sum(1 for p in processed if p["status"] == "sidelobe"),
                                "diagnostic_count": len(diag_out),
                                "explained_direct": explained_direct,
                                "background_count": bg_count,
                                "l1_total": len(l1_audits),
                                "l1_conflicts": l1_conflicts,
                                "l1_consistent": l1_consistent,
                            },
                            "diagnostic_peaks": diag_out,
                            "l1_audits": l1_audits,
                            "cited_mzs": cited_mzs,
                            "matched_mzs": matched_mzs,
                        }

                elif cmd == "render_fragment_solution":
                    from core import fragment_analysis as fa
                    solution = params.get("solution")
                    size = params.get("size") or [560, 320]
                    if not isinstance(solution, dict) or not solution.get("smiles"):
                        response = {"status": "error", "message": "Valid solution object with smiles required"}
                    else:
                        svg = fa.fragment_hypothesis_svg(solution, size=(int(size[0]), int(size[1])))
                        response = {
                            "status": "success",
                            "command": "render_fragment_solution",
                            "svg": svg,
                            "solution_key": params.get("solution_key"),
                        }

                elif cmd == "export_html_reports":
                    from pathlib import Path
                    import export_html_reports as ehr
                    out_dir = Path(
                        params.get("output_dir") or os.path.join(orch.output_dir, "identification_reports")
                    )
                    peak_indices = params.get("peak_indices")
                    project_name = params.get("project_name")
                    data = params.get("data")
                    if data is None:
                        session = orch.load_identification_session()
                        if not session or not session.get("data"):
                            response = {"status": "error", "message": "No identification results available to export."}
                        else:
                            paths = ehr.export_identification_reports(
                                os.path.join(orch.output_dir, "last_identification.json"),
                                out_dir,
                                visualizer=orch.visualizer,
                                peak_indices=peak_indices,
                                project_name=project_name,
                            )
                            response = {
                                "status": "success",
                                "command": "export_html_reports",
                                "output_dir": str(out_dir),
                                "count": len(paths),
                                "files": [str(p) for p in paths],
                                "index_path": str(out_dir / "index.html") if paths else None,
                            }
                    else:
                        saved_session = orch.load_identification_session() or {}
                        report_params = params.get("parameters") or saved_session.get("parameters") or {
                            "database": orch.current_db_name,
                            "mode": params.get("mode", "pos"),
                            "ppm_tol": params.get("ppm_tol", 15),
                        }
                        saved_at = params.get("saved_at") or saved_session.get("saved_at") or "—"
                        paths = ehr.export_identification_reports(
                            None,
                            out_dir,
                            visualizer=orch.visualizer,
                            peak_indices=peak_indices,
                            project_name=project_name,
                            data_override=data,
                            parameters_override=report_params,
                            saved_at_override=saved_at,
                        )
                        response = {
                            "status": "success",
                            "command": "export_html_reports",
                            "output_dir": str(out_dir),
                            "count": len(paths),
                            "files": [str(p) for p in paths],
                            "index_path": str(out_dir / "index.html") if paths else None,
                        }

                elif cmd == "list_projects":
                    response = {"status": "success", "projects": orch.projects.list_projects()}

                elif cmd == "create_project":
                    proj = orch.projects.create_project(
                        name=params.get("name"),
                        default_library=params.get("default_library", ""),
                        reagent=params.get("reagent", ""),
                        sample_type=params.get("sample_type", ""),
                        instrument=params.get("instrument", ""),
                        default_mode=params.get("default_mode", "pos"),
                        notes=params.get("notes", ""),
                    )
                    response = {"status": "success", "project": proj}

                elif cmd == "update_project":
                    proj = orch.projects.update_project(
                        params.get("project_id"),
                        name=params.get("name"),
                        default_library=params.get("default_library"),
                        reagent=params.get("reagent"),
                        sample_type=params.get("sample_type"),
                        instrument=params.get("instrument"),
                        default_mode=params.get("default_mode"),
                        notes=params.get("notes"),
                    )
                    response = {"status": "success", "project": proj}

                elif cmd == "load_project":
                    proj = orch.projects.load_project(
                        params.get("project_id"),
                        run_id=params.get("run_id"),
                    )
                    if proj is None:
                        response = {"status": "error", "message": "Project not found."}
                    else:
                        response = {"status": "success", "project": proj}

                elif cmd == "load_run":
                    loaded_run = orch.projects.load_run(
                        params.get("project_id"),
                        run_id=params.get("run_id"),
                    )
                    if loaded_run is None:
                        response = {"status": "error", "message": "Project or run not found."}
                    else:
                        response = {"status": "success", **loaded_run}

                elif cmd == "rename_project":
                    meta = orch.projects.rename_project(params.get("project_id"), params.get("name"))
                    response = {"status": "success", "project": meta}

                elif cmd == "delete_project":
                    deleted = orch.projects.delete_project(params.get("project_id"))
                    response = {"status": "success", "deleted": deleted}

                elif cmd == "rename_run":
                    run_meta = orch.projects.rename_run(
                        params.get("project_id"),
                        params.get("run_id"),
                        params.get("name"),
                    )
                    response = {"status": "success", "run": run_meta}

                elif cmd == "delete_run":
                    deleted = orch.projects.delete_run(
                        params.get("project_id"),
                        params.get("run_id"),
                    )
                    response = {"status": "success", "deleted": deleted}

                elif cmd == "export_project_bundle":
                    out_path = orch.projects.export_project_bundle(
                        params.get("path"),
                        project_id=params.get("project_id"),
                        run_id=params.get("run_id"),
                        data=params.get("data"),
                        parameters=params.get("parameters"),
                        name=params.get("name"),
                    )
                    response = {"status": "success", "path": out_path}

                elif cmd == "import_project_bundle":
                    imported = orch.projects.import_project_bundle(params.get("path"))
                    response = {"status": "success", **imported}
                
                elif cmd == "exit":
                    break
                
                else:
                    response = {"status": "error", "message": f"Unknown command: {cmd}"}
                
                # Send the final response
                if response:
                    print(json.dumps(response))
                    sys.stdout.flush()

            except Exception as e:
                print(json.dumps({"status": "error", "message": str(e)}))
                sys.stdout.flush()

if __name__ == "__main__":
    import multiprocessing
    import sys
    import os
    
    # Disable PyTorch JIT to prevent source code reading crashes in PyInstaller
    os.environ["PYTORCH_JIT"] = "0"
    
    multiprocessing.freeze_support()
    
    if "--test-deps" in sys.argv:
        print("Testing all critical dependencies...")
        try:
            import matchms
            import matchms.filtering
            import rdkit
            import rdkit.Chem.MolStandardize
            import multiprocess
            import pathos
            import pulp
            import dgl
            import dgllife
            import chemparse
            import selfies
            import tokenizers
            import torch_geometric
            import torchmetrics
            import yaml
            import ray
            import matplotlib
            import tqdm
            import requests
            import torch
            import pytorch_lightning
            import importlib
            importlib.import_module("dgl.backend.pytorch")
            importlib.import_module("dgl.distributed.optim.pytorch")
            print("ALL DEPENDENCIES LOADED SUCCESSFULLY!")
        except Exception as e:
            import traceback
            print(f"DEPENDENCY TEST FAILED: {e}")
            traceback.print_exc()
        sys.exit(0)

    main()

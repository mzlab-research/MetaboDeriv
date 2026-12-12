import csv
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import pandas as pd


TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))


class ProjectManagerTests(unittest.TestCase):
    def test_migration_multi_run_rename_delete_and_bundle_roundtrip(self):
        from core.project_manager import ProjectManager

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            legacy_payload = {
                "schema_version": 1,
                "saved_at": "2026-12-06T12:00:00+08:00",
                "parameters": {"peak_table": "smoke4_peaks.csv", "database": "HMDB.db", "ms2_method": "ms2agent"},
                "data": [{"peak_idx": 0, "mz_exp": 435.21, "candidates": [{"name": "A"}]}],
            }
            (out_dir / "last_identification.json").write_text(json.dumps(legacy_payload), encoding="utf-8")

            # Also seed an un-migrated v1 project folder alongside legacy last_identification
            pm = ProjectManager(out_dir)
            projects = pm.list_projects()
            self.assertEqual(len(projects), 1)
            self.assertIn("smoke4_peaks_HMDB", projects[0]["name"])
            self.assertEqual(projects[0]["run_count"], 1)

            # Test explicit v1 -> v2 migration
            v1_dir = out_dir / "projects" / "20261206_legacy_v1"
            v1_dir.mkdir(parents=True, exist_ok=True)
            (v1_dir / "project.json").write_text(json.dumps({
                "schema_version": 1,
                "id": "20261206_legacy_v1",
                "name": "Legacy_V1",
                "created_at": "2026-12-06T10:00:00+08:00",
                "updated_at": "2026-12-06T10:00:00+08:00",
                "parameters": {"peak_table": "old.csv", "database": "HMDB.db", "ms2_method": "matcher"},
                "data": [{"peak_idx": 0, "mz_exp": 300.1, "candidates": [{"name": "OldCand"}]}],
            }), encoding="utf-8")
            pm_remigrated = ProjectManager(out_dir)
            v1_loaded = pm_remigrated.load_project("20261206_legacy_v1")
            self.assertEqual(v1_loaded["schema_version"], 2)
            self.assertEqual(len(v1_loaded["runs"]), 1)
            self.assertEqual(v1_loaded["data"][0]["mz_exp"], 300.1)

            # Explicit create_project with rich metadata and 0 runs
            created = pm_remigrated.create_project(
                name="FMP10_Standards",
                default_library="HMDB_FMP-10_L1.db",
                reagent="FMP-10",
                sample_type="Standards",
                instrument="Orbitrap",
                default_mode="pos",
                notes="NCE 20/40/60",
            )
            self.assertEqual(len(created["runs"]), 0)
            loaded_empty = pm_remigrated.load_project(created["id"])
            self.assertEqual(loaded_empty["data"], [])
            self.assertEqual(loaded_empty["default_library"], "HMDB_FMP-10_L1.db")

            # Update metadata
            updated = pm_remigrated.update_project(created["id"], sample_type="Serum / Plasma", notes="Updated NCE 30")
            self.assertEqual(updated["sample_type"], "Serum / Plasma")
            self.assertEqual(updated["notes"], "Updated NCE 30")

            # Add two independent runs under the same project without overwriting each other
            r1 = pm_remigrated.add_run(
                created["id"],
                data=[{"peak_idx": 0, "mz_exp": 371.18, "candidates": [{"name": "B"}]}],
                parameters={"peak_table": "batch1.csv", "database": "HMDB_FMP-10_L1.db", "ms2_method": "matcher", "api_key": "secret-should-strip"},
                run_name="Batch1_Matcher",
            )
            r2 = pm_remigrated.add_run(
                created["id"],
                data=[{"peak_idx": 0, "mz_exp": 399.18, "candidates": [{"name": "C"}, {"name": "D"}]}],
                parameters={"peak_table": "batch2.csv", "database": "HMDB_FMP-10_L1.db", "ms2_method": "ms2agent"},
                run_name="Batch2_MS2Agent",
            )
            loaded_proj = pm_remigrated.load_project(created["id"])
            self.assertEqual(len(loaded_proj["runs"]), 2)
            self.assertEqual(loaded_proj["active_run_id"], r2["run"]["run_id"])
            self.assertEqual(loaded_proj["total_candidates"], 2)

            run1_loaded = pm_remigrated.load_run(created["id"], r1["run"]["run_id"])
            self.assertNotIn("api_key", run1_loaded["run"]["parameters"])
            self.assertEqual(run1_loaded["run"]["data"][0]["mz_exp"], 371.18)

            # Rename & delete run
            renamed_r1 = pm_remigrated.rename_run(created["id"], r1["run"]["run_id"], "Batch1_Renamed")
            self.assertEqual(renamed_r1["name"], "Batch1_Renamed")

            # Export v2 multi-run bundle & re-import as new project
            bundle_path = Path(tmp) / "shared_v2_bundle.json"
            pm_remigrated.export_project_bundle(bundle_path, project_id=created["id"])
            bundle_raw = json.loads(bundle_path.read_text(encoding="utf-8"))
            self.assertEqual(bundle_raw["bundle_type"], "derivgen_project")
            self.assertEqual(bundle_raw["schema_version"], 2)
            self.assertEqual(len(bundle_raw["runs"]), 2)
            for run_item in bundle_raw["runs"]:
                self.assertNotIn("api_key", run_item.get("parameters", {}))

            imported_v2 = pm_remigrated.import_project_bundle(bundle_path)
            self.assertEqual(len(imported_v2["project"]["runs"]), 2)
            self.assertEqual(imported_v2["project"]["instrument"], "Orbitrap")

            # Delete single run preserves the other run
            self.assertTrue(pm_remigrated.delete_run(created["id"], r1["run"]["run_id"]))
            self.assertEqual(len(pm_remigrated.load_project(created["id"])["runs"]), 1)

            # Also accept v1 bundle format
            v1_bundle = Path(tmp) / "legacy_v1_bundle.json"
            v1_bundle.write_text(json.dumps({
                "bundle_type": "derivgen_project",
                "schema_version": 1,
                "name": "Legacy_Bundle",
                "parameters": {"database": "HMDB.db", "mode": "neg"},
                "data": [{"peak_idx": 0, "mz_exp": 250.0, "candidates": [{"name": "X"}]}],
            }), encoding="utf-8")
            imported_v1 = pm_remigrated.import_project_bundle(v1_bundle)
            self.assertEqual(len(imported_v1["project"]["runs"]), 1)
            self.assertEqual(imported_v1["project"]["default_mode"], "neg")

            # Delete project
            self.assertTrue(pm_remigrated.delete_project(imported_v2["meta"]["id"]))

    def test_main_rpc_create_update_list_load_and_cleanup(self):
        reqs = [
            json.dumps({
                "command": "create_project",
                "params": {
                    "name": "__UnitTest_Exp_Project__",
                    "default_library": "HMDB.db",
                    "reagent": "FMP-10",
                    "sample_type": "Standards",
                    "instrument": "Orbitrap",
                    "default_mode": "pos",
                    "notes": "rpc test",
                },
            }),
            json.dumps({"command": "list_projects"}),
        ]
        proc = subprocess.Popen(
            [sys.executable, str(TOOLS / "main.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(TOOLS),
        )
        stdout, stderr = proc.communicate("\n".join(reqs) + '\n{"command":"exit"}\n', timeout=45)
        self.assertEqual(proc.returncode, 0, stderr)
        lines = [json.loads(line) for line in stdout.splitlines() if line.strip().startswith("{")]
        create_res = next(r for r in lines if isinstance(r.get("project"), dict))
        pid = create_res["project"]["id"]

        cleanup_reqs = [
            json.dumps({"command": "update_project", "params": {"project_id": pid, "notes": "rpc updated"}}),
            json.dumps({"command": "load_project", "params": {"project_id": pid}}),
            json.dumps({"command": "delete_project", "params": {"project_id": pid}}),
        ]
        proc2 = subprocess.Popen(
            [sys.executable, str(TOOLS / "main.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(TOOLS),
        )
        stdout2, stderr2 = proc2.communicate("\n".join(cleanup_reqs) + '\n{"command":"exit"}\n', timeout=45)
        self.assertEqual(proc2.returncode, 0, stderr2)
        lines2 = [json.loads(line) for line in stdout2.splitlines() if line.strip().startswith("{")]
        load_res = [r for r in lines2 if isinstance(r.get("project"), dict)][-1]
        self.assertEqual(load_res["project"]["notes"], "rpc updated")
        self.assertTrue(lines2[-1]["deleted"])


class SchemeALibraryAndExportTests(unittest.TestCase):
    def _seed_workspace(self, tmp):
        from core.orchestrator import Orchestrator
        orch = Orchestrator(tmp)
        orch.storage.save_metabolites(pd.DataFrame([
            {
                "accession": "HMDB0000022", "name": "3-Methoxytyramine", "formula": "C9H13NO2",
                "inchikey": "TESTKEY1", "smiles_original": "COc1cc(CCN)ccc1O",
                "smiles_clean": "COc1cc(CCN)ccc1O", "exact_mass": 167.0946,
            },
            {
                "accession": "HMDB0000112", "name": "gamma-Aminobutyric acid", "formula": "C4H9NO2",
                "inchikey": "TESTKEY2", "smiles_original": "NCCCC(=O)O",
                "smiles_clean": "NCCCC(=O)O", "exact_mass": 103.0633,
            },
        ]))
        return orch

    def test_scheme_a_isolated_db_atomic_staging_pagination_and_exports(self):
        from core.storage_manager import StorageManager

        with tempfile.TemporaryDirectory() as tmp:
            orch = self._seed_workspace(tmp)
            # Generate FMP-10 into isolated target library without altering HMDB.db
            n1 = orch.run_derivatization_workflow(
                ["FMP-10"], max_iters=1, target_db_name="HMDB_FMP-10_L1",
                progress_callback=lambda a, b: None,
            )
            self.assertGreater(n1, 0)
            self.assertEqual(orch.current_db_name, "HMDB_FMP-10_L1.db")
            hmdb_summary = StorageManager.inspect_db_summary(Path(tmp) / "data" / "HMDB.db")
            self.assertEqual(hmdb_summary["derivatives"], 0)

            fmp_summary = StorageManager.inspect_db_summary(Path(tmp) / "data" / "HMDB_FMP-10_L1.db")
            self.assertEqual(fmp_summary["derivatives"], n1)
            self.assertEqual(fmp_summary["metadata"]["reagents"], ["FMP-10"])
            self.assertEqual(fmp_summary["metadata"]["max_iters"], 1)

            # Atomic abort preserves existing derivatives
            orch.storage.begin_staged_derivatives()
            orch.storage.abort_staged_derivatives()
            self.assertEqual(orch.storage.get_derivative_status()["derivatives"], n1)

            # Generate 3-NPH from HMDB.db into a separate library -> FMP-10 library stays intact
            orch.switch_database("HMDB")
            n2 = orch.run_derivatization_workflow(
                ["3-NPH"], max_iters=1, target_db_name="HMDB_3-NPH_L1",
                progress_callback=lambda a, b: None,
            )
            self.assertGreater(n2, 0)
            self.assertEqual(
                StorageManager.inspect_db_summary(Path(tmp) / "data" / "HMDB_FMP-10_L1.db")["derivatives"],
                n1,
            )

            # Server-side pagination + search + level filter
            orch.switch_database("HMDB_FMP-10_L1")
            page0 = orch.storage.get_derivatives_page(page=0, page_size=1, search="3-Methoxy", level=1)
            self.assertEqual(len(page0["rows"]), 1)
            self.assertGreaterEqual(page0["total_filtered"], 1)
            self.assertEqual(page0["total_derivatives"], n1)

            # Library exports: CSV, SDF, DB snapshot
            exp_dir = Path(tmp) / "lib_exports"
            csv_path = Path(orch.export_to_csv(str(exp_dir)))
            sdf_path = Path(orch.export_to_sdf(str(exp_dir)))
            db_snap = Path(orch.export_db_snapshot(str(exp_dir)))
            self.assertTrue(csv_path.exists() and csv_path.stat().st_size > 0)
            self.assertTrue(sdf_path.exists() and "HMDB_ID" in sdf_path.read_text(encoding="utf-8"))
            self.assertTrue(db_snap.exists())
            snap_summary = StorageManager.inspect_db_summary(db_snap)
            self.assertEqual(snap_summary["derivatives"], n1)

    def test_identification_exports_top1_full_and_html_index(self):
        session_path = TOOLS / "outputs" / "last_identification.json"
        if not session_path.exists():
            self.skipTest("last_identification.json not present")
        session = json.loads(session_path.read_text(encoding="utf-8"))
        two_peaks = session["data"][:2]

        with tempfile.TemporaryDirectory() as tmp:
            top1_csv = Path(tmp) / "top1.csv"
            full_csv = Path(tmp) / "full.csv"
            html_dir_all = Path(tmp) / "html_all"
            html_dir_one = Path(tmp) / "html_one"

            reqs = [
                json.dumps({"command": "export_identification", "params": {"path": str(top1_csv), "data": two_peaks, "mode": "top1"}}),
                json.dumps({"command": "export_identification", "params": {"path": str(full_csv), "data": two_peaks, "mode": "full"}}),
                json.dumps({"command": "export_html_reports", "params": {"output_dir": str(html_dir_all), "data": two_peaks, "project_name": "SmokeTest"}}),
                json.dumps({"command": "export_html_reports", "params": {"output_dir": str(html_dir_one), "data": two_peaks, "peak_indices": [two_peaks[1]["peak_idx"]]}}),
            ]
            proc = subprocess.Popen(
                [sys.executable, str(TOOLS / "main.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", cwd=str(TOOLS),
            )
            stdout, stderr = proc.communicate("\n".join(reqs) + '\n{"command":"exit"}\n', timeout=45)
            self.assertEqual(proc.returncode, 0, stderr)

            with top1_csv.open(encoding="utf-8-sig", newline="") as handle:
                top1_rows = list(csv.DictReader(handle))
            self.assertEqual(len(top1_rows), 2)
            self.assertIn("L1 Audit Conflicts", top1_rows[0])
            self.assertIn("L2 Fragment Coverage", top1_rows[0])

            with full_csv.open(encoding="utf-8-sig", newline="") as handle:
                full_rows = list(csv.DictReader(handle))
            self.assertGreater(len(full_rows), 2)
            self.assertIn("Candidate UID", full_rows[0])
            self.assertIn("L2 Fragment Coverage", full_rows[0])

            self.assertTrue((html_dir_all / "index.html").exists())
            index_txt = (html_dir_all / "index.html").read_text(encoding="utf-8")
            self.assertIn("SmokeTest", index_txt)
            self.assertIn("Open Report", index_txt)
            self.assertEqual(len(list(html_dir_all.glob("Peak_*.html"))), 2)

            self.assertTrue((html_dir_one / "index.html").exists())
            self.assertEqual(len(list(html_dir_one.glob("Peak_*.html"))), 1)


class DerivativeNamingAndExportTests(unittest.TestCase):
    def test_multisite_isomer_naming_and_stable_ids(self):
        from core.naming import (
            build_derivative_id,
            format_derivative_name,
            infer_export_adduct,
            resolve_candidate_naming,
        )

        trace_o8 = json.dumps([{"step": 1, "reagent": "FMP-10", "target": "Phenolic Hydroxyl", "site_atoms": [{"index": 7, "label": "O8"}]}])
        trace_o10 = json.dumps([{"step": 1, "reagent": "FMP-10", "target": "Phenolic Hydroxyl", "site_atoms": [{"index": 9, "label": "O10"}]}])
        trace_l2 = json.dumps([
            {"step": 1, "reagent": "FMP-10", "target": "Phenolic Hydroxyl", "site_atoms": [{"index": 7, "label": "O8"}]},
            {"step": 2, "reagent": "FMP-10", "target": "Primary Amine", "site_atoms": [{"index": 0, "label": "N1"}]},
        ])
        trace_mixed = json.dumps([
            {"step": 1, "reagent": "FMP-10", "target": "Phenolic Hydroxyl", "site_atoms": [{"index": 7, "label": "O8"}]},
            {"step": 2, "reagent": "Dansyl", "target": "Primary Amine", "site_atoms": [{"index": 0, "label": "N1"}]},
        ])

        n_o8 = format_derivative_name("Dopamine", level=1, reaction_trace_json=trace_o8)
        n_o10 = format_derivative_name("Dopamine", level=1, reaction_trace_json=trace_o10)
        n_l2 = format_derivative_name("Dopamine", level=2, reaction_trace_json=trace_l2)
        n_mix = format_derivative_name("Dopamine", level=2, reaction_trace_json=trace_mixed)

        self.assertEqual(n_o8, "Dopamine [1×FMP-10: Phenolic Hydroxyl@O8]")
        self.assertEqual(n_o10, "Dopamine [1×FMP-10: Phenolic Hydroxyl@O10]")
        self.assertNotEqual(n_o8, n_o10)
        self.assertEqual(n_l2, "Dopamine [2×FMP-10: Phenolic Hydroxyl@O8 + Primary Amine@N1]")
        self.assertEqual(n_mix, "Dopamine [FMP-10: Phenolic Hydroxyl@O8 + Dansyl: Primary Amine@N1]")

        id1 = build_derivative_id("HMDB0000073", level=1, reaction_trace_json=trace_o8, fallback_row_id=1)
        id2 = build_derivative_id("HMDB0000073", level=1, reaction_trace_json=trace_o8, fallback_row_id=99999)
        self.assertEqual(id1, "HMDB0000073_FMP10_L1_O8")
        self.assertEqual(id1, id2)
        self.assertEqual(build_derivative_id("HMDB0000073", level=2, reaction_trace_json=trace_l2), "HMDB0000073_FMP10_L2_O8_N1")

        self.assertEqual(infer_export_adduct(formula="C28H25N2O2+", mass_shift=268.1121, level=1, reaction_trace_json=trace_o8), "[M+C20H14N]+")
        self.assertEqual(infer_export_adduct(formula="C48H38N3O2++", mass_shift=535.2163, level=2, reaction_trace_json=trace_l2), "[M+C40H27N2]++")
        self.assertEqual(infer_export_adduct(formula="C12H15N3O4", mass_shift=135.04, level=1, site_remark="L1 · 3-NPH · Carboxyl · O3"), "[M-H]-")

        legacy_resolved = resolve_candidate_naming({
            "name": "3-Methoxytyramine (Deriv)",
            "accession": "HMDB0000022",
            "source": "derivatives",
            "site_remark": "L1 · FMP-10 · Phenolic Hydroxyl · O12",
            "smiles": "COc1cc(CCN)ccc1Oc1cc(-c2c3ccccc3cc3ccccc23)cc[n+]1C",
        })
        self.assertEqual(legacy_resolved["parent_name"], "3-Methoxytyramine")
        self.assertEqual(legacy_resolved["derivative_name"], "3-Methoxytyramine [1×FMP-10: Phenolic Hydroxyl@O12]")
        self.assertEqual(legacy_resolved["derivative_id"], "HMDB0000022_FMP10_L1_O12")
        self.assertEqual(legacy_resolved["reagent"], "FMP-10")
        self.assertEqual(legacy_resolved["level"], 1)
        self.assertTrue(len(legacy_resolved["inchikey"]) == 27)

    def test_library_and_identification_exports_contain_complete_metadata(self):
        from core.identi_engine import IdentificationEngine
        from core.orchestrator import Orchestrator

        with tempfile.TemporaryDirectory() as tmp:
            orch = Orchestrator(tmp)
            orch.storage.save_metabolites(pd.DataFrame([
                {
                    "accession": "HMDB0000073", "name": "Dopamine", "formula": "C8H11NO2",
                    "inchikey": "VYFYYTLLBUKUHU-UHFFFAOYSA-N",
                    "smiles_original": "NCCc1ccc(O)c(O)c1",
                    "smiles_clean": "NCCc1ccc(O)c(O)c1", "exact_mass": 153.078979,
                }
            ]))
            n_gen = orch.run_derivatization_workflow(
                ["FMP-10"], max_iters=1, target_db_name="HMDB_FMP10_Test",
                progress_callback=lambda a, b: None,
            )
            self.assertEqual(n_gen, 3)

            page = orch.storage.get_derivatives_page(page=0, page_size=10)
            row_names = {r["derivative_name"] for r in page["rows"]}
            row_ids = {r["derivative_id"] for r in page["rows"]}
            self.assertEqual(len(row_names), 3)
            self.assertEqual(len(row_ids), 3)

            exp_dir = Path(tmp) / "exports"
            csv_path = Path(orch.export_to_csv(str(exp_dir)))
            sdf_path = Path(orch.export_to_sdf(str(exp_dir)))
            msp_path = Path(orch.export_to_msp(str(exp_dir)))
            mvp_dir = Path(orch.export_to_mvp(str(exp_dir)))

            with csv_path.open(encoding="utf-8-sig", newline="") as f:
                csv_rows = list(csv.DictReader(f))
            self.assertEqual(len(csv_rows), 3)
            self.assertEqual(len({r["derivative_name"] for r in csv_rows}), 3)
            for col in ("derivative_id", "derivative_name", "parent_accession", "parent_name",
                        "reagent", "derivatization_level", "derivatization_sites",
                        "derivative_smiles", "derivative_inchikey", "parent_smiles", "reaction_trace_json"):
                self.assertIn(col, csv_rows[0])

            sdf_txt = sdf_path.read_text(encoding="utf-8")
            self.assertIn("Derivative_ID", sdf_txt)
            self.assertIn("Dopamine [1×FMP-10: Primary Amine@N1]", sdf_txt)

            msp_txt = msp_path.read_text(encoding="utf-8")
            self.assertIn("PRECURSORTYPE: [M+C20H14N]+", msp_txt)
            self.assertIn("INCHIKEY:", msp_txt)
            self.assertIn("DERIVATIVE_ID: HMDB0000073_FMP10_L1_N1", msp_txt)

            tsv_lines = (mvp_dir / "metadata.tsv").read_text(encoding="utf-8").splitlines()
            self.assertIn("derivative_name", tsv_lines[0].split("\t"))
            self.assertIn("inchikey", tsv_lines[0].split("\t"))

            # Verify IdentificationEngine populates full metadata & export_identification outputs it
            theo_mz = float(csv_rows[0]["exact_mass"])
            peaks = pd.DataFrame([{"mz": theo_mz, "rt": 0.0, "intensity": 1000.0}])
            res = IdentificationEngine(orch.storage.db_path).run_identification(peaks, db_mode="deriv", ms2_method="ms1")
            self.assertEqual(len(res[0]), 3)
            self.assertEqual(len({c["name"] for c in res[0]}), 3)
            self.assertEqual(len({c["derivative_id"] for c in res[0]}), 3)
            self.assertTrue(all(c["level"] == 1 and c["reagent"] == "FMP-10" and c["inchikey"] for c in res[0]))

            top1_out = Path(tmp) / "ident_top1.csv"
            full_out = Path(tmp) / "ident_full.csv"
            for cand in res[0]:
                cand.update(final_rank=1, initial_rank=1, rerank_status="success")
            payload = [{"peak_idx": 0, "mz_exp": theo_mz, "candidates": res[0]}]
            reqs = [
                json.dumps({"command": "export_identification", "params": {"path": str(top1_out), "data": payload, "mode": "top1"}}),
                json.dumps({"command": "export_identification", "params": {"path": str(full_out), "data": payload, "mode": "full"}}),
                json.dumps({"command": "exit"}),
            ]
            proc = subprocess.Popen(
                [sys.executable, str(TOOLS / "main.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", cwd=str(TOOLS),
            )
            _, stderr = proc.communicate("\n".join(reqs) + "\n", timeout=45)
            self.assertEqual(proc.returncode, 0, stderr)
            with top1_out.open(encoding="utf-8-sig", newline="") as f:
                t1 = list(csv.DictReader(f))[0]
            with full_out.open(encoding="utf-8-sig", newline="") as f:
                full = list(csv.DictReader(f))
            for required_col in ("Derivative ID", "Candidate Name", "Parent Name", "Reagent",
                                 "Derivatization Level", "Derivatization Site", "Derivative Formula",
                                 "Derivative SMILES", "Derivative InChIKey", "Parent SMILES", "Reaction Trace JSON"):
                self.assertIn(required_col, t1)
                self.assertIn(required_col, full[0])
            self.assertEqual(len({r["Candidate Name"] for r in full}), 3)


class ReagentContextAndMvpRemovalTests(unittest.TestCase):
    def test_builtin_mvp_removed_from_engine_spec_and_ui(self):
        import pandas as pd
        from core.identi_engine import IdentificationEngine

        self.assertFalse(hasattr(IdentificationEngine, "_run_sirius_mvp_pipeline"))
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "empty.db"
            sqlite3.connect(db_path).close()
            eng = IdentificationEngine(str(db_path))
            with self.assertRaises(ValueError):
                eng.run_identification(
                    pd.DataFrame([{"mz": 300.0, "rt": 1.0, "intensity": 100.0}]),
                    ms2_method="mvp",
                )

        spec_txt = (TOOLS / "derivgen-engine.spec").read_text(encoding="utf-8")
        for forbidden in ("MVP_repo", "C:\\Users\\", "dgl_dir", "tg_dir", "collect_submodules('dgllife')"):
            self.assertNotIn(forbidden, spec_txt)
        self.assertIn("excludes=['torch', 'dgl', 'dgllife'", spec_txt)
        self.assertIn("ms2agent_vendor", spec_txt)

        app_tsx = (TOOLS.parent / "derivgen_ui" / "src" / "App.tsx").read_text(encoding="utf-8")
        self.assertNotIn("Legacy MS2 GNN (MVP)", app_tsx)
        self.assertNotIn('value="mvp"', app_tsx)
        self.assertIn("Benchmark Bundle (MGF/JSON/CSV)", app_tsx)

    def test_dmed_and_dmeda_preset_smirks_reactions(self):
        from rdkit import Chem
        from rdkit.Chem import AllChem, rdMolDescriptors
        from core.rules import PRESET_RULES, get_combined_smirks

        self.assertIn("DMED", PRESET_RULES)
        self.assertIn("DMEDA", PRESET_RULES)

        # DMED + acetic acid -> +70.0895 Da
        dmed_smirks = get_combined_smirks("DMED")[0]
        mol_acid = Chem.MolFromSmiles("CC(=O)O")
        prod_acid = AllChem.ReactionFromSmarts(dmed_smirks).RunReactants((mol_acid,))[0][0]
        Chem.SanitizeMol(prod_acid)
        delta_dmed = rdMolDescriptors.CalcExactMolWt(prod_acid) - rdMolDescriptors.CalcExactMolWt(mol_acid)
        self.assertAlmostEqual(delta_dmed, 70.0895, places=3)

        # DMEDA + allyl isothiocyanate -> +88.1000 Da
        dmeda_smirks = get_combined_smirks("DMEDA")[0]
        mol_itc = Chem.MolFromSmiles("C=CCN=C=S")
        prod_itc = AllChem.ReactionFromSmarts(dmeda_smirks).RunReactants((mol_itc,))[0][0]
        Chem.SanitizeMol(prod_itc)
        delta_dmeda = rdMolDescriptors.CalcExactMolWt(prod_itc) - rdMolDescriptors.CalcExactMolWt(mol_itc)
        self.assertAlmostEqual(delta_dmeda, 88.1000, places=3)

    def test_resolve_reagent_ms2_context_isolation_and_clean_prompts(self):
        from core.rules import FMP_NOTE, resolve_reagent_ms2_context

        # 1. FMP-10 keeps verbatim FMP_NOTE and permanent-charge anchor
        fmp = resolve_reagent_ms2_context(reagent_name="FMP-10", mode="pos")
        self.assertEqual(fmp["reagent"], "FMP-10")
        self.assertEqual(fmp["cache_slug"], "fmp10")
        self.assertTrue(fmp["permanent_charge"])
        self.assertEqual(fmp["likely_ion_forms"], ["[M+C20H14N]+"])
        self.assertEqual(fmp["note"], FMP_NOTE)

        # 2. DMED & DMEDA: clean mechanistic notes, zero FMP leakage, zero test-set counts
        for rname, expected_slug in (("DMED", "dmed"), ("DMEDA", "dmeda")):
            ctx = resolve_reagent_ms2_context(reagent_name=rname, mode="pos")
            self.assertEqual(ctx["reagent"], rname)
            self.assertEqual(ctx["cache_slug"], expected_slug)
            self.assertFalse(ctx["permanent_charge"])
            self.assertEqual(ctx["likely_ion_forms"], ["[M+H]+"])
            for leak in ("FMP-10", "268.1121", "[M+C20H14N]+", "42/43", "43/43", "31/43", "36/36"):
                self.assertNotIn(leak, ctx["note"])
        dmed_ctx = resolve_reagent_ms2_context(reagent_name="DMED", mode="pos")
        self.assertIn(45.0578, dmed_ctx["diagnostic_losses"])
        dmeda_ctx = resolve_reagent_ms2_context(reagent_name="DMEDA", mode="pos")
        self.assertEqual(dmeda_ctx["diagnostic_ions"], [72.0808, 89.1073, 131.0637])

        # 3. 3-NPH negative & positive mode
        nph_neg = resolve_reagent_ms2_context(reagent_name="3-NPH", mode="neg")
        self.assertEqual(nph_neg["likely_ion_forms"], ["[M-H]-"])
        self.assertTrue(nph_neg["cache_slug"].endswith("_neg"))
        self.assertNotIn("FMP-10", nph_neg["note"])
        nph_pos = resolve_reagent_ms2_context(reagent_name="3-NPH", mode="pos")
        self.assertEqual(nph_pos["likely_ion_forms"], ["[M+H]+"])

        # 4. Custom reagent with and without ms2_context
        customs = {
            "MyTag": {
                "description": "Custom amine tag",
                "targets": ["Primary Amine"],
                "rules": {"Primary Amine": "[NX3H2:1]>>[NH:1]C(=O)C"},
            },
            "MyCustomCtx": {
                "description": "Custom sulfonyl tag",
                "targets": ["Phenol"],
                "rules": {},
                "ms2_context": {
                    "permanent_charge": False,
                    "likely_ion_forms": ["[M+H]+"],
                    "diagnostic_ions": [199.0500],
                    "note": "Custom sulfonyl mechanistic hint.",
                },
            },
        }
        c1 = resolve_reagent_ms2_context(reagent_name="MyTag", mode="pos", custom_reagents=customs)
        self.assertEqual(c1["reagent"], "MyTag")
        self.assertIn("MyTag", c1["note"])
        self.assertNotIn("FMP-10", c1["note"])

        c2 = resolve_reagent_ms2_context(
            candidates=[{"source": "derivatives", "reagent": "MyCustomCtx", "adduct": "[M+H]+"}],
            mode="pos",
            custom_reagents=customs,
        )
        self.assertEqual(c2["reagent"], "MyCustomCtx")
        self.assertEqual(c2["note"], "Custom sulfonyl mechanistic hint.")
        self.assertEqual(c2["diagnostic_ions"], [199.05])

        # 5. Native underivatized (Level-0) candidates
        native = resolve_reagent_ms2_context(
            reagent_name="FMP-10",
            mode="pos",
            candidates=[{"source": "metabolites", "derivatization_level": 0, "adduct": "[M+H]+"}],
        )
        self.assertFalse(native["is_derivatized"])
        self.assertEqual(native["cache_slug"], "underivatized")
        self.assertEqual(native["note"], "")
        self.assertEqual(native["likely_ion_forms"], ["[M+H]+"])

    def test_ms2agent_ranker_mass_anchor_cache_isolation_and_config_persistence(self):
        from core.manager import ConfigurationManager
        from core.rules import FMP_NOTE, resolve_reagent_ms2_context
        from core import ms2agent_ranker as ranker

        # Cache path isolation: FMP-10 keeps legacy filenames; others are isolated by slug
        self.assertEqual(ranker._sig_cache_path_for("fmp10", False).name, "signatures.json")
        self.assertEqual(ranker._sig_cache_path_for("fmp10", True).name, "signatures_noguard.json")
        self.assertEqual(ranker._sig_cache_path_for("dmeda", False).name, "signatures_dmeda.json")
        self.assertEqual(ranker._sig_cache_path_for("dmed", True).name, "signatures_dmed_noguard.json")
        self.assertEqual(ranker._sig_cache_path_for("underivatized", False).name, "signatures_underivatized.json")

        # Ensure vendor summaries.normalize_ms_analysis picks up injected mass_anchor fields
        vendor_dir = str(TOOLS / "core" / "ms2agent_vendor")
        if vendor_dir not in sys.path:
            sys.path.insert(0, vendor_dir)
        from casmi_pipeline.summaries import normalize_ms_analysis

        dmeda_ctx = resolve_reagent_ms2_context(reagent_name="DMEDA", mode="pos")
        raw_sig = {"chemical_hints": [FMP_NOTE], "mass_anchor": {"likely_ion_forms": ["[M+C20H14N]+"]}}
        ranker._apply_context_to_ms_sig(raw_sig, dmeda_ctx, parent_mz=250.1073, ion_mode="positive")
        norm_dmeda = normalize_ms_analysis(raw_sig)
        self.assertEqual(norm_dmeda["likely_ion_forms"], ["[M+H]+"])
        self.assertEqual(norm_dmeda["neutral_mass_hypotheses"], [249.1])
        self.assertNotIn(FMP_NOTE, norm_dmeda["chemical_hints"])
        self.assertTrue(any("DMEDA" in h for h in norm_dmeda["chemical_hints"]))

        # Negative mode 3-NPH neutral mass hypothesis = parent_mz + PROTON_MASS
        nph_ctx = resolve_reagent_ms2_context(reagent_name="3-NPH", mode="neg")
        raw_neg = {"chemical_hints": [], "mass_anchor": {}}
        ranker._apply_context_to_ms_sig(raw_neg, nph_ctx, parent_mz=294.1000, ion_mode="negative")
        norm_neg = normalize_ms_analysis(raw_neg)
        self.assertEqual(norm_neg["likely_ion_forms"], ["[M-H]-"])
        self.assertAlmostEqual(norm_neg["neutral_mass_hypotheses"][0], 295.1073, places=4)

        # Rerank query injection strips stale FMP hints and injects active context
        q_row = {
            "spectrumid": "DMEDA_TEST",
            "res_ms_ana": {
                "analysis_row": {
                    "ms_analysis": {"chemical_hints": [FMP_NOTE], "likely_ion_forms": ["[M+C20H14N]+"]},
                    "peak_summary": {"top_fragment_peaks": [{"mz": 131.0637, "relative_intensity": 100.0}]},
                    "normalized_record": {"parent_mz": 250.1073, "ion_mode": "positive"},
                }
            },
        }
        q_out, ms_out = ranker._apply_context_to_rerank_query(q_row, dmeda_ctx)
        self.assertEqual(ms_out["likely_ion_forms"], ["[M+H]+"])
        self.assertEqual(ms_out["neutral_mass_hypotheses"], [249.1])
        self.assertNotIn(FMP_NOTE, ms_out["chemical_hints"])
        self.assertEqual(ms_out["observed_fragment_peaks"][0]["mz"], 131.0637)

        # ConfigurationManager persists optional ms2_context in reagents.json
        with tempfile.TemporaryDirectory() as tmp:
            cm = ConfigurationManager(tmp)
            cm.add_reagent(
                "CustomDMEDA",
                ["Isothiocyanate"],
                {"Isothiocyanate": "[N:1]=[C:2]=[S:3]>>[NH:1][C:2](=[S:3])NCCN(C)C"},
                description="Test custom reagent",
                ms2_context={"permanent_charge": False, "likely_ion_forms": ["[M+H]+"], "note": "Custom note"},
            )
            cm2 = ConfigurationManager(tmp)
            saved = cm2.get_reagent_info("CustomDMEDA")
            self.assertEqual(saved["ms2_context"]["note"], "Custom note")

    def test_custom_reagent_modal_wiring_and_rpc_ms2_context_roundtrip(self):
        modal_txt = (TOOLS.parent / "derivgen_ui" / "src" / "components" / "ReagentModal.tsx").read_text(encoding="utf-8")
        for sym in ("ReagentMs2Context", "diagnostic_ions", "diagnostic_losses", "permanent_charge"):
            self.assertIn(sym, modal_txt)

        app_tsx = (TOOLS.parent / "derivgen_ui" / "src" / "App.tsx").read_text(encoding="utf-8")
        self.assertIn("ms2_context: ms2Context", app_tsx)
        self.assertIn("MS2 Prior", app_tsx)

        test_name = "__TEST_CUSTOM_MS2_CTX_REAGENT__"
        reagents_file = TOOLS / "data" / "config" / "reagents.json"
        existed_before = reagents_file.exists()
        prev_content = reagents_file.read_text(encoding="utf-8") if existed_before else None

        ctx_payload = {
            "permanent_charge": False,
            "likely_ion_forms": ["[M+H]+"],
            "diagnostic_ions": [131.0637],
            "diagnostic_losses": [45.0578],
            "note": "RPC custom reagent mechanistic note.",
        }
        try:
            reqs = [
                json.dumps({
                    "command": "add_custom_reagent",
                    "params": {
                        "name": test_name,
                        "targets": ["Isothiocyanate"],
                        "rules": {"Isothiocyanate": "[N:1]=[C:2]=[S:3]>>[NH:1][C:2](=[S:3])NCCN(C)C"},
                        "description": "RPC round-trip test",
                        "ms2_context": ctx_payload,
                    },
                }),
                json.dumps({"command": "get_preset_rules"}),
                json.dumps({"command": "delete_custom_reagent", "params": {"name": test_name}}),
                json.dumps({"command": "exit"}),
            ]
            proc = subprocess.Popen(
                [sys.executable, str(TOOLS / "main.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", cwd=str(TOOLS),
            )
            stdout, stderr = proc.communicate("\n".join(reqs) + "\n", timeout=45)
            self.assertEqual(proc.returncode, 0, stderr)
            msgs = [json.loads(line) for line in stdout.splitlines() if line.strip().startswith("{")]
            preset_resp = [m for m in msgs if "data" in m and isinstance(m.get("data"), dict) and "reagents" in m["data"]]
            self.assertTrue(preset_resp, stdout)
            reagents_list = preset_resp[-1]["data"]["reagents"]
            matched = [r for r in reagents_list if r.get("name") == test_name]
            self.assertEqual(len(matched), 1)
            self.assertTrue(matched[0].get("is_custom"))
            self.assertEqual(matched[0].get("ms2_context"), ctx_payload)
        finally:
            if existed_before and prev_content is not None:
                reagents_file.write_text(prev_content, encoding="utf-8")
            elif not existed_before and reagents_file.exists():
                reagents_file.unlink()

    def test_legacy_sqlite_schema_without_site_remark_loads_cleanly(self):
        from core.identi_engine import IdentificationEngine

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE metabolites (accession TEXT, name TEXT, formula TEXT, inchikey TEXT, smiles_original TEXT, smiles_clean TEXT, exact_mass REAL)"
            )
            conn.execute(
                "CREATE TABLE derivatives (id INTEGER, parent_accession TEXT, level INTEGER, smiles TEXT, formula TEXT, exact_mass REAL, mass_shift REAL, inchikey TEXT)"
            )
            conn.execute(
                "INSERT INTO metabolites VALUES ('TEST001', 'Acetic acid', 'C2H4O2', 'QTBSBXVTEAMEQO-UHFFFAOYSA-N', 'CC(=O)O', 'CC(=O)O', 60.021129)"
            )
            conn.execute(
                "INSERT INTO derivatives VALUES (1, 'TEST001', 1, 'CC(=O)NCCN(C)C', 'C6H14N2O', 130.110613, 70.089484, 'DUMMYINCHIKEY-UHFFFAOYSA-N')"
            )
            conn.commit()
            conn.close()

            space = IdentificationEngine(str(db_path))._load_search_space("deriv")
            self.assertEqual(len(space), 1)
            self.assertEqual(space[0]["accession"], "TEST001")
            self.assertEqual(space[0]["site_remark"], "")
            self.assertEqual(space[0]["reaction_trace_json"], "")


if __name__ == "__main__":
    unittest.main()

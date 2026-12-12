import importlib
import json
import sys
import unittest
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
SESSION = TOOLS / "outputs" / "last_identification.json"


def fragment_analysis():
    try:
        return importlib.import_module("core.fragment_analysis")
    except ImportError:
        raise AssertionError("core.fragment_analysis API is not implemented")


def saved_peak(index):
    session = json.loads(SESSION.read_text(encoding="utf-8"))
    return session["data"][index]


def raw_peaks(peak):
    return peak["candidates"][0]["ms2_peaks"]


class SpectrumPreprocessingTests(unittest.TestCase):
    def test_peak0_merges_nearby_peaks_and_uses_observed_precursor(self):
        api = fragment_analysis()
        peak = saved_peak(0)
        peaks = raw_peaks(peak)
        precursor = api.infer_observed_precursor_mz(peaks, peak["mz_exp"])
        self.assertAlmostEqual(precursor, 435.2070, places=6)
        processed = api.preprocess_spectrum(peaks, precursor)
        self.assertLess(len(processed), len(peaks))
        base_peak = min(processed, key=lambda item: abs(item["mz"] - 390.1490))
        self.assertAlmostEqual(base_peak["mz"], 390.1490, places=6)
        self.assertGreater(base_peak["source_peak_count"], 1)

    def test_peak0_folds_mplus1_isotope(self):
        api = fragment_analysis()
        peak = saved_peak(0)
        processed = api.preprocess_spectrum(raw_peaks(peak), 435.2070)
        isotope = min(processed, key=lambda item: abs(item["mz"] - 391.1520))
        base_peak = min(processed, key=lambda item: abs(item["mz"] - 390.1490))
        self.assertEqual(isotope["status"], "isotope")
        self.assertEqual(isotope["isotope_of"], base_peak["peak_id"])
        self.assertNotIn(isotope["peak_id"], {p["peak_id"] for p in processed if p["status"] == "fragment"})


class ExactMassTests(unittest.TestCase):
    def test_peak0_base_peak_is_ethylamine_loss_not_co2(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "assign_neutral_loss_formulas"), "neutral-loss formula assignment is missing")
        assignments = api.assign_neutral_loss_formulas(
            435.2070, 390.1490, {"C": 29, "H": 27, "N": 2, "O": 2})
        self.assertTrue(assignments)
        self.assertEqual(assignments[0]["formula"], "C2H7N")
        self.assertNotIn("CO2", {item["formula"] for item in assignments})
        self.assertLess(abs(assignments[0]["error_ppm"]), 1.0)

    def test_tag_h_formula_rejects_peak_outside_high_resolution_tolerance(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "match_ion_formula"), "ionic formula matching is missing")
        accepted = api.match_ion_formula(269.1200, {"C": 20, "H": 15, "N": 1})
        rejected = api.match_ion_formula(269.1080, {"C": 20, "H": 15, "N": 1})
        self.assertIsNotNone(accepted)
        self.assertIsNone(rejected)

    def test_water_loss_has_two_hydrogens(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "assign_neutral_loss_formulas"), "neutral-loss formula assignment is missing")
        assignments = api.assign_neutral_loss_formulas(
            371.1760, 353.1656, {"C": 24, "H": 23, "N": 2, "O": 2})
        self.assertTrue(assignments)
        self.assertEqual(assignments[0]["formula"], "H2O")

    def test_tag_fragment_hypothesis_does_not_subtract_electron_mass_twice(self):
        api = fragment_analysis()
        top1 = candidate(0, "DL-2,5-Dihydrophenylalanine (Deriv)")
        solutions = api.enumerate_fragment_hypotheses(top1["smiles"], 268.1120, 435.2070)
        tag = next(item for item in solutions if item["contains_tag"])
        self.assertEqual(tag["fragment_formula"], "C20H14N+")
        self.assertAlmostEqual(tag["theoretical_mz"], api.ion_mass(tag["fragment_atoms"]), places=9)
        self.assertAlmostEqual(tag["theoretical_mz"], 268.112075875741, places=9)


def candidate(peak_index, name, site=None):
    for item in saved_peak(peak_index)["candidates"]:
        if item["name"] == name and (site is None or site in item.get("site_remark", "")):
            return item
    raise AssertionError(f"Candidate not found: {name} / {site}")


def connected(smiles, atom_indices):
    from rdkit import Chem
    mol = Chem.MolFromSmiles(smiles)
    remaining = set(atom_indices)
    if not remaining:
        return True
    seen = {remaining.pop()}
    stack = list(seen)
    while stack:
        current = stack.pop()
        for neighbor in mol.GetAtomWithIdx(current).GetNeighbors():
            index = neighbor.GetIdx()
            if index in remaining:
                remaining.remove(index)
                seen.add(index)
                stack.append(index)
    return not remaining


class FragmentTopologyTests(unittest.TestCase):
    def test_o_derivatized_3mt_has_connected_ethylamine_loss_but_n_derivative_does_not(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "enumerate_fragment_hypotheses"), "fragment enumeration is missing")
        oxygen = candidate(0, "3-Methoxytyramine (Deriv)", "Phenolic Hydroxyl")
        nitrogen = candidate(0, "3-Methoxytyramine (Deriv)", "Primary Amine")
        oxygen_solutions = api.enumerate_fragment_hypotheses(oxygen["smiles"], 390.1490, 435.2070)
        nitrogen_solutions = api.enumerate_fragment_hypotheses(nitrogen["smiles"], 390.1490, 435.2070)
        oxygen_tag = [item for item in oxygen_solutions if item["contains_tag"]]
        nitrogen_tag = [item for item in nitrogen_solutions if item["contains_tag"]]
        self.assertTrue(oxygen_tag)
        self.assertEqual(oxygen_tag[0]["neutral_loss_formula"], "C2H7N")
        self.assertFalse(nitrogen_tag)
        for solution in oxygen_tag:
            self.assertTrue(connected(oxygen["smiles"], solution["keep_atoms"]))
            self.assertTrue(connected(oxygen["smiles"], solution["lost_atoms"]))

    def test_current_peak0_top1_has_no_connected_c2h7n_loss(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "enumerate_fragment_hypotheses"), "fragment enumeration is missing")
        top1 = candidate(0, "DL-2,5-Dihydrophenylalanine (Deriv)")
        solutions = api.enumerate_fragment_hypotheses(top1["smiles"], 390.1490, 435.2070)
        self.assertFalse([item for item in solutions if item["contains_tag"]])

    def test_spermine_parent_cations_are_not_ignored(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "enumerate_fragment_hypotheses"), "fragment enumeration is missing")
        spermine = candidate(3, "Spermine (Deriv)")
        solutions_112 = api.enumerate_fragment_hypotheses(spermine["smiles"], 112.1120, 470.3280)
        solutions_129 = api.enumerate_fragment_hypotheses(spermine["smiles"], 129.1390, 470.3280)
        parent_112 = [item for item in solutions_112 if not item["contains_tag"]]
        parent_129 = [item for item in solutions_129 if not item["contains_tag"]]
        self.assertTrue(parent_112)
        self.assertTrue(parent_129)
        self.assertEqual(parent_112[0]["fragment_formula"], "C7H14N+")
        self.assertEqual(parent_129[0]["fragment_formula"], "C7H17N2+")
        for solution in parent_112 + parent_129:
            self.assertTrue(connected(spermine["smiles"], solution["keep_atoms"]))


class FragmentPresentationTests(unittest.TestCase):
    def test_diagnostic_selection_keeps_strong_and_high_mass_peaks_but_not_isotopes(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "select_diagnostic_peaks"), "diagnostic peak selection is missing")
        processed = api.preprocess_spectrum(raw_peaks(saved_peak(0)), 435.2070)
        selected = api.select_diagnostic_peaks(processed, 435.2070)
        masses = {round(item["mz"], 4) for item in selected}
        self.assertIn(390.1490, masses)
        self.assertIn(418.1800, masses)
        self.assertIn(405.1730, masses)
        self.assertNotIn(391.1520, masses)

    def test_fragment_hypothesis_has_standalone_svg(self):
        api = fragment_analysis()
        self.assertTrue(hasattr(api, "fragment_hypothesis_svg"), "fragment SVG rendering is missing")
        oxygen = candidate(0, "3-Methoxytyramine (Deriv)", "Phenolic Hydroxyl")
        solution = api.enumerate_fragment_hypotheses(oxygen["smiles"], 390.1490, 435.2070)[0]
        svg = api.fragment_hypothesis_svg(solution, size=(640, 360))
        self.assertIn("<svg", svg)
        self.assertAlmostEqual(solution["neutral_loss_observed"], 45.0580, places=4)


class OfflineReportRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core.visualizer import DerivVisualizer
        from export_html_reports import render_peak_report
        cls.reports = {
            index: render_peak_report(saved_peak(index), {"ms2_tol": 20}, "test", DerivVisualizer())
            for index in (0, 1, 3)
        }

    def test_peak0_report_separates_ai_claims_from_chemical_hypotheses(self):
        report = self.reports[0]
        self.assertIn("MS2Agent 声明的重排依据", report)
        self.assertIn("碎片离子多解子结构", report)
        self.assertIn("M+1 isotope", report)
        self.assertIn("C2H7N", report)
        self.assertIn("Supplementary site comparison", report)
        self.assertNotIn("RDKit ✓", report)
        self.assertNotIn("Structure expectation", report)
        self.assertNotIn("实验背景（已知条件", report)
        self.assertNotIn("loss-0", report)
        self.assertNotIn("fragment-0", report)

    def test_peak1_report_uses_water_and_rejects_bad_tag_assignment(self):
        report = self.reports[1]
        self.assertIn("H2O", report)
        self.assertNotIn("H3O", report)
        self.assertNotIn("269.1080 Da ≈ 269.1200", report)

    def test_peak3_report_includes_connected_parent_cations(self):
        report = self.reports[3]
        self.assertIn("C7H14N+", report)
        self.assertIn("C7H17N2+", report)
        self.assertNotIn("单键断裂即脱离", report)
        self.assertNotIn("RDKit ✓", report)

    def test_layer1_structured_evidence_and_audit_conflict(self):
        from core.ms2agent_ranker import _normalize_evidence_items
        from core.visualizer import DerivVisualizer
        from export_html_reports import render_peak_report

        items = _normalize_evidence_items([{
            "signal": "m/z 390.1490",
            "observed_mz": "390.1490",
            "neutral_loss_da": "45.058",
            "claim": "声称发生 CO2 脱羧丢失",
            "polarity": "support",
        }])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["observed_mz"], 390.149)

        peak0 = json.loads(json.dumps(saved_peak(0)))
        peak0["candidates"][0]["rerank_note"] = "模型测试总结"
        peak0["candidates"][0]["rerank_reasoning"] = "模型测试思考链"
        peak0["candidates"][0]["evidence_items"] = items
        report = render_peak_report(peak0, {"ms2_tol": 20}, "test", DerivVisualizer())
        self.assertIn("模型测试总结", report)
        self.assertIn("模型测试思考链", report)
        self.assertIn("核查冲突", report)
        self.assertIn("C2H7N", report)
        self.assertIn("AI 390.149", report)


class UpgradedTwoLayerTests(unittest.TestCase):
    def test_sidelobes_folded_while_genuine_isobaric_doublets_preserved(self):
        api = fragment_analysis()
        for idx, folded_mzs, kept_mzs in [
            (0, [390.1450, 390.1530], [269.1080, 269.1200]),
            (1, [353.1700], [268.1000, 268.1130]),
            (2, [310.1300, 310.1380], [310.1340]),
            (3, [470.3170], [311.1550]),
        ]:
            peak = saved_peak(idx)
            peaks = raw_peaks(peak)
            prec = api.infer_observed_precursor_mz(peaks, peak["mz_exp"])
            proc = api.preprocess_spectrum(peaks, prec)
            for mz in folded_mzs:
                item = min(proc, key=lambda p: abs(p["mz"] - mz))
                self.assertEqual(item["status"], "sidelobe", (idx, mz, item))
            for mz in kept_mzs:
                item = min(proc, key=lambda p: abs(p["mz"] - mz))
                self.assertEqual(item["status"], "fragment", (idx, mz, item))

    def test_n_methyl_cleavage_and_dehydrogenation_on_peak1_and_peak2(self):
        api = fragment_analysis()
        p1 = candidate(1, "Propanamide, 2-hydroxy-2-methyl- (Deriv)")
        for mz, expected_formula in [
            (269.1080, "C19H13N2+"),
            (268.1000, "C19H12N2+"),
            (254.0970, "C19H12N+"),
            (253.0890, "C19H11N+"),
            (252.0810, "C19H10N+"),
            (251.0730, "C19H9N+"),
            (270.1150, "C19H14N2+"),
        ]:
            sols = api.enumerate_fragment_hypotheses(p1["smiles"], mz, 371.1760)
            self.assertTrue(sols, f"Expected match for {mz}")
            self.assertEqual(sols[0]["fragment_formula"], expected_formula)
            self.assertEqual(sols[0]["tag_status"], "modified_tag")

        p2 = candidate(2, "Beta-Guanidinopropionic acid (Deriv)")
        for mz, expected_formula in [(294.1030, "C20H12N3+"), (308.1190, "C21H14N3+")]:
            sols = api.enumerate_fragment_hypotheses(p2["smiles"], mz, 399.1820)
            self.assertTrue(sols, f"Expected match for {mz}")
            self.assertEqual(sols[0]["fragment_formula"], expected_formula)

    def test_plausibility_pruning_and_fragment_centric_h_shift_and_red_bond_svg(self):
        api = fragment_analysis()
        p1 = candidate(1, "Propanamide, 2-hydroxy-2-methyl- (Deriv)")
        water_sols = api.enumerate_fragment_hypotheses(p1["smiles"], 353.1650, 371.1760)
        self.assertEqual(len(water_sols), 1)
        self.assertEqual(water_sols[0]["neutral_loss_formula"], "H2O")
        self.assertLess(water_sols[0]["cleavage_penalty"], 3.0)

        p0 = candidate(0, "DL-2,5-Dihydrophenylalanine (Deriv)")
        self.assertEqual(api.enumerate_fragment_hypotheses(p0["smiles"], 241.1010, 435.2070), [])
        self.assertEqual(api.enumerate_fragment_hypotheses(p0["smiles"], 267.1050, 435.2070)[0]["hydrogen_shift"], -2)
        self.assertEqual(api.enumerate_fragment_hypotheses(p0["smiles"], 268.1120, 435.2070)[0]["hydrogen_shift"], -1)
        self.assertEqual(api.enumerate_fragment_hypotheses(p0["smiles"], 269.1200, 435.2070)[0]["hydrogen_shift"], 0)
        self.assertEqual(api.enumerate_fragment_hypotheses(p1["smiles"], 285.1390, 371.1760)[0]["hydrogen_shift"], 1)

        sol_269 = api.enumerate_fragment_hypotheses(p1["smiles"], 269.1080, 371.1760)[0]
        self.assertTrue(sol_269["broken_bond_idxs"])
        svg = api.fragment_hypothesis_svg(sol_269)
        self.assertIn("#E53333", svg)

    def test_reagent_background_ion_matching(self):
        api = fragment_analysis()
        p1 = candidate(1, "Propanamide, 2-hydroxy-2-methyl- (Deriv)")
        self.assertEqual(api.match_reagent_background_ion(270.0920, p1["smiles"])["formula"], "C19H12NO+")
        self.assertEqual(api.match_reagent_background_ion(286.1230, p1["smiles"])["formula"], "C20H16NO+")
        self.assertEqual(api.match_reagent_background_ion(241.1010, p1["smiles"])["formula"], "C19H13+")

    def test_engine_rpc_analyze_and_render_fragment_solution(self):
        import subprocess
        p1 = candidate(1, "Propanamide, 2-hydroxy-2-methyl- (Deriv)")
        peaks = raw_peaks(saved_peak(1))
        reqs = [
            json.dumps({
                "command": "analyze_candidate_fragments",
                "params": {"smiles": p1["smiles"], "peaks": peaks, "precursor_mz": 371.18, "tol": 20},
            }),
        ]
        proc = subprocess.Popen(
            [sys.executable, str(TOOLS / "main.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(TOOLS),
        )
        stdout, stderr = proc.communicate("\n".join(reqs) + '\n{"command":"exit"}\n', timeout=30)
        self.assertEqual(proc.returncode, 0, stderr)
        payloads = []
        for line in stdout.splitlines():
            try:
                payloads.append(json.loads(line))
            except Exception:
                continue
        res = next(p for p in payloads if p.get("command") == "analyze_candidate_fragments")
        self.assertEqual(res["status"], "success")
        self.assertGreaterEqual(res["summary"]["explained_direct"], 10)
        sol = next(pk["solutions"][0] for pk in res["diagnostic_peaks"] if abs(pk["mz"] - 269.108) < 0.01)

        proc2 = subprocess.Popen(
            [sys.executable, str(TOOLS / "main.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(TOOLS),
        )
        req2 = json.dumps({"command": "render_fragment_solution", "params": {"solution": sol, "solution_key": "k1"}})
        stdout2, stderr2 = proc2.communicate(req2 + '\n{"command":"exit"}\n', timeout=30)
        self.assertEqual(proc2.returncode, 0, stderr2)
        payloads2 = []
        for line in stdout2.splitlines():
            try:
                payloads2.append(json.loads(line))
            except Exception:
                continue
        res2 = next(p for p in payloads2 if p.get("command") == "render_fragment_solution")
        self.assertEqual(res2["solution_key"], "k1")
        self.assertIn("<svg", res2["svg"])
        self.assertIn("#E53333", res2["svg"])

    def test_audit_evidence_item_flags_isotope_conflict_and_consistent_claims(self):
        api = fragment_analysis()
        p0 = candidate(0, "DL-2,5-Dihydrophenylalanine (Deriv)")
        proc0 = api.preprocess_spectrum(raw_peaks(saved_peak(0)), 435.2070)

        iso_audit = api.audit_evidence_item(
            p0["smiles"], p0["formula"], 435.2070, proc0,
            {"observed_mz": 391.152, "claim": "失去 CO2"},
        )
        self.assertEqual(iso_audit["status"], "isotope")

        conflict_audit = api.audit_evidence_item(
            p0["smiles"], p0["formula"], 435.2070, proc0,
            {"observed_mz": 390.149, "claim": "失去 CO2 脱羧"},
        )
        self.assertEqual(conflict_audit["status"], "conflict")
        self.assertIn("C2H7N", conflict_audit["message"])

        missing_audit = api.audit_evidence_item(
            p0["smiles"], p0["formula"], 435.2070, proc0,
            {"observed_mz": 199.999, "claim": "不存在的峰"},
        )
        self.assertEqual(missing_audit["status"], "missing")

        p1 = candidate(1, "Propanamide, 2-hydroxy-2-methyl- (Deriv)")
        proc1 = api.preprocess_spectrum(raw_peaks(saved_peak(1)), 371.1760)
        ok_audit = api.audit_evidence_item(
            p1["smiles"], p1["formula"], 371.1760, proc1,
            {"observed_mz": 353.165, "claim": "叔醇脱水 H2O"},
        )
        self.assertEqual(ok_audit["status"], "consistent")

    def test_engine_rpc_l1_audits_and_export_html_reports(self):
        import subprocess
        import tempfile
        p0 = saved_peak(0)
        c0 = p0["candidates"][0]
        peaks = c0["ms2_peaks"]
        with tempfile.TemporaryDirectory() as tmp:
            reqs = [
                json.dumps({
                    "command": "analyze_candidate_fragments",
                    "params": {
                        "smiles": c0["smiles"],
                        "formula": c0["formula"],
                        "evidence_items": [
                            {"signal": "m/z 390.149", "observed_mz": 390.149, "claim": "失去 CO2 脱羧"},
                            {"signal": "m/z 268.112", "observed_mz": 268.112, "claim": "FMP 标签阳离子"},
                        ],
                        "peaks": peaks,
                        "precursor_mz": p0["mz_exp"],
                        "tol": 20,
                    },
                }),
                json.dumps({
                    "command": "export_html_reports",
                    "params": {"output_dir": tmp, "data": [p0]},
                }),
            ]
            proc = subprocess.Popen(
                [sys.executable, str(TOOLS / "main.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", cwd=str(TOOLS),
            )
            stdout, stderr = proc.communicate("\n".join(reqs) + '\n{"command":"exit"}\n', timeout=30)
            self.assertEqual(proc.returncode, 0, stderr)
            payloads = []
            for line in stdout.splitlines():
                try:
                    payloads.append(json.loads(line))
                except Exception:
                    continue
            ana = next(p for p in payloads if p.get("command") == "analyze_candidate_fragments")
            self.assertEqual(ana["summary"]["l1_total"], 2)
            self.assertEqual(ana["summary"]["l1_conflicts"], 1)
            self.assertEqual(ana["summary"]["l1_consistent"], 1)
            self.assertEqual(ana["l1_audits"][0]["status"], "conflict")
            self.assertEqual(ana["l1_audits"][1]["status"], "consistent")
            self.assertIn(390.149, ana["cited_mzs"])
            self.assertTrue(ana["matched_mzs"])

            exp = next(p for p in payloads if p.get("command") == "export_html_reports")
            self.assertEqual(exp["status"], "success")
            self.assertEqual(exp["count"], 1)
            self.assertTrue((Path(tmp) / "Peak_0_mz_435.2100.html").exists())


if __name__ == "__main__":
    unittest.main()

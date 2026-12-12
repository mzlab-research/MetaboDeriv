import os
import re
import json
import sqlite3
import pandas as pd
import numpy as np
from concurrent.futures import ProcessPoolExecutor
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import PolynomialFeatures
from sklearn.pipeline import make_pipeline

from .naming import (
    build_derivative_id,
    extract_reagents_summary,
    format_derivative_name,
)

# ==============================================================================
# 模块 1：移植自光辉脚本 (MS1 核心算法)
# ==============================================================================

# ------------------------------------------------------------------------------
# FMP-10 标签化学常量（P0 修复，2026-11-24）
#
# 旧代码把 '[M+C39H25N2]++' / '[M+C40H27N2]++' / '[M+C58H36N3]+++' 当多电荷离子
# （质量除以 2/3），实测偏差上百万 ppm。真实物理图像（已用实验数据核实）：
#   * FMP 标签阳离子 C20H14N+ = 268.1121 Da，自带 1 个正电荷；
#   * 上游命名里的 ++ / +++ 只是「2/3 个标签」的习惯写法，
#     实验观测的 m/z 是【单电荷离子质量】（z=1），不是除以电荷数的多电荷 m/z；
#   * 通道组成差 = 侧反应：C40H27N2 = 2×标签 − H（库 level=2 值恰好多算这 1 个 H），
#     C39H25N2 = 2×标签 − H − CH2（N-去甲基侧反应，实测中位 |ppm| 6.21 支持）。
#   * 实证（去甲肾上腺素，库 L2 值 705.298045）：
#       C40H27N2 通道理论 704.2902 vs 实验 704.29 → −0.3 ppm
#       C39H25N2 通道理论 690.2746 vs 实验 690.28 → +7.9 ppm
#
# 通道表：{通道名: (标签数 n, 相对库 exact_mass 的质量修正)}，全部 z=1。
# 库衍生化离子的 exact_mass 已含「母体+n×标签」（单标签已核实无偏差），
# 多标签库值多 1 个 H → 在质量比较层扣掉，不改库文件。
# ------------------------------------------------------------------------------
FMP_TAG_MASS = 268.1121          # C20H14N+ 标签阳离子
H_MASS = 1.007825                # 氢原子（质量差修正用）
FMP_CHANNELS = {
    # 通道名                    n   相对库exact_mass的修正
    '[M+C20H14N]+':           (1,  0.0),
    '[M+C40H27N2]++':         (2, -H_MASS),                # 双标签−H（扣库多算的1个H）
    '[M+C39H25N2]++':         (2, -H_MASS - 14.015650),    # 再−CH2（去甲基侧反应）
    '[M+C59H38N3]+++':        (3, -H_MASS),
    '[M+C58H36N3]+++':        (3, -H_MASS - 14.015650),
}


def fmp_theoretical_mz(entry, channel):
    """按通道计算库衍生化条目的理论 m/z（z=1）。

    entry['mass'] = 库 exact_mass（母体 + n×标签 的离子质量，多标签多算 1 个 H）。
    返回 theo_mz 或 None（通道标签数与条目 level/mass_shift 不符时）。
    """
    n, corr = FMP_CHANNELS[channel]
    mass = entry.get('mass')
    if not mass or mass <= 0:
        return None
    # 条目的标签数：优先用 level；缺失时按 mass_shift 推断
    lvl = entry.get('level')
    if lvl is None:
        sh = entry.get('mass_shift', 0.0) or 0.0
        lvl = max(1, int(round(sh / FMP_TAG_MASS)))
    if int(lvl) != n:
        return None
    return mass + corr


class AdductEngine:
    """Ported from msi_identi_recalibrate_system. Handles adduct mz offsets."""
    def __init__(self):
        # Rules: [mass_offset, multiplier, charge_divider]
        # ★ P0 修复：FMP 多标签通道不再走「除以电荷数」的错误规则，
        #   由 FMP_CHANNELS + fmp_theoretical_mz 单独处理（见上）。
        self.RULES_POS = {
            '[M+H]+':[1.007276,1,1], 
            '[M+Na]+':[22.989218,1,1], 
            '[M+K]+':[38.963158,1,1], 
            '[M+NH4]+':[18.033823,1,1],
            # FMP-10 单标签：库 exact_mass 已是离子质量，偏移 0
            '[M+C20H14N]+':[0.0,1,1],
        }
        self.RULES_NEG = {
            '[M-H]-':[-1.007276,1,1], 
            '[M+Cl]-':[34.969402,1,1]
        }
        # Flat dict for easy lookup
        self.MASS_DICT = {**self.RULES_POS, **self.RULES_NEG}
        for k in self.MASS_DICT: self.MASS_DICT[k] = self.MASS_DICT[k][0]

    def get_candidates(self, mz, mode='pos'):
        rules = self.RULES_POS if mode == 'pos' else self.RULES_NEG
        return [{'adduct': n, 'm': (mz*p[1]-p[0])/p[2]} for n, p in rules.items()]

def calc_theoretical_iso(formula):
    """Ported from msi_identi_recalibrate_system. Estimates M+1 ratio."""
    if not formula or pd.isna(formula): return 0.0
    c = int(re.search(r'C(\d*)', formula).group(1) or 1) if 'C' in formula else 0
    n = int(re.search(r'N(\d*)', formula).group(1) or 1) if 'N' in formula else 0
    o = int(re.search(r'O(\d*)', formula).group(1) or 1) if 'O' in formula else 0
    s = int(re.search(r'S(\d*)', formula).group(1) or 1) if 'S' in formula else 0
    return c * 0.011 + n * 0.0037 + o * 0.0004 + s * 0.0076

# ==============================================================================
# 模块 2：移植自 sirius_mvp_pipeline (MGF 与 MS2 关联)
# ==============================================================================

class MS2Linker:
    """Handles MGF parsing and mz/RT clustering (The Linker)."""
    def __init__(self, mgf_path=None):
        self.spectra = []
        if mgf_path: self.load_mgf(mgf_path)

    def load_mgf(self, path):
        """Standard MGF parser logic."""
        if not os.path.exists(path): return
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            curr = None
            for line in f:
                line = line.strip()
                if "BEGIN IONS" in line: curr = {"peaks": []}
                elif "END IONS" in line:
                    if curr and curr.get("pepmass"): self.spectra.append(curr)
                    curr = None
                elif curr is not None:
                    if "=" in line:
                        k, v = line.split("=", 1); k = k.upper()
                        if k == "PEPMASS": curr["pepmass"] = float(v.split()[0])
                        elif k in ["RTINSECONDS", "RT"]: curr["rt"] = float(v) / 60.0
                        else: curr[k] = v
                    else:
                        p = line.split()
                        if len(p) >= 2: curr["peaks"].append((float(p[0]), float(p[1])))

    def find_linked_fingerprint(self, target_mz, target_rt=None, mz_tol_ppm=10, rt_tol=0.1,
                                top_k=5):
        """mz/RT grouping logic from DerivGen Plan.

        ★ P1 修改：top_k=0 返回全部联配峰（按 3 位小数合并、同 mz 取最大强度）。
          MS2Agent 文本化需要整张谱的碎片信息，只给 Top5 会丢失中性丢失证据
          （58 组评估用的就是全谱）。旧 MVP 管线仍用默认 top_k=5。
        """
        matched_peaks = []
        for spec in self.spectra:
            ppm_err = abs(spec["pepmass"] - target_mz) / target_mz * 1e6
            if ppm_err > mz_tol_ppm: continue
            if target_rt is not None and "rt" in spec:
                if abs(spec["rt"] - target_rt) > rt_tol: continue
            matched_peaks.extend(spec["peaks"])
            
        if not matched_peaks: return []
        if top_k and top_k > 0:
            df = pd.DataFrame(matched_peaks, columns=["mz", "intensity"])
            top = df.sort_values("intensity", ascending=False).head(top_k)
            return top.to_dict(orient="records")
        # 全谱：3 位小数归并（与 MS2Agent spectrum_io._merge_peaks 同口径）
        bucket = {}
        for mz, inten in matched_peaks:
            k = round(float(mz), 3)
            bucket[k] = max(bucket.get(k, 0.0), float(inten))
        return [{"mz": m, "intensity": v} for m, v in sorted(bucket.items())]

    def find_linked_title(self, target_mz, target_rt=None, mz_tol_ppm=10, rt_tol=0.1):
        """返回联配到的第一张谱的 TITLE（用作 MS2Agent 的 record_id）。"""
        for spec in self.spectra:
            ppm_err = abs(spec["pepmass"] - target_mz) / target_mz * 1e6
            if ppm_err > mz_tol_ppm: continue
            if target_rt is not None and "rt" in spec:
                if abs(spec["rt"] - target_rt) > rt_tol: continue
            return spec.get("TITLE", "")
        return ""

# ==============================================================================
# 模块 3：核心鉴定引擎 (Identi-Hub)
# ==============================================================================

class IdentificationEngine:
    def __init__(self, db_path):
        self.db_path = db_path
        self.adduct_engine = AdductEngine()
        self.calibrator = None

    def run_identification(self, peak_table_df, mgf_path=None, mode='pos', db_mode='hybrid', ppm_tol=15, ms2_tol=20, manual_mapping=None,
                           ms2_method='ms2agent', ms2agent_options=None, progress_callback=None,
                           custom_reagents=None, reagent_hint=None):
        """
        Main Identification Workflow (MS1 + Optional MS2 Linkage + MS2Agent ranking).

        ms2_method:
          'ms2agent' —— 默认。MS2Agent 向量初排 + LLM 证据重排（全 API，需联网）。
          'matcher'  —— 只 MS2Agent 向量初排（不做 LLM 重排，更快更省）。
          'ms1'      —— 关闭 MS2 排序，只用 MS1（离线可用）。
        ms2agent_options: 透传给 rank_candidates_with_ms2agent 的 dict，
          如 {'max_candidates': 30, 'rerank_model': 'maas:qwen3.5-plus'}。
        custom_reagents: reagents.json 自定义试剂字典，用于动态注入非内置试剂 MS2 上下文。
        reagent_hint: 可选试剂名称提示（未传时自动从候选元数据推断）。
        """
        if ms2_method == 'mvp':
            raise ValueError(
                "Built-in MVP pipeline has been removed; use ms2_method='ms2agent'|'matcher'|'ms1', "
                "or export the virtual library/candidates to run standalone MVP/MetFrag externally."
            )

        # 1. Load Candidates from SQL based on Mode
        lib = self._load_search_space(db_mode)
        
        # 2. Extract tasks (MS1 Features)
        tasks = self._extract_tasks(peak_table_df, manual_mapping=manual_mapping)
        
        # 3. Load MS2 Linker if MGF provided
        if mgf_path and os.path.exists(mgf_path):
            self.linker = MS2Linker(mgf_path)
            linked_tasks = []
            self._full_ms2 = {}
            for label, mz, rt, ratio in tasks:
                full = self.linker.find_linked_fingerprint(mz, target_rt=rt, mz_tol_ppm=ms2_tol, top_k=0)
                # ★ 谱 ID 用 MGF TITLE（record_id 参与文本化 payload，
                #   与评估口径一致才能复用签名缓存）；无 TITLE 时保留原 label
                title = self.linker.find_linked_title(mz, target_rt=rt, mz_tol_ppm=ms2_tol)
                self._full_ms2[title or label] = full
                linked_tasks.append((title or label, mz, rt, ratio, full))
            tasks = linked_tasks
        else:
            # No MS2 data
            tasks = [(label, mz, rt, ratio, []) for label, mz, rt, ratio in tasks]
        
        # 4. Pass 1: Initial Identification & Anchor Selection
        results = self._identify_internal(tasks, lib, mode, ppm_tol)
        print(f"  [Engine Log] Pass 1 identified candidates for {sum(1 for r in results if r)} peaks")
        
        # 5. Calibration (Polynomial Regression)
        self._perform_calibration(results)
        
        # 6. Pass 2: Precision Audit with Recalibrated m/z
        if self.calibrator:
            tasks_calib = []
            for label, mz, rt, ratio, ms2 in tasks:
                predicted_err_ppm = self.calibrator.predict([[mz]])[0]
                # calibrated_mz is the true experimental mz after removing systemic error
                calibrated_mz = mz / (1 + predicted_err_ppm / 1e6)
                tasks_calib.append((label, calibrated_mz, rt, ratio, ms2))
            
            results = self._identify_internal(tasks_calib, lib, mode, ppm_tol=10)
            print(f"  [Engine Log] Pass 2 identified candidates for {sum(1 for r in results if r)} peaks")
            
        # 7. MS2 候选内排序（MS2Agent 动态试剂上下文适配）
        if mgf_path and os.path.exists(mgf_path) and ms2_method != 'ms1':
            from core.ms2agent_ranker import rank_candidates_with_ms2agent
            opts = dict(ms2agent_options or {})
            opts.setdefault('ms2_method', ms2_method if ms2_method in ('matcher', 'ms2agent') else 'ms2agent')
            if custom_reagents and 'custom_reagents' not in opts:
                opts['custom_reagents'] = custom_reagents
            if reagent_hint and 'reagent' not in opts:
                opts['reagent'] = reagent_hint
            results = rank_candidates_with_ms2agent(
                results, tasks, mode=mode,
                progress_callback=progress_callback,
                log=lambda m: print(f"  [Engine Log] {m}", flush=True),
                **opts)
            print(f"  [Engine Log] MS2Agent ranked candidates for {sum(1 for r in results if r)} peaks")

        for peak_idx, candidates in enumerate(results):
            for candidate_idx, candidate in enumerate(candidates):
                identity = candidate.get('deriv_id') or candidate.get('accession') or 'candidate'
                candidate['candidate_uid'] = f"{peak_idx}:{candidate_idx}:{identity}"
                candidate.setdefault('rerank_status', 'not_run')
        return results

    def _identify_internal(self, tasks, lib, mode, ppm_tol):
        results = []
        for label, exp_mz, exp_rt, exp_ratio, ms2_peaks in tasks:
            candidates = []
            for entry in lib:
                theo_neutral = entry['mass']
                if theo_neutral is None:
                    continue
                
                # Determine adduct rules dynamically based on source type and reagent tags
                source_type = entry.get('source', 'metabolites')
                
                if source_type == 'derivatives':
                    # Derivative candidate: use reagent-specific charging rules based on mass_shift
                    mass_shift = entry.get('mass_shift', 0.0) or 0.0
                    
                    # ★ P0 修复：FMP 判定按「标签数 × ~268.11」而非只认单标签，
                    #   多标签条目（shift≈536.22 / 804.34）也纳入 FMP 通道。
                    #   注意 18.06 ≈ 0×268 + H2O 这类小 shift 不是 FMP，须先卡下限。
                    n_tags_guess = max(1, int(round(mass_shift / FMP_TAG_MASS)))
                    is_fmp10 = (mass_shift > 200 and
                                abs(mass_shift - n_tags_guess * FMP_TAG_MASS) < 0.6)
                    
                    # 2. Check if it matches 3-NPH tagging mass offset (approx 135-136 Da)
                    is_nph = abs(mass_shift - 135.04) < 0.5 or "N3O2" in entry.get('formula', '')
                    
                    if is_fmp10 and mode == 'pos':
                        # ★ P0 修复：FMP 全通道走 fmp_theoretical_mz（z=1 + 侧反应修正），
                        #   不再对多标签除以电荷数。
                        for adduct_name in FMP_CHANNELS:
                            theo_mz = fmp_theoretical_mz(entry, adduct_name)
                            if theo_mz is None:
                                continue
                            err_ppm = (exp_mz - theo_mz) / theo_mz * 1e6
                            if abs(err_ppm) > ppm_tol:
                                continue
                            s_ms1 = np.exp(-(err_ppm**2)/(2*5**2))
                            theo_ratio = calc_theoretical_iso(entry['formula'])
                            s_iso = np.exp(-( (theo_ratio - exp_ratio)**2 ) / (2 * 0.02**2)) if exp_ratio > 0 else 0.5
                            ms1_score = round(s_ms1 * 0.5 + s_iso * 0.5, 4)
                            candidates.append({
                                'name': entry['name'], 'derivative_name': entry.get('derivative_name', entry['name']),
                                'derivative_id': entry.get('derivative_id', entry.get('accession', '')),
                                'parent_name': entry.get('parent_name', entry['name']),
                                'reagent': entry.get('reagent', ''),
                                'level': entry.get('level', 0),
                                'mass_shift': entry.get('mass_shift', 0.0),
                                'formula': entry['formula'], 'inchikey': entry.get('inchikey', ''),
                                'adduct': adduct_name,
                                'mz_exp': round(exp_mz, 6), 'mz_theo': round(theo_mz, 6),
                                'err_ppm': round(err_ppm, 4), 'iso_score': round(s_iso, 4),
                                's_ms1': round(s_ms1, 4),
                                'ms1_score': ms1_score,
                                'ms2_score': None,
                                'total_score': ms1_score,
                                'source': entry['source'], 'smiles': entry['smiles'],
                                'deriv_id': entry.get('deriv_id'),
                                'site_remark': entry.get('site_remark', ''),
                                'reaction_trace_json': entry.get('reaction_trace_json', ''),
                                'parent_smiles': entry.get('parent_smiles', entry['smiles']),
                                'accession': entry.get('accession', ''),
                                'parent_formula': entry.get('parent_formula', ''),
                                'parent_mass': round(entry.get('parent_mass', 0.0), 6) if entry.get('parent_mass') else None,
                                'ms2_peaks': getattr(self, '_full_ms2', {}).get(label, ms2_peaks)
                            })
                        continue
                    
                    if is_nph:
                        # 3-NPH is commonly analysed in negative mode
                        rules = {
                            '[M-H]-': [-1.007276, 1, 1],
                            '[M+Cl]-': [34.969402, 1, 1]
                        } if mode == 'neg' else {
                            '[M+H]+': [1.007276, 1, 1],
                            '[M+Na]+': [22.989218, 1, 1]
                        }
                    else:
                        # Generic custom reagent fallback: dynamically estimate [M+H]+ / [M-H]- based on shift
                        # Since custom reagents shift the mass, we still apply protonation (H+ shift)
                        rules = self.adduct_engine.RULES_POS if mode == 'pos' else self.adduct_engine.RULES_NEG
                else:
                    # Original metabolite candidate: use standard charging rules
                    rules = self.adduct_engine.RULES_POS if mode == 'pos' else self.adduct_engine.RULES_NEG

                for adduct_name, p in rules.items():
                    theo_mz = (theo_neutral * p[1] + p[0]) / p[2]
                    err_ppm = (exp_mz - theo_mz) / theo_mz * 1e6
                    
                    if abs(err_ppm) <= ppm_tol:
                        s_ms1 = np.exp(-(err_ppm**2)/(2*5**2))
                        theo_ratio = calc_theoretical_iso(entry['formula'])
                        s_iso = np.exp(-( (theo_ratio - exp_ratio)**2 ) / (2 * 0.02**2)) if exp_ratio > 0 else 0.5
                        
                        ms1_score = round(s_ms1 * 0.5 + s_iso * 0.5, 4)
                        candidates.append({
                            'name': entry['name'], 'derivative_name': entry.get('derivative_name', entry['name']),
                            'derivative_id': entry.get('derivative_id', entry.get('accession', '')),
                            'parent_name': entry.get('parent_name', entry['name']),
                            'reagent': entry.get('reagent', ''),
                            'level': entry.get('level', 0),
                            'mass_shift': entry.get('mass_shift', 0.0),
                            'formula': entry['formula'], 'inchikey': entry.get('inchikey', ''),
                            'adduct': adduct_name,
                            'mz_exp': round(exp_mz, 6), 'mz_theo': round(theo_mz, 6),
                            'err_ppm': round(err_ppm, 4), 'iso_score': round(s_iso, 4),
                            's_ms1': round(s_ms1, 4),
                            'ms1_score': ms1_score,
                            'ms2_score': None,
                            'total_score': ms1_score,
                            'source': entry['source'], 'smiles': entry['smiles'],
                            'deriv_id': entry.get('deriv_id'),
                            'site_remark': entry.get('site_remark', ''),
                            'reaction_trace_json': entry.get('reaction_trace_json', ''),
                            'parent_smiles': entry.get('parent_smiles', entry['smiles']),
                            'accession': entry.get('accession', ''),
                            'parent_formula': entry.get('parent_formula', ''),
                            'parent_mass': round(entry.get('parent_mass', 0.0), 6) if entry.get('parent_mass') else None,
                            'ms2_peaks': getattr(self, '_full_ms2', {}).get(label, ms2_peaks) # Attach extracted MS2 for MS2 ranking
                        })
            if candidates:
                candidates.sort(key=lambda x: x['total_score'], reverse=True)
            results.append(candidates)
        return results

    def _load_search_space(self, mode):
        conn = sqlite3.connect(self.db_path)
        candidates = []
        if mode in ["deriv", "hybrid"]:
            d_cols = {r[1] for r in conn.execute("PRAGMA table_info(derivatives)")}
            ik_expr = "d.inchikey" if "inchikey" in d_cols else "''"
            site_expr = "d.site_remark" if "site_remark" in d_cols else "''"
            trace_expr = "d.reaction_trace_json" if "reaction_trace_json" in d_cols else "''"
            shift_expr = "d.mass_shift" if "mass_shift" in d_cols else "0.0"
            q = (
                "SELECT d.id, d.exact_mass, d.formula, m.name, d.smiles, m.smiles_clean, "
                f"m.accession, m.formula, m.exact_mass, {shift_expr}, d.level, "
                f"{site_expr}, {trace_expr}, {ik_expr} "
                "FROM derivatives d JOIN metabolites m ON d.parent_accession = m.accession"
            )
            for r in conn.execute(q):
                parent_name = r[3] or ''
                trace_json = r[12] or ''
                site_remark = r[11] or ''
                inchikey = r[13] or ''
                deriv_name = format_derivative_name(
                    parent_name, level=r[10],
                    reaction_trace_json=trace_json, site_remark=site_remark,
                    inchikey=inchikey, is_derivative=True,
                )
                deriv_uid = build_derivative_id(
                    r[6], level=r[10],
                    reaction_trace_json=trace_json, site_remark=site_remark,
                    inchikey=inchikey, fallback_row_id=r[0], is_derivative=True,
                )
                candidates.append({
                    'deriv_id': r[0], 'derivative_id': deriv_uid,
                    'derivative_name': deriv_name, 'parent_name': parent_name,
                    'reagent': extract_reagents_summary(trace_json, site_remark),
                    'mass': r[1], 'formula': r[2], 'name': deriv_name,
                    'smiles': r[4], 'parent_smiles': r[5],
                    'accession': r[6], 'parent_formula': r[7], 'parent_mass': r[8],
                    'mass_shift': r[9], 'level': r[10], 'site_remark': site_remark,
                    'reaction_trace_json': trace_json, 'inchikey': inchikey,
                    'source': 'derivatives'
                })
        if mode in ["original", "hybrid"]:
            try:
                m_cols = {r[1] for r in conn.execute("PRAGMA table_info(metabolites)")}
                m_ik = "inchikey" if "inchikey" in m_cols else "''"
                q = f"SELECT exact_mass, formula, name, smiles_clean, accession, {m_ik} FROM metabolites"
                for r in conn.execute(q):
                    parent_name = r[2] or ''
                    candidates.append({
                        'mass': r[0], 'formula': r[1], 'name': parent_name,
                        'derivative_name': parent_name, 'derivative_id': r[4] or '',
                        'parent_name': parent_name, 'reagent': '', 'level': 0,
                        'mass_shift': 0.0, 'inchikey': r[5] or '',
                        'smiles': r[3], 'parent_smiles': r[3],
                        'accession': r[4], 'parent_formula': r[1], 'parent_mass': r[0],
                        'source': 'metabolites', 'deriv_id': None,
                        'site_remark': '', 'reaction_trace_json': ''
                    })
            except sqlite3.OperationalError:
                pass
        conn.close()
        return candidates

    def _extract_tasks(self, df, manual_mapping=None):
        """
        Intelligently extracts m/z, RT, and Isotope ratios from a peak table.
        Supports manual_mapping: {'mz': 'col_a', 'rt': 'col_b', 'intensity': 'col_c'}
        """
        tasks = []
        
        # 1. Identify m/z source
        mz_col = manual_mapping.get('mz') if manual_mapping else None
        if not mz_col:
            target_cols = ['precursor', 'mz', 'mass', 'm.z', 'precursor_mz']
            for c in df.columns:
                if c.lower() in target_cols:
                    mz_col = c
                    break
        
        # 2. Identify RT source
        rt_col = manual_mapping.get('rt') if manual_mapping else None
        if not rt_col:
            rt_cols = ['rt', 'retention', 'time', 'retention_time']
            for c in df.columns:
                if c.lower() in rt_cols:
                    rt_col = c
                    break
        
        # 3. Identify Intensity source (For Isotope scoring)
        int_col = manual_mapping.get('intensity') if manual_mapping else None

        # 4. Initialize Peak Mapper (For isotope searches)
        peak_mapper = []
        for col in df.columns:
            raw = col.replace('mz_', '').replace('MZ_', '')
            try:
                val = float(raw)
                if 50 < val < 2000: peak_mapper.append((val, col))
            except: continue

        def get_iso_ratio(target_mz, row_idx):
            # If user mapped a specific intensity column, we use it, 
            # but usually isotope ratios require finding the M+1 peak column.
            # If we don't have a peak mapper, we can't do isotope scoring unless 
            # the CSV has explicit M1 columns (future extension).
            
            # Find M column
            m_col, min_err = None, 25
            for v, c in peak_mapper:
                err = abs(v - target_mz) / target_mz * 1e6
                if err < min_err: m_col, min_err = c, err
            
            # Fallback: if no peak columns found, but user mapped an 'intensity' column, 
            # we use that as the M peak (but we still need M+1).
            if not m_col and int_col:
                m_col = int_col
                
            if not m_col: return 0.0
            
            val_m = df.iloc[row_idx][m_col]
            if val_m < 1e-9: return 0.0
            
            # Find M+1 column (M + 1.0033)
            m1_col, min_err = None, 25
            for v, c in peak_mapper:
                err = abs(v - (target_mz + 1.0033)) / (target_mz + 1.0033) * 1e6
                if err < min_err: m1_col, min_err = c, err
            
            if not m1_col: return 0.0
            
            return float(df.iloc[row_idx][m1_col] / val_m)

        # 4. Construct Task List
        if mz_col:
            # Case A: mz is in a specific column (e.g., standard metabolomics)
            for idx, row in df.iterrows():
                try:
                    val_mz = float(row[mz_col])
                    val_rt = float(row[rt_col]) if rt_col else None
                    # Use row-specific isotope ratio if columns are peak-based, otherwise 0
                    ratio = get_iso_ratio(val_mz, idx) if peak_mapper else 0.0
                    tasks.append((f"Row_{idx}", val_mz, val_rt, ratio))
                except: continue
        else:
            # Case B: mz is in the headers (e.g., SCiLS Spatial Data)
            # We average the isotope ratio across the whole tissue for MS1 scoring
            for val_mz, col_name in peak_mapper:
                # We skip metadata columns by checking the peak_mapper directly
                # Calculate mean ratio for this peak across all pixels
                val_m = df[col_name].mean()
                
                # Find M+1 column
                m1_col, min_err = None, 25
                for v, c in peak_mapper:
                    err = abs(v - (val_mz + 1.0033)) / (val_mz + 1.0033) * 1e6
                    if err < min_err: m1_col, min_err = c, err
                
                ratio = 0.0
                if m1_col and val_m > 1e-9:
                    ratio = df[m1_col].mean() / val_m
                
                tasks.append((col_name, val_mz, None, ratio))

        return tasks

    def generate_theoretical_fragments(self, smiles):
        """
        Implementation of Situation 4: In-Silico MS2 Reference.
        Predicts key characteristic fragments for manual validation.
        """
        from rdkit import Chem
        from rdkit.Chem import Descriptors
        
        mol = Chem.MolFromSmiles(smiles)
        if not mol: return []
        
        parent_mass = Descriptors.ExactMolWt(mol)
        fragments = []
        
        # 1. Check for Preset Reagent Signatures
        # 3-NPH Signature (Nitrophenyl-hydrazine)
        nph_pattern = Chem.MolFromSmarts("NNc1cccc([N+](=O)[O-])c1")
        if mol.HasSubstructMatch(nph_pattern):
            # Characteristic reporter ions for 3-NPH
            fragments.append({"mz": 138.0304, "intensity": 1000, "annotation": "3-NPH Reporter"})
            fragments.append({"mz": 152.0436, "intensity": 600, "annotation": "3-NPH Fragment"})
            fragments.append({"mz": round(parent_mass - 137.03, 4), "intensity": 400, "annotation": "Loss of 3-NPH"})
            
        # FMP-10 Signature (N-Me pyridinium + aryl on ring carbon)
        # ★ 修复：旧稠环 SMARTS 与引擎产物芳香性感知不一致（联芳键/外环键被
        #   感知为单键、闭环节点支链匹配怪癖），导致 FMP 报告离子从不产出。
        #   改为「吡啶环命中 + Python 邻接检查」，对感知差异稳健。
        fmp_pattern = Chem.MolFromSmarts("[n+]1ccccc1")
        fmp_hit = False
        for h in mol.GetSubstructMatches(fmp_pattern):
            n_atom = mol.GetAtomWithIdx(h[0])
            if not any(nb.GetSymbol() == "C" and not nb.GetIsAromatic()
                       for nb in n_atom.GetNeighbors()):
                continue  # N 上须有甲基（非芳香碳）
            for ring_idx in h[1:]:
                if any(nb.GetIdx() not in h and nb.GetIsAromatic()
                       and nb.GetSymbol() == "C"
                       for nb in mol.GetAtomWithIdx(ring_idx).GetNeighbors()):
                    fmp_hit = True  # 环碳连芳基（蒽基）
        if fmp_hit:
            fragments.append({"mz": 268.1121, "intensity": 1000, "annotation": "FMP-10 Cation"})
            fragments.append({"mz": 252.0813, "intensity": 300, "annotation": "FMP-10 Fragment"})
            
        # 2. Generic Heuristic: Common losses (H2O, CO2, etc.)
        if "O" in smiles:
            fragments.append({"mz": round(parent_mass - 18.0106, 4), "intensity": 200, "annotation": "-H2O"})
        if "C(=O)O" in smiles:
            fragments.append({"mz": round(parent_mass - 43.9898, 4), "intensity": 150, "annotation": "-CO2"})
            
        # Sort and return Top 5
        fragments.sort(key=lambda x: x['intensity'], reverse=True)
        return fragments[:10]

    def _perform_calibration(self, results):
        anchors = [c[0] for c in results if c and c[0]['total_score'] > 0.8]
        if len(anchors) >= 5:
            mz_vals = np.array([a['mz_exp'] for a in anchors]).reshape(-1, 1)
            err_vals = np.array([a['err_ppm'] for a in anchors])
            self.calibrator = make_pipeline(PolynomialFeatures(2), LinearRegression())
            self.calibrator.fit(mz_vals, err_vals)

if __name__ == "__main__":
    print("Identi-Hub Engine Logic Loaded.")

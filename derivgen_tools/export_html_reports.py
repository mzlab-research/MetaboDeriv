import argparse
from functools import lru_cache
import html
import json
import math
from pathlib import Path
import re

from core import fragment_analysis as fa
from core.naming import resolve_candidate_naming


def text(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or "—"
    return str(value)


def esc(value):
    return html.escape(text(value), quote=True)


def number(value, digits=4):
    try:
        value = float(value)
        return f"{value:.{digits}f}" if math.isfinite(value) else "—"
    except (TypeError, ValueError):
        return "—"


def percent(value):
    try:
        value = float(value)
        return f"{value * 100:.2f}%" if math.isfinite(value) else "—"
    except (TypeError, ValueError):
        return "—"


def ranked_candidates(candidates):
    def key(item):
        index, candidate = item
        rank = candidate.get("final_rank")
        if candidate.get("rerank_status") == "fallback" or not rank:
            rank = math.inf
        return rank, str(candidate.get("candidate_uid") or candidate.get("deriv_id") or index)
    return [candidate for _, candidate in sorted(enumerate(candidates), key=key)]


def render_table(caption, headers, rows, row_headers=False):
    head = "".join(f'<th scope="col">{esc(header)}</th>' for header in headers)
    body = []
    for row in rows:
        cells = []
        for index, value in enumerate(row):
            label = esc(headers[index] if index < len(headers) else "")
            if index == 0 and row_headers:
                cells.append(f'<th scope="row">{esc(value)}</th>')
            else:
                cells.append(f'<td data-label="{label}">{esc(value)}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (
        f'<div class="table-wrap" tabindex="0" role="region" aria-label="{esc(caption)}">'
        f'<table><caption>{esc(caption)}</caption><thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def formula_atoms(formula):
    return {
        element: int(count or 1)
        for element, count in re.findall(r"([A-Z][a-z]?)(\d*)", str(formula or ""))
    }


def clean_hints(candidate):
    spectrum = (candidate.get("ms2agent_evidence") or {}).get("spectrum") or {}
    hints = []
    for item in spectrum.get("chemical_hints") or []:
        value = str(item)
        had_background = "实验背景" in value
        value = value.split("实验背景", 1)[0].strip(" ,;，；")
        parts = value.split(",") if had_background else [value]
        for part in parts:
            part = part.strip(" ,;，；")
            if part and len(part) <= 100 and part not in hints:
                hints.append(part)
    return hints


def clean_scaffold(candidate):
    structure = (candidate.get("ms2agent_evidence") or {}).get("structure") or {}
    value = structure.get("scaffold") or "—"
    if "实验背景" in str(value) or len(str(value)) > 100:
        return "—"
    return value


def raw_spectrum(peak):
    for candidate in peak.get("candidates") or []:
        if candidate.get("ms2_peaks"):
            return candidate["ms2_peaks"]
    return []


@lru_cache(maxsize=4096)
def hypotheses_cached(smiles, mz, precursor_mz):
    return fa.enumerate_fragment_hypotheses(smiles, mz, precursor_mz, max_solutions=3)


@lru_cache(maxsize=4096)
def loss_assignments_cached(precursor_mz, fragment_mz, formula):
    return fa.assign_neutral_loss_formulas(precursor_mz, fragment_mz, formula_atoms(formula))


def spectrum_svg(peaks, precursor_mz, peak_idx, cited_mzs=None, title_suffix=""):
    if not peaks:
        return '<p class="empty">No experimental MS2 spectrum.</p>'
    width, height = 960, 290
    left, right, top, baseline = 70, 24, 32, 242
    values = [float(peak["mz"]) for peak in peaks] + [float(precursor_mz)]
    x_min, x_max = min(values) - 8, max(values) + 8
    span = max(x_max - x_min, 1)
    max_intensity = max(float(peak["intensity"]) for peak in peaks) or 1

    cited_ids = set()
    if cited_mzs:
        for cmz in cited_mzs:
            try:
                cmz_f = float(cmz)
            except (TypeError, ValueError):
                continue
            tol = fa.mass_tolerance_da(cmz_f, 20.0, 0.005)
            matches = [p for p in peaks if abs(p["mz"] - cmz_f) <= tol]
            if matches:
                best = max(matches, key=lambda p: p["intensity"])
                cited_ids.add(best["peak_id"])

    def x(mz):
        return left + (float(mz) - x_min) / span * (width - left - right)

    parts = [
        f'<svg class="spectrum" viewBox="0 0 {width} {height}" role="img" aria-labelledby="spectrum-title-{peak_idx}{esc(title_suffix)}">',
        f'<title id="spectrum-title-{peak_idx}{esc(title_suffix)}">Processed experimental MS2 spectrum for Peak {peak_idx}</title>',
        f'<line x1="{left}" y1="{baseline}" x2="{width-right}" y2="{baseline}" stroke="#8391a5"/>',
        f'<text x="{width-right}" y="{height-5}" text-anchor="end" font-size="13" fill="#526176">m/z</text>',
        f'<text x="16" y="{top}" font-size="13" fill="#526176">Intensity</text>',
    ]
    for index in range(6):
        mz = x_min + span * index / 5
        tick_x = x(mz)
        parts.append(f'<line x1="{tick_x:.2f}" y1="{baseline}" x2="{tick_x:.2f}" y2="{baseline+5}" stroke="#8391a5"/>')
        parts.append(f'<text x="{tick_x:.2f}" y="{baseline+21}" text-anchor="middle" font-size="11" fill="#68788f">{mz:.1f}</text>')

    strongest = sorted((p for p in peaks if p["status"] not in ("isotope", "sidelobe")),
                       key=lambda peak: peak["intensity"], reverse=True)[:6]
    labels = {peak["peak_id"]: order for order, peak in enumerate(strongest)}
    for peak in peaks:
        mz, intensity = peak["mz"], peak["intensity"]
        bar_height = max(2, intensity / max_intensity * (baseline - top - 20))
        status = peak["status"]
        is_cited = peak["peak_id"] in cited_ids
        if is_cited:
            color = "#7a4fd0"
            sw = 2.4
        elif status == "precursor":
            color = "#e8930c"
            sw = 2.4
        elif status == "isotope":
            color = "#98a2b3"
            sw = 1.2
        elif status == "sidelobe":
            color = "#cbd5e1"
            sw = 0.9
        else:
            color = "#2f6fed"
            sw = 1.4
        parts.append(
            f'<line x1="{x(mz):.2f}" y1="{baseline}" x2="{x(mz):.2f}" y2="{baseline-bar_height:.2f}" '
            f'stroke="{color}" stroke-width="{sw}">'
            f'<title>{esc(peak["peak_id"])}; m/z {mz:.4f}; intensity {intensity:.0f}; {esc(status)}</title></line>'
        )
        if is_cited:
            label_y = max(13, baseline - bar_height - 9)
            parts.append(
                f'<text x="{x(mz):.2f}" y="{label_y:.2f}" text-anchor="middle" font-size="10" font-weight="700" fill="#7a4fd0">AI {mz:.3f}</text>'
            )
        elif not cited_ids and peak["peak_id"] in labels:
            order = labels[peak["peak_id"]]
            label_y = max(13, baseline - bar_height - 7 - (order % 2) * 13)
            parts.append(f'<text x="{x(mz):.2f}" y="{label_y:.2f}" text-anchor="middle" font-size="10" fill="{color}">{mz:.3f}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _match_peak_in_spectrum(processed_peaks, target_mz):
    tol = fa.mass_tolerance_da(target_mz, 20.0, 0.005)
    matches = [p for p in processed_peaks if abs(p["mz"] - float(target_mz)) <= tol]
    if not matches:
        return None
    return max(matches, key=lambda p: p["intensity"])


def validate_model_claim(candidate, claim, processed_peaks, precursor_mz, item=None):
    claim_str = str(claim or "")
    claim_lower = claim_str.lower()
    formula = candidate.get("formula") or ""
    smiles = candidate.get("smiles") or ""
    independent = [peak for peak in processed_peaks if peak["status"] == "fragment"]

    # Peak-level auditing when structured evidence_items cite a concrete m/z or Δloss
    if isinstance(item, dict) and (item.get("observed_mz") is not None or item.get("neutral_loss_da") is not None):
        audit = fa.audit_evidence_item(smiles, formula, precursor_mz, processed_peaks, item)
        return audit["message"]

    def loss_status(loss_formula):
        matches = []
        for peak in independent:
            assignments = loss_assignments_cached(precursor_mz, peak["mz"], formula)
            if any(item["formula"] == loss_formula for item in assignments):
                matches.append(peak["peak_id"])
        if matches:
            return f"精确质量核查通过：{', '.join(matches)}"
        return f"未找到容差内的 {loss_formula} 丢失；模型声明未获质量证据支持"

    if "co2_loss_match" in claim_lower:
        return loss_status("CO2")
    if "h2o_loss_match" in claim_lower:
        return loss_status("H2O")
    if "no_co2_loss" in claim_lower:
        for peak in independent:
            assignments = loss_assignments_cached(precursor_mz, peak["mz"], formula)
            if any(item["formula"] == "CO2" for item in assignments):
                return f"与 {peak['peak_id']} 的精确质量归属冲突"
        return "与当前精确质量核查一致；未发现合法 CO2 丢失"
    if "fmp_tag_fragment" in claim_lower:
        for peak in independent:
            if fa.match_ion_formula(peak["mz"], {"C": 20, "H": 14, "N": 1}):
                return f"标签离子质量核查通过：{peak['peak_id']} / m/z {number(peak['mz'])}"
        return "未找到容差内的 FMP 标签离子"
    if "mass_consistent" in claim_lower:
        return f"MS1 质量误差 {number(candidate.get('err_ppm'), 2)} ppm；不包含异构体或位点区分证据"
    if "carboxylic_acid_match" in claim_lower:
        structure = (candidate.get("ms2agent_evidence") or {}).get("structure") or {}
        groups = structure.get("functional_groups") or []
        if "carboxylic_acid" in groups:
            return "结构签名包含 carboxylic_acid；这不是碎片或脱羧证明"
        return "候选结构签名中未确认 carboxylic_acid"
    return "未提供峰级 m/z 引用；该声明未独立核验"


def ai_evidence_section(candidate, processed_peaks, precursor_mz, peak_idx, position):
    blocks = []
    if candidate.get("rerank_note"):
        blocks.append(
            f'<div class="ai-note"><strong>MS2Agent 重排总结：</strong>{esc(candidate["rerank_note"])}</div>'
        )
    if candidate.get("rerank_reasoning"):
        blocks.append(
            '<details class="reasoning-trace"><summary>查看 MS2Agent 重排思考过程 (Reasoning Trace)</summary>'
            f'<pre>{esc(candidate["rerank_reasoning"])}</pre></details>'
        )

    rows = []
    cited_mzs = []
    evidence_items = candidate.get("evidence_items") or []
    if evidence_items:
        for item in evidence_items:
            claim = item.get("claim") or "—"
            if item.get("observed_mz") is not None:
                cited_mzs.append(item["observed_mz"])
            elif item.get("neutral_loss_da") is not None:
                try:
                    cited_mzs.append(float(precursor_mz) - float(item["neutral_loss_da"]))
                except (TypeError, ValueError):
                    pass
            rows.append((
                item.get("signal") or (f"m/z {number(item.get('observed_mz'))}" if item.get("observed_mz") is not None else "—"),
                claim,
                item.get("polarity") or "?",
                validate_model_claim(candidate, claim, processed_peaks, precursor_mz, item=item),
            ))
    else:
        for tag in candidate.get("rerank_tags") or []:
            rows.append((
                "未提供峰级引用", tag, "模型声明",
                validate_model_claim(candidate, tag, processed_peaks, precursor_mz),
            ))
        for hint in clean_hints(candidate):
            rows.append(("质谱签名", hint, "模型声明", "旧结果未提供峰级引用；未独立核验"))

    if not rows:
        rows.append(("—", "未保存该候选的 rerank_tags 或 evidence_items", "—", "无法还原候选级模型归因"))

    if cited_mzs:
        blocks.append(
            '<figure class="spectrum-cited">'
            + spectrum_svg(processed_peaks, precursor_mz, peak_idx, cited_mzs=cited_mzs, title_suffix=f"-c{position}")
            + '<figcaption>紫色谱峰为第一层 MS2Agent 重排时明确引用的信号（AI 归因可视化，非化学正确性背书）。</figcaption></figure>'
        )

    blocks.append(render_table(
        "MS2Agent declared evidence · independent deterministic validation",
        ["Signal / source", "Model claim", "Polarity", "Deterministic validation"], rows,
    ))
    return "".join(blocks)


def candidate_details(candidate):
    evidence = candidate.get("ms2agent_evidence") or {}
    structure = evidence.get("structure") or {}
    naming = resolve_candidate_naming(candidate)
    return [
        ("Candidate UID", candidate.get("candidate_uid")),
        ("Derivative ID", naming["derivative_id"]),
        ("HMDB ID", candidate.get("accession")),
        ("Parent Name", naming["parent_name"]),
        ("Deriv ID", candidate.get("deriv_id")),
        ("Source", candidate.get("source")),
        ("Reagent", naming["reagent"] or "—"),
        ("Derivatization Level", naming["level"]),
        ("Derivative formula", candidate.get("formula")),
        ("Derivative InChIKey", naming["inchikey"]),
        ("Parent formula", candidate.get("parent_formula")),
        ("Experimental m/z", number(candidate.get("mz_exp"), 6)),
        ("Theoretical m/z", number(candidate.get("mz_theo"), 6)),
        ("Adduct", candidate.get("adduct")),
        ("Mass error (ppm)", number(candidate.get("err_ppm"), 4)),
        ("Isotope score", percent(candidate.get("iso_score"))),
        ("Raw MS1 score (s_ms1)", percent(candidate.get("s_ms1"))),
        ("MS1 Only Score", percent(candidate.get("ms1_score"))),
        ("Matcher Score", percent(candidate.get("ms2_score"))),
        ("Combined Score", percent(candidate.get("total_score"))),
        ("Matcher cosine", number(candidate.get("matcher_cosine") or evidence.get("matcher_cosine"), 4)),
        ("Matcher Rank", candidate.get("initial_rank")),
        ("Final Rank (LLM)", candidate.get("final_rank") if candidate.get("rerank_status") != "fallback" else "—"),
        ("Rerank status", candidate.get("rerank_status")),
        ("Rerank confidence", candidate.get("rerank_confidence")),
        ("Rerank tags", candidate.get("rerank_tags")),
        ("Rerank note", candidate.get("rerank_note")),
        ("Derivatization Site", candidate.get("site_remark") or "原始母体（未衍生化）"),
        ("Functional groups", structure.get("functional_groups")),
        ("Likely losses (structure signature only)", structure.get("likely_losses")),
        ("Scaffold", clean_scaffold(candidate)),
        ("Scaffold source", structure.get("scaffold_source")),
        ("Parent SMILES", candidate.get("parent_smiles")),
        ("Candidate SMILES", candidate.get("smiles")),
    ]


TAG_MODE_LABELS = {
    "intact_tag": "含完整 FMP-10 标签",
    "modified_tag": "含去甲基 FMP-10 标签（断 N-CH3）",
    "partial_tag": "含部分标签骨架",
    "no_tag": "不含标签母体阳离子",
}


def solution_status(solutions, background=None):
    if solutions:
        return "单一匹配" if len(solutions) == 1 else "多解待核查 (Ambiguous)"
    if background:
        return "试剂背景/重排参考"
    return "无直接断键匹配"


def render_fragment_cards(candidate, diagnostic_peaks, precursor_mz, prefix):
    cards = []
    summary_rows = []
    smiles = candidate.get("smiles") or ""
    explained_direct = 0
    bg_count = 0

    for peak in diagnostic_peaks:
        solutions = hypotheses_cached(smiles, peak["mz"], precursor_mz)
        background = None if solutions else fa.match_reagent_background_ion(peak["mz"], smiles)
        if solutions:
            explained_direct += 1
        elif background:
            bg_count += 1
        status = solution_status(solutions, background)
        formulas = list(dict.fromkeys(solution["fragment_formula"] for solution in solutions))
        if not formulas and background:
            formulas = [f"{background['formula']} (背景参考)"]
        summary_rows.append((
            peak["peak_id"], number(peak["mz"]), percent(peak["relative_intensity"]),
            f"Δ{number(precursor_mz - peak['mz'])}", status, ", ".join(formulas) or "—",
        ))
        figures = []
        for index, solution in enumerate(solutions, 1):
            svg = fa.fragment_hypothesis_svg(solution, size=(680, 370))
            mode = TAG_MODE_LABELS.get(
                solution.get("tag_status"),
                "含 FMP-10 标签" if solution["contains_tag"] else "不含标签母体阳离子",
            )
            loss = f" · 中性丢失 {solution['neutral_loss_formula']}" if solution["neutral_loss_formula"] else ""
            caption = (
                f"解释 {index} · {esc(solution['fragment_formula'])} · {esc(mode)}{esc(loss)}<br>"
                f"质量误差 {solution['error_da'] * 1000:+.3f} mDa / {solution['error_ppm']:+.2f} ppm · "
                f"断键数 {solution['broken_bonds']} · 碎片氢转移 {solution['hydrogen_shift']:+d}H（以碎片自身为基准） · "
                f"合理性分 {solution.get('score', 0):.2f}<br>"
                "蓝色为碎片保留原子，橙色为中性丢失原子，红色化学键为断裂位点。均为候选解释，不是断裂位点确证。"
            )
            figures.append(
                f'<figure class="fragment-figure" id="{prefix}-{peak["peak_id"]}-solution-{index}">'
                f'<figcaption>{caption}</figcaption>{svg}</figure>'
            )
        if not figures and background:
            figures.append(
                '<div class="bg-reference">'
                f'<strong>{esc(background["formula"])}</strong> · 理论 m/z {background["theoretical_mz"]:.4f} '
                f'({background["error_ppm"]:+.2f} ppm)<br>{esc(background["description"])}'
                '</div>'
            )
        elif not figures:
            figures.append(
                '<p class="empty">未找到同时满足精确质量（±20 ppm 且 ≤5 mDa）、最多两次断键及连通性约束的子结构。'
                '可能涉及复杂重排、共洗脱干扰或当前模型未覆盖的离子形式；不以整体高亮代替归属。</p>'
            )
        cards.append(
            f'<article class="fragment-card" id="{prefix}-{peak["peak_id"]}">'
            f'<h4>{esc(peak["peak_id"])} · m/z {number(peak["mz"])} · {percent(peak["relative_intensity"])}'
            f' · Δ{number(precursor_mz - peak["mz"])}</h4>'
            f'<p><span class="status">{esc(status)}</span></p>{"".join(figures)}</article>'
        )

    coverage = (
        f'<p class="coverage-banner"><strong>诊断峰覆盖：</strong>直接断键匹配 {explained_direct}/{len(diagnostic_peaks)} 个'
        + (f'（另 {bg_count} 个命中 FMP-10 试剂背景/重排参考）' if bg_count else '')
        + '</p>'
    )
    summary = render_table(
        "Fragment hypothesis summary · one card per independent experimental peak",
        ["Peak ID", "m/z", "Relative intensity", "Observed Δm", "Status", "Candidate ion formulas"],
        summary_rows,
    )
    return coverage + summary, "".join(cards)


def render_candidate(candidate, position, peak_idx, visualizer, processed_peaks,
                     diagnostic_peaks, precursor_mz, supplementary=False):
    rank = candidate.get("final_rank") if candidate.get("rerank_status") != "fallback" else "—"
    prefix = f"peak-{peak_idx}-candidate-{position}"
    detail_table = render_table(
        f"Candidate Detail · {candidate.get('name')}", ["Field", "Value"],
        candidate_details(candidate), row_headers=True,
    )
    comparison = visualizer.get_comparison_svg(candidate.get("parent_smiles"), candidate.get("smiles"), size=(1000, 470))
    comparison_content = comparison or '<p class="empty">Parent/product structure comparison is unavailable.</p>'
    evidence_block = ai_evidence_section(candidate, processed_peaks, precursor_mz, peak_idx, position)
    chemical_summary, fragment_cards = render_fragment_cards(
        candidate, diagnostic_peaks, precursor_mz, prefix)
    notice = ""
    if not candidate.get("evidence_items"):
        notice = ('<p class="notice">当前候选不含峰级 evidence_items（可能为旧会话结果或模型未输出结构化引用）；'
                  '已保留模型标签/签名而不补写伪造的峰级理由。</p>')
    supplement = '<span class="status">Supplementary site comparison</span>' if supplementary else ""
    return f'''
<section class="candidate-section" id="{prefix}">
  <h2>Candidate {esc(position)} · Final Rank {esc(rank)} · {esc(candidate.get("name"))} {supplement}</h2>
  <p class="uid">{esc(candidate.get("candidate_uid"))} · {esc(candidate.get("site_remark"))}</p>
  <h3>Candidate Detail：MS1 鉴定 + MS2Agent 鉴定</h3>
  {detail_table}
  <h3>Verification: Structure parent → derivatized</h3>
  <figure class="structure-figure">{comparison_content}<figcaption>左：原始母体；右：衍生物，红色区域为衍生化标签。</figcaption></figure>
  <h3>第一层：MS2Agent 声明的重排依据</h3>
  {notice}{evidence_block}
  <h3>第二层：碎片离子多解子结构</h3>
  <p>独立计算，不为 MS2Agent 排名背书。每个实验峰只保留一张卡片；允许一峰多解、试剂背景参考或无直接断键匹配。</p>
  {chemical_summary}
  <div class="fragment-grid">{fragment_cards}</div>
</section>'''


def supplementary_site_candidates(all_candidates, main_candidates):
    main_uids = {candidate.get("candidate_uid") for candidate in main_candidates}
    main_accessions = {candidate.get("accession") for candidate in main_candidates if candidate.get("accession")}
    return [
        candidate for candidate in all_candidates
        if candidate.get("candidate_uid") not in main_uids
        and candidate.get("accession") in main_accessions
    ]


def render_peak_report(peak, parameters, saved_at, visualizer):
    peak_idx = peak.get("peak_idx")
    ordered = ranked_candidates(peak.get("candidates") or [])
    candidates = ordered[:3]
    supplementary = supplementary_site_candidates(ordered, candidates)
    total_candidates = len(peak.get("candidates") or [])
    peaks = raw_spectrum(peak)
    precursor_mz = fa.infer_observed_precursor_mz(peaks, peak.get("mz_exp"))
    processed = fa.preprocess_spectrum(peaks, precursor_mz)
    diagnostic = fa.select_diagnostic_peaks(processed, precursor_mz, top_n=12, high_mass_n=3)
    independent_count = sum(item["status"] == "fragment" for item in processed)
    isotope_count = sum(item["status"] == "isotope" for item in processed)
    sidelobe_count = sum(item["status"] == "sidelobe" for item in processed)

    status_labels = {
        "fragment": "Independent fragment",
        "precursor": "Precursor",
        "isotope": "M+1 isotope",
        "sidelobe": "FT-MS sidelobe",
    }
    processed_rows = [
        (
            item["peak_id"], number(item["mz"], 6), number(item["intensity"], 0),
            percent(item["relative_intensity"]), status_labels.get(item["status"], item["status"]),
            item["source_peak_count"], item.get("isotope_of") or item.get("sidelobe_of") or "—",
        )
        for item in processed
    ]
    processed_table = render_table(
        f"Processed MS2 spectrum · {len(peaks)} raw → {len(processed)} merged peaks",
        ["Peak ID", "m/z", "Intensity", "Relative intensity", "Status", "Merged raw points", "Isotope / sidelobe of"],
        processed_rows,
    )
    max_intensity = max((float(item["intensity"]) for item in peaks), default=1) or 1
    raw_rows = [
        (index, number(item.get("mz"), 6), number(item.get("intensity"), 0),
         percent(float(item["intensity"]) / max_intensity))
        for index, item in enumerate(peaks, 1)
    ]
    raw_table = render_table(
        f"Raw experimental MS2 spectrum · Peak {peak_idx} · {len(peaks)} peaks",
        ["#", "m/z", "Intensity", "Relative intensity"], raw_rows,
    )
    summary_rows = [
        (
            candidate.get("final_rank") if candidate.get("rerank_status") != "fallback" else "—",
            candidate.get("name"), candidate.get("candidate_uid"), percent(candidate.get("ms1_score")),
            percent(candidate.get("ms2_score")), percent(candidate.get("total_score")),
            candidate.get("initial_rank"), candidate.get("rerank_confidence"),
        )
        for candidate in candidates
    ]
    summary_table = render_table(
        "Top candidates ordered by Final Rank (LLM)",
        ["Final Rank", "Candidate", "Candidate UID", "MS1 Only Score", "Matcher Score", "Combined Score", "Matcher Rank", "Confidence"],
        summary_rows,
    )
    availability = ""
    if total_candidates < 3:
        availability = f'<p class="notice">本峰仅有 {total_candidates} 个可用候选，因此导出 {total_candidates} 个；未补足前三。</p>'
    candidate_html = "".join(
        render_candidate(candidate, position, peak_idx, visualizer, processed, diagnostic, precursor_mz)
        for position, candidate in enumerate(candidates, 1)
    )
    if supplementary:
        candidate_html += '<section><h2>Supplementary site comparison</h2><p>以下候选不属于 Final Rank 前三；因与前三候选具有相同 HMDB 母体而纳入 O/N 衍生化位点对照。</p></section>'
        candidate_html += "".join(
            render_candidate(candidate, len(candidates) + position, peak_idx, visualizer,
                             processed, diagnostic, precursor_mz, supplementary=True)
            for position, candidate in enumerate(supplementary, 1)
        )
    settings = (
        f"Saved at: {saved_at} · Database: {text(parameters.get('database'))} · "
        f"Mode: {text(parameters.get('mode'))} · MS1 tolerance: ±{text(parameters.get('ppm_tol'))} ppm · "
        "Fragment assignment: ±20 ppm and ≤5 mDa · peak merge: 10 ppm + sidelobe folding · "
        "max bonds broken: 2 (incl. N-CH3) · fragment ΔH: -4..+2"
    )
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>Peak {esc(peak_idx)} · Identification Report</title>
<style>
:root {{ color-scheme: light; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #16233a; background: #f3f6fa; }}
body {{ margin: 0; line-height: 1.5; }}
main {{ max-width: 1440px; margin: auto; padding: 28px; }}
header, section {{ background: white; border: 1px solid #dfe6ee; border-radius: 12px; padding: 22px; margin-block-end: 20px; }}
h1 {{ margin: 0 0 8px; font-size: 1.8rem; }} h2 {{ color: #214ea6; border-block-end: 2px solid #dfe8f8; padding-block-end: 10px; }} h3 {{ margin-block: 24px 10px; font-size: 1.05rem; }}
h4 {{ margin: 0; color: #253b60; }}
.meta, .uid {{ color: #68788f; font-family: ui-monospace, monospace; overflow-wrap: anywhere; }}
.notice {{ padding: 12px; background: #fff6df; border-inline-start: 4px solid #e8930c; }}
.ai-note {{ padding: 12px; background: #f4f0fc; border-inline-start: 4px solid #7a4fd0; border-radius: 0 8px 8px 0; margin-block-end: 12px; }}
.reasoning-trace pre {{ white-space: pre-wrap; word-break: break-word; background: #f8fafc; border: 1px solid #dfe6ee; padding: 12px; border-radius: 8px; font-size: 0.84rem; max-block-size: 320px; overflow: auto; }}
.coverage-banner {{ padding: 10px 14px; background: #eef6fd; border-inline-start: 4px solid #2f6fed; border-radius: 0 8px 8px 0; }}
.bg-reference {{ padding: 12px; background: #f8fafc; border-inline-start: 4px solid #64748b; border-radius: 0 8px 8px 0; color: #334155; font-size: 0.9rem; }}
.table-wrap {{ overflow: auto; max-inline-size: 100%; container-type: inline-size; border: 1px solid #dfe6ee; border-radius: 8px; }}
table {{ inline-size: 100%; border-collapse: separate; border-spacing: 0; font-size: 0.88rem; }}
caption {{ text-align: left; padding: 10px 12px; font-weight: 700; background: #f4f7fb; }}
th, td {{ padding: 8px 11px; border-block-end: 1px solid #e8edf3; text-align: left; vertical-align: top; overflow-wrap: anywhere; }}
thead th {{ position: sticky; inset-block-start: 0; z-index: 1; background: #eaf0f8; color: #344761; white-space: nowrap; }}
tbody th {{ position: sticky; inset-inline-start: 0; background: #f7f9fc; min-inline-size: 150px; }}
tbody tr:nth-child(even) td {{ background: #fafbfd; }}
.spectrum {{ display: block; inline-size: 100%; block-size: auto; background: #fbfcfe; border: 1px solid #dfe6ee; border-radius: 8px; }}
figure {{ margin: 12px 0; }} figcaption {{ color: #526176; font-size: 0.85rem; padding: 8px 0; overflow-wrap: anywhere; }}
figure svg {{ display: block; inline-size: 100%; block-size: auto; max-block-size: 560px; background: white; }}
.structure-figure {{ border: 1px solid #dfe6ee; border-radius: 8px; padding: 10px; }}
.fragment-grid {{ display: grid; grid-template-columns: 1fr; gap: 18px; }}
.fragment-card {{ border: 1px solid #cfd9e7; border-radius: 10px; padding: 14px; break-inside: avoid; background: #fbfcfe; }}
.fragment-card > .fragment-figure {{ display: inline-block; vertical-align: top; inline-size: min(100%, 700px); margin-inline-end: 12px; }}
.fragment-figure {{ border: 1px solid #dfe6ee; border-radius: 8px; padding: 12px; break-inside: avoid; background: white; }}
.status {{ display: inline-block; padding: 2px 8px; border-radius: 6px; background: #eaf0f8; color: #29466c; font-size: 0.84rem; }}
.empty {{ color: #68788f; }} details {{ margin-block-start: 16px; }} summary {{ cursor: pointer; font-weight: 700; }}
@container (width < 600px) {{
  table, tbody, tr, th, td {{ display: block; }}
  thead {{ display: none; }}
  tr {{ border-block-end: 8px solid #edf1f6; }}
  tbody th {{ position: static; background: #eaf0f8; }}
  td {{ display: grid; grid-template-columns: minmax(110px, 38%) 1fr; gap: 8px; }}
  td::before {{ content: attr(data-label); font-weight: 700; color: #526176; }}
}}
@media print {{
  :root {{ background: white; }} main {{ max-width: none; padding: 0; }} header, section {{ border: 0; padding: 8px; }}
  .candidate-section {{ break-before: page; }} figure, tr {{ break-inside: avoid; }}
  .table-wrap {{ overflow: visible; }} table {{ display: table; font-size: 8pt; }} thead {{ display: table-header-group; }}
  tbody {{ display: table-row-group; }} tr {{ display: table-row; }} th, td {{ display: table-cell; position: static; }}
  td::before {{ display: none; }} .fragment-grid {{ display: block; }} .fragment-figure {{ margin-block-end: 12px; }}
}}
</style>
</head>
<body><main>
<header>
  <h1>Peak {esc(peak_idx)} · 化合物鉴定报告</h1>
  <p><strong>Observed precursor m/z: {number(precursor_mz, 6)}</strong> · nominal input {number(peak.get("mz_exp"), 6)} · {total_candidates} total candidates</p>
  <p>{len(peaks)} raw points → {len(processed)} merged peaks → {independent_count} independent fragments · {isotope_count} M+1 isotope peaks folded · {sidelobe_count} sidelobes folded</p>
  <p class="meta">{esc(settings)}</p>
  <p>Experimental context: FMP-10 positive-ion MS/MS; {esc((candidates[0].get("adduct") if candidates else "[M+C20H14N]+"))}. 排序口径：Final Rank (LLM)。AI 归因与化学子结构核查相互独立。</p>
</header>
<section><h2>1. 实测二级谱：聚类、旁瓣与同位素标记</h2>{spectrum_svg(processed, precursor_mz, peak_idx)}{processed_table}<details><summary>查看未处理的原始谱峰表格</summary>{raw_table}</details></section>
<section><h2>2. 前三个 Candidate 总览</h2>{availability}{summary_table}</section>
{candidate_html}
</main></body></html>'''


def peak_summary_metrics(peak, top_candidate=None):
    """Compute Top-1 summary, L1 audit conflicts, and L2 direct fragment coverage for a peak."""
    ordered = ranked_candidates(peak.get("candidates") or [])
    top1 = top_candidate or (ordered[0] if ordered else None)
    peaks = raw_spectrum(peak)
    if not top1 or not peaks:
        return {
            "top1": top1,
            "l1_conflicts": 0,
            "l1_total": len((top1 or {}).get("evidence_items") or []),
            "l2_explained": 0,
            "l2_total": 0,
            "l2_coverage": "—",
        }
    precursor_mz = fa.infer_observed_precursor_mz(peaks, peak.get("mz_exp"))
    processed = fa.preprocess_spectrum(peaks, precursor_mz)
    diagnostic = fa.select_diagnostic_peaks(processed, precursor_mz, top_n=12, high_mass_n=3)
    smiles = top1.get("smiles") or ""
    formula = top1.get("formula") or ""
    explained = sum(1 for pk in diagnostic if hypotheses_cached(smiles, pk["mz"], precursor_mz))
    ev_items = top1.get("evidence_items") or []
    l1_conflicts = 0
    for item in ev_items:
        audit = fa.audit_evidence_item(smiles, formula, precursor_mz, processed, item)
        if audit.get("status") in ("conflict", "isotope", "missing"):
            l1_conflicts += 1
    return {
        "top1": top1,
        "precursor_mz": precursor_mz,
        "l1_conflicts": l1_conflicts,
        "l1_total": len(ev_items),
        "l2_explained": explained,
        "l2_total": len(diagnostic),
        "l2_coverage": f"{explained}/{len(diagnostic)}" if diagnostic else "—",
    }


def render_index_report(peaks, parameters, saved_at, project_name=None):
    rows_html = []
    for peak in (peaks or []):
        metrics = peak_summary_metrics(peak)
        top1 = metrics["top1"] or {}
        peak_idx = peak.get("peak_idx")
        mz_exp = peak.get("mz_exp")
        fname = f"Peak_{peak_idx}_mz_{number(mz_exp)}.html"
        rank = top1.get("final_rank") if top1.get("rerank_status") != "fallback" else "—"
        conflict_txt = (
            f"⚠ {metrics['l1_conflicts']}/{metrics['l1_total']}" if metrics["l1_conflicts"] > 0
            else (f"✓ 0/{metrics['l1_total']}" if metrics["l1_total"] > 0 else "—")
        )
        rows_html.append(
            "<tr>"
            f"<td>Peak_{esc(peak_idx)}</td>"
            f"<td>{number(mz_exp, 4)}</td>"
            f"<td><strong>{esc(top1.get('name'))}</strong></td>"
            f"<td>{esc(top1.get('accession'))}</td>"
            f"<td>{esc(rank)}</td>"
            f"<td>{esc(top1.get('rerank_confidence'))}</td>"
            f"<td>{esc(conflict_txt)}</td>"
            f"<td>{esc(metrics['l2_coverage'])}</td>"
            f'<td><a href="{esc(fname)}">Open Report →</a></td>'
            "</tr>"
        )
    title_txt = project_name or Path(str((parameters or {}).get("peak_table") or "Identification")).stem
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>{esc(title_txt)} · Identification Overview</title>
<style>
:root {{ color-scheme: light; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #16233a; background: #f3f6fa; }}
body {{ margin: 0; line-height: 1.5; }}
main {{ max-width: 1280px; margin: auto; padding: 28px; }}
header, section {{ background: white; border: 1px solid #dfe6ee; border-radius: 12px; padding: 22px; margin-block-end: 20px; }}
h1 {{ margin: 0 0 8px; font-size: 1.7rem; }}
.meta {{ color: #68788f; font-family: ui-monospace, monospace; font-size: 0.88rem; }}
table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
th, td {{ padding: 10px 12px; border-bottom: 1px solid #e8edf3; text-align: left; }}
th {{ background: #eaf0f8; color: #344761; }}
a {{ color: #214ea6; font-weight: 600; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body><main>
<header>
  <h1>metaboDeriv · Annotation Overview ({esc(title_txt)})</h1>
  <p class="meta">Saved at: {esc(saved_at)} · Database: {esc((parameters or {}).get('database'))} · Method: {esc((parameters or {}).get('ms2_method'))} · Peaks: {len(peaks or [])}</p>
</header>
<section>
  <table>
    <thead><tr><th>Peak</th><th>Exp m/z</th><th>Top-1 Candidate</th><th>HMDB ID</th><th>Final Rank</th><th>Confidence</th><th>L1 Audit Conflicts</th><th>L2 Coverage</th><th>Detail</th></tr></thead>
    <tbody>{"".join(rows_html)}</tbody>
  </table>
</section>
</main></body></html>'''


def export_identification_reports(session_path, output_dir, visualizer=None, peak_indices=None,
                                  project_name=None, data_override=None, parameters_override=None,
                                  saved_at_override=None):
    if visualizer is None:
        from core.visualizer import DerivVisualizer
        visualizer = DerivVisualizer()
    output_dir = Path(output_dir)
    if data_override is not None:
        peaks_all = list(data_override)
        parameters = parameters_override or {}
        saved_at = saved_at_override or "—"
    else:
        session_path = Path(session_path)
        with session_path.open(encoding="utf-8") as handle:
            session = json.load(handle)
        peaks_all = session.get("data") or []
        parameters = session.get("parameters") or {}
        saved_at = session.get("saved_at") or "—"

    if peak_indices is not None:
        wanted = {int(i) for i in peak_indices}
        peaks = [pk for pk in peaks_all if pk.get("peak_idx") in wanted]
    else:
        peaks = peaks_all

    output_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for peak in peaks:
        report = render_peak_report(peak, parameters, saved_at, visualizer)
        path = output_dir / f"Peak_{peak.get('peak_idx')}_mz_{number(peak.get('mz_exp'))}.html"
        path.write_text(report, encoding="utf-8")
        paths.append(path)
    if peaks:
        index_html = render_index_report(peaks, parameters, saved_at, project_name=project_name)
        (output_dir / "index.html").write_text(index_html, encoding="utf-8")
    return paths


def main():
    default_session = Path(__file__).resolve().parent / "outputs" / "last_identification.json"
    parser = argparse.ArgumentParser(description="Export standalone HTML reports for saved identification results.")
    parser.add_argument("--session", type=Path, default=default_session)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    output_dir = args.output_dir or args.session.resolve().parent / "identification_reports"
    paths = export_identification_reports(args.session, output_dir)
    for path in paths:
        print(path)


if __name__ == "__main__":
    main()

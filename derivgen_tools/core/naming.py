"""Unified semi-systematic naming and deterministic ID helpers for derivatized metabolites."""

import json
import re

from rdkit import Chem


FMP_TAG_MASS = 268.112075


def clean_parent_name(name: str) -> str:
    """Strip legacy or bracketed derivatization suffixes from a metabolite display name."""
    raw = str(name or "").strip()
    if raw.endswith(" (Deriv)"):
        raw = raw[:-8].strip()
    raw = re.sub(r"\s+\[(?:\d+×[^:\]]+|Deriv\s+L\d+|[^:\]]+:\s[^\]]+)\]\s*$", "", raw).strip()
    return raw


def parse_reaction_trace(reaction_trace_json="", site_remark="", level=None):
    """Parse structured reaction steps from reaction_trace_json with fallback to site_remark."""
    steps = []
    if reaction_trace_json:
        try:
            raw = json.loads(reaction_trace_json) if isinstance(reaction_trace_json, str) else reaction_trace_json
            if isinstance(raw, list):
                for idx, item in enumerate(raw, 1):
                    if not isinstance(item, dict):
                        continue
                    labels = []
                    for atom in item.get("site_atoms") or []:
                        lbl = str((atom or {}).get("label") or "").strip()
                        if lbl:
                            labels.append(lbl)
                    steps.append({
                        "step": int(item.get("step") or idx),
                        "reagent": str(item.get("reagent") or "Custom").strip() or "Custom",
                        "target": str(item.get("target") or "Site").strip() or "Site",
                        "labels": labels,
                    })
        except Exception:
            steps = []

    if not steps and site_remark:
        for idx, chunk in enumerate(str(site_remark).split("→"), 1):
            parts = [p.strip() for p in chunk.split("·") if p.strip()]
            if not parts:
                continue
            step_num = idx
            if re.fullmatch(r"L\d+", parts[0], flags=re.IGNORECASE):
                step_num = int(parts[0][1:])
                parts = parts[1:]
            reagent = parts[0] if len(parts) >= 1 else "Custom"
            target = parts[1] if len(parts) >= 2 else "Site"
            labels = [s.strip() for s in parts[2].split(",") if s.strip()] if len(parts) >= 3 else []
            steps.append({
                "step": step_num,
                "reagent": reagent or "Custom",
                "target": target or "Site",
                "labels": labels,
            })

    if level and len(steps) > int(level):
        steps = steps[:int(level)]
    return steps


def extract_reagents_summary(reaction_trace_json="", site_remark="") -> str:
    """Return deduplicated reagent names in order of application."""
    steps = parse_reaction_trace(reaction_trace_json, site_remark)
    seen = []
    for step in steps:
        r = step["reagent"]
        if r and r not in seen:
            seen.append(r)
    return " + ".join(seen)


def format_derivative_name(
    parent_name,
    level=None,
    reaction_trace_json="",
    site_remark="",
    inchikey="",
    is_derivative=True,
) -> str:
    """Build an unambiguous semi-systematic name distinguishing site and level isomers."""
    base = clean_parent_name(parent_name) or "Unknown"
    if not is_derivative:
        return base

    try:
        lv = int(level) if level is not None and str(level) != "" else None
    except (TypeError, ValueError):
        lv = None

    if lv == 0 and not reaction_trace_json and not site_remark:
        return base

    steps = parse_reaction_trace(reaction_trace_json, site_remark, level=lv)
    if steps:
        n_level = lv if (lv and lv > 0) else len(steps)
        reagents = list(dict.fromkeys(s["reagent"] for s in steps if s.get("reagent")))
        tokens = []
        for s in steps:
            if s["labels"]:
                tokens.append(f"{s['target']}@{','.join(s['labels'])}")
            else:
                tokens.append(s["target"])
        if len(reagents) == 1:
            return f"{base} [{n_level}×{reagents[0]}: {' + '.join(tokens)}]"
        paired = [f"{s['reagent']}: {tok}" for s, tok in zip(steps, tokens)]
        return f"{base} [{' + '.join(paired)}]"

    if lv and lv > 0:
        ik = str(inchikey or "").strip()
        if ik:
            return f"{base} [Deriv L{lv}: {ik[:8]}]"
        return f"{base} [Deriv L{lv}]"

    return f"{base} (Deriv)"


def build_derivative_id(
    parent_accession,
    level=None,
    reaction_trace_json="",
    site_remark="",
    inchikey="",
    fallback_row_id=None,
    is_derivative=True,
) -> str:
    """Build a deterministic cross-rebuild identifier encoding parent, reagent, level, and site."""
    acc = re.sub(r"[^A-Za-z0-9_-]+", "", str(parent_accession or "").strip()) or "UNK"
    if not is_derivative:
        return acc if acc != "UNK" else str(fallback_row_id or "UNK")

    try:
        lv = int(level) if level is not None and str(level) != "" else None
    except (TypeError, ValueError):
        lv = None

    if lv == 0 and not reaction_trace_json and not site_remark:
        return acc

    steps = parse_reaction_trace(reaction_trace_json, site_remark, level=lv)
    n_level = lv if (lv and lv > 0) else (len(steps) or 1)

    reagent_tokens = []
    site_tokens = []
    for s in steps:
        r_slug = re.sub(r"[^A-Za-z0-9]+", "", s["reagent"]).upper()
        if r_slug and r_slug not in reagent_tokens:
            reagent_tokens.append(r_slug)
        for lbl in s["labels"]:
            l_slug = re.sub(r"[^A-Za-z0-9]+", "", lbl)
            if l_slug:
                site_tokens.append(l_slug)

    reagent_slug = "+".join(reagent_tokens) or "DERIV"
    site_slug = "_".join(site_tokens)
    if site_slug and len(site_slug) <= 24:
        return f"{acc}_{reagent_slug}_L{n_level}_{site_slug}"

    ik = re.sub(r"[^A-Za-z0-9]+", "", str(inchikey or "").strip()).upper()
    if ik:
        return f"{acc}_{reagent_slug}_L{n_level}_{ik[:8]}"
    if fallback_row_id is not None and str(fallback_row_id) != "":
        return f"{acc}_{reagent_slug}_L{n_level}_{fallback_row_id}"
    return f"{acc}_{reagent_slug}_L{n_level}"


def infer_export_adduct(formula="", mass_shift=0.0, level=1, reaction_trace_json="", site_remark="") -> str:
    """Infer an accurate precursor adduct label for MSP/MVP library exports."""
    reagent_summary = extract_reagents_summary(reaction_trace_json, site_remark).upper()
    try:
        lv = int(level) if level is not None and str(level) != "" else 1
    except (TypeError, ValueError):
        lv = 1
    try:
        shift = float(mass_shift or 0.0)
    except (TypeError, ValueError):
        shift = 0.0

    n_tags_guess = max(1, int(round(shift / FMP_TAG_MASS))) if shift > 200 else lv
    is_fmp = ("FMP-10" in reagent_summary) or ("FMP10" in reagent_summary) or (
        shift > 200 and abs(shift - n_tags_guess * FMP_TAG_MASS) < 0.6
    )
    if is_fmp:
        if lv == 1:
            return "[M+C20H14N]+"
        if lv == 2:
            return "[M+C40H27N2]++"
        if lv == 3:
            return "[M+C60H40N3]+++"
        return "[M+FMP10]+"

    if "3-NPH" in reagent_summary or "3NPH" in reagent_summary:
        return "[M-H]-"

    f_str = str(formula or "").strip()
    if f_str.endswith("+"):
        return "[M]+"
    if f_str.endswith("-"):
        return "[M]-"
    return "[M+H]+"


def compute_inchikey(smiles: str) -> str:
    """Safely compute an InChIKey from SMILES when missing in cached payloads."""
    if not smiles:
        return ""
    try:
        mol = Chem.MolFromSmiles(str(smiles))
        if mol is not None:
            return Chem.MolToInchiKey(mol) or ""
    except Exception:
        pass
    return ""


def resolve_candidate_naming(candidate: dict) -> dict:
    """Normalize naming and derivatization provenance fields for any candidate dict (new or legacy)."""
    cand = candidate or {}
    source = cand.get("source")
    site_remark = cand.get("site_remark") or ""
    trace_json = cand.get("reaction_trace_json") or ""
    if source is not None:
        is_deriv = source == "derivatives"
    else:
        is_deriv = bool(cand.get("deriv_id") or site_remark or trace_json or "(Deriv)" in str(cand.get("name") or ""))

    steps = parse_reaction_trace(trace_json, site_remark)
    raw_level = cand.get("level")
    try:
        level = int(raw_level) if raw_level is not None and str(raw_level) != "" else None
    except (TypeError, ValueError):
        level = None
    if level is None:
        level = (len(steps) or 1) if is_deriv else 0

    parent_name = clean_parent_name(cand.get("parent_name") or cand.get("name") or "")
    inchikey = str(cand.get("inchikey") or "").strip()
    if not inchikey and cand.get("smiles"):
        inchikey = compute_inchikey(cand.get("smiles"))

    reagent = str(cand.get("reagent") or "").strip()
    if not reagent and is_deriv:
        reagent = extract_reagents_summary(trace_json, site_remark)

    derivative_name = cand.get("derivative_name") or format_derivative_name(
        parent_name,
        level=level,
        reaction_trace_json=trace_json,
        site_remark=site_remark,
        inchikey=inchikey,
        is_derivative=is_deriv,
    )
    derivative_id = cand.get("derivative_id") or build_derivative_id(
        cand.get("accession") or cand.get("parent_accession"),
        level=level,
        reaction_trace_json=trace_json,
        site_remark=site_remark,
        inchikey=inchikey,
        fallback_row_id=cand.get("deriv_id"),
        is_derivative=is_deriv,
    )
    return {
        "is_derivative": is_deriv,
        "parent_name": parent_name,
        "derivative_name": derivative_name,
        "derivative_id": derivative_id,
        "reagent": reagent,
        "level": level,
        "inchikey": inchikey,
    }

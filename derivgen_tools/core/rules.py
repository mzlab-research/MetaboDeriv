"""
Preset Derivatization Rules (SMIRKS) & Reagent-Specific MS2Agent Contexts.

Each preset reagent defines:
  - description: short human-readable summary
  - targets: {target_name: SMIRKS}
  - ms2_context: reagent-specific experimental/mechanistic priors for MS2Agent
    (permanent_charge, likely_ion_forms / _pos / _neg, diagnostic_ions,
     diagnostic_losses, note)
"""
import re

PROTON_MASS = 1.007276

FMP_NOTE = (
    "实验背景（已知条件，非推断）：本谱来自 FMP-10（10-甲基吖啶鎓）衍生化代谢物的正离子 MS/MS，"
    "母离子加合物为 [M+C20H14N]+（电荷 z=1，FMP 标签自带正电荷，无需再加质子）。"
    "FMP 标签阳离子 C20H14N+ 的精确 m/z=268.1121，常为基峰或强峰；"
    "候选结构均为「母体代谢物+FMP 标签」的衍生化阳离子，其 SMILES 含吖啶鎓环（如 C[n+]1ccc(...)cc1）。"
    "判断碎片时：m/z 268.1121 及含标签的碎片支持候选；母体部分的中性丢失应与候选的母体官能团一致。"
    "候选给出的 molecular_formula/exact_mass 是衍生化离子式及其质量，应与母离子 m/z 直接比较（ppm 级）。"
)

DMED_NOTE = (
    "实验背景（已知条件，非推断）：本谱来自 DMED（2-二甲氨基乙胺）酰胺化衍生化羧酸/脂质代谢物的正离子 MS/MS，"
    "衍生化反应为母体游离羧基 -COOH 与 DMED 缩合生成 -C(=O)NHCH2CH2N(CH3)2（单衍生中性质量净增 +70.0895 Da），"
    "母离子加合物为 [M+H]+（候选 SMILES 为中性衍生化产物，其 exact_mass 需加质子 1.007276 Da 与实测母离子 m/z 比较）。"
    "化学裂解机理提示："
    "1）DMED 末端二甲氨基易发生特征中性丢失 Δ45.0578 Da（HN(CH3)2，二甲胺）形成 [M+H-45.0578]+ 碎片；"
    "2）对于含酯键的羟基脂肪酸脂肪酸酯（如 FAHFA）衍生物，DMED 标签固定在羟基脂肪酸（HFA）端羧基上："
    "酯键断裂后，酰基脂肪酸（FA）以中性酸 RCOOH 形式丢失，保留带标签的脱水 HFA-DMED 特征阳离子（CnH(2n-2)NO+ 序列）"
    "及其进一步失二甲胺碎片，据此可区分酰基链与羟基脂肪酸链的组成及方向，并结合链内次级裂解区分羟基位点异构体。"
)

DMEDA_NOTE = (
    "实验背景（已知条件，非推断）：本谱来自 DMEDA（N,N-二甲基乙二胺）硫脲加成衍生化异硫氰酸酯（-N=C=S）的正离子 MS/MS，"
    "衍生化反应为 -N=C=S 与 DMEDA 加成生成 -NH-C(=S)-NHCH2CH2N(CH3)2（单衍生中性质量净增 +88.1000 Da），"
    "母离子加合物为 [M+H]+（候选 SMILES 为中性衍生化产物，其 exact_mass 需加质子 1.007276 Da 与实测母离子 m/z 比较）。"
    "化学裂解机理提示："
    "1）DMEDA 硫脲标签在正离子 HCD/CID 下常产生特征报告离子：m/z 72.0808（C4H10N+）、m/z 89.1073（C4H13N2+，质子化 DMEDA）"
    "及 m/z 131.0637（C5H11N2S+，含硫脲核心碎片）；"
    "2）中性丢失 Δ45.0578 Da（二甲胺）或 Δ88.1000 Da（完整 DMEDA 标签）常见，"
    "结合母体烃链/芳环/硫醚/亚砜侧链的特征裂解与中性丢失（如 CH3SOH Δ63.9983 Da 等）区分同分异构体。"
)

NPH3_NOTE = (
    "实验背景（已知条件，非推断）：本谱来自 3-NPH（3-硝基苯肼）衍生化羧基/羰基/磷酸基代谢物的 MS/MS，"
    "单次衍生化中性质量净增 +135.0433 Da（缩合脱水生成酰肼/腙结构），"
    "候选 SMILES 为中性衍生化产物（负离子 [M-H]- 需 exact_mass 减质子 1.007276 Da，正离子 [M+H]+ 需加质子 1.007276 Da 与母离子 m/z 比较）。"
    "化学裂解机理提示：负离子模式下常见 3-硝基苯肼标签特征碎片离子 m/z 138.0304（C6H4NO3-）与 m/z 152.0436（C7H6N2O2-），"
    "结合母体碳链脱羧/脱水及中性丢失特征区分结构异构体。"
)

DANSYL_NOTE = (
    "实验背景（已知条件，非推断）：本谱来自丹磺酰氯（Dansyl chloride）衍生化胺类/酚类代谢物的正离子 MS/MS，"
    "单次衍生化中性质量净增 +233.0510 Da，母离子加合物通常为 [M+H]+（候选 SMILES 为中性产物，exact_mass 加质子 1.007276 Da 与母离子 m/z 比较）。"
    "化学裂解机理提示：正离子 MS/MS 常出现丹磺酰标签特征报告离子 m/z 170.0964（C12H12N+，二甲氨基萘阳离子）与 m/z 234.0583（C12H12NO2S+），"
    "以及与磺酰胺键断裂相关的中性丢失，结合母体侧链碎片区分候选异构体。"
)


PRESET_RULES = {
    "3-NPH": {
        "description": "Simultaneous derivatization of carbonyl, carboxyl, and phosphoryl groups. High sensitivity for targeted metabolomics.",
        "targets": {
            "Carboxyl": "[C:1](=[O:2])[OH:3]>>[C:1](=[O:2])[NH][NH]c4cccc(c4)[N+](=O)[O-]",
            "Carbonyl": "[C:1]=[O:2]>>[C:1]=N[NH]c4cccc(c4)[N+](=O)[O-]",
            "Phosphoryl": "[P:1](=[O:2])([OH:3])>>[P:1](=[O:2])[NH][NH]c4cccc(c4)[N+](=O)[O-]",
        },
        "ms2_context": {
            "permanent_charge": False,
            "likely_ion_forms_pos": ["[M+H]+"],
            "likely_ion_forms_neg": ["[M-H]-"],
            "diagnostic_ions": [138.0304, 152.0436],
            "diagnostic_losses": [],
            "note": NPH3_NOTE,
        },
    },
    "FMP-10": {
        "description": "Reactive matrix for MALDI-MSI (Andren et al.). Targets phenolic hydroxyls and primary amines. High-sensitivity charge-tagging.",
        "targets": {
            # FMP-10: 4-(anthracen-9-yl)-2-fluoro-1-methylpyridin-1-ium
            # Complete label has 4 rings: 3-ring anthracene + 1-ring methylpyridinium
            # Reaction: nucleophilic aromatic substitution at pyridine C2, F leaves
            "Phenolic Hydroxyl": "[OH:1][c:2]>>[c:2][O:1]c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C",
            "Primary Amine": "[NX3H2:1]>>[NH:1]c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C",
        },
        "ms2_context": {
            "permanent_charge": True,
            "likely_ion_forms": ["[M+C20H14N]+"],
            "diagnostic_ions": [268.1121],
            "diagnostic_losses": [],
            "note": FMP_NOTE,
        },
    },
    "Dansylation": {
        "description": "Targets amines and phenols for ESI enhancement.",
        "targets": {
            "Amines/Phenols": "[N,c:1][H,OH:2]>>[N,c:1][O,N:2]S(=O)(=O)c1cccc2c(N(C)C)cccc12",
        },
        "ms2_context": {
            "permanent_charge": False,
            "likely_ion_forms": ["[M+H]+"],
            "diagnostic_ions": [170.0964, 234.0583],
            "diagnostic_losses": [],
            "note": DANSYL_NOTE,
        },
    },
    "DMED": {
        "description": "2-Dimethylaminoethylamine (DMED) amidation targeting free carboxylic acids (-COOH) for ESI+ enhancement (e.g., FAHFAs, fatty acids).",
        "targets": {
            "Carboxyl": "[CX3:1](=[OX1:2])[OX2H1:3]>>[C:1](=[O:2])[NH]CCN(C)C",
        },
        "ms2_context": {
            "permanent_charge": False,
            "likely_ion_forms": ["[M+H]+"],
            "diagnostic_ions": [],
            "diagnostic_losses": [45.0578],
            "note": DMED_NOTE,
        },
    },
    "DMEDA": {
        "description": "N,N-Dimethylethylenediamine (DMEDA) thiourea addition targeting isothiocyanates (-N=C=S) for high-sensitivity ESI+ MS/MS.",
        "targets": {
            "Isothiocyanate": "[N:1]=[C:2]=[S:3]>>[NH:1][C:2](=[S:3])NCCN(C)C",
        },
        "ms2_context": {
            "permanent_charge": False,
            "likely_ion_forms": ["[M+H]+"],
            "diagnostic_ions": [72.0808, 89.1073, 131.0637],
            "diagnostic_losses": [],
            "note": DMEDA_NOTE,
        },
    },
}


def _norm_key(name):
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _slugify(name):
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    return s or "generic"


def _find_preset_name(name):
    if not name:
        return None
    if name in PRESET_RULES:
        return name
    low = str(name).strip().lower()
    for k in PRESET_RULES:
        if k.lower() == low:
            return k
    nk = _norm_key(name)
    for k in PRESET_RULES:
        if _norm_key(k) == nk:
            return k
    return None


def _find_custom_entry(name, custom_reagents):
    if not name or not isinstance(custom_reagents, dict):
        return None, None
    if name in custom_reagents:
        return name, custom_reagents[name]
    low = str(name).strip().lower()
    for k, v in custom_reagents.items():
        if str(k).lower() == low:
            return k, v
    nk = _norm_key(name)
    for k, v in custom_reagents.items():
        if _norm_key(k) == nk:
            return k, v
    return None, None


def _infer_reagent_from_candidates(candidates):
    """Best-effort inference of reagent name from candidate metadata."""
    if not candidates:
        return None
    counts = {}
    for c in candidates:
        if not isinstance(c, dict):
            continue
        r = str(c.get("reagent") or "").strip()
        if not r:
            sr = str(c.get("site_remark") or "").strip()
            if ":" in sr:
                prefix = sr.split(":", 1)[0].strip()
                if prefix and prefix.lower() not in ("native", "underivatized", "unknown"):
                    r = prefix
        if not r:
            # FMP-10 legacy fallback: explicit permanent-charge pyridinium-anthracene tag
            smi = str(c.get("smiles") or "")
            adduct = str(c.get("adduct") or "")
            if adduct == "[M]+" and "[n+]" in smi and "c4c5ccccc5cc5ccccc45" in smi:
                r = "FMP-10"
        if r:
            counts[r] = counts.get(r, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _pick_ion_forms(mc, mode_norm, permanent_charge, default_forms):
    if mode_norm == "neg" and mc.get("likely_ion_forms_neg"):
        return list(mc["likely_ion_forms_neg"])
    if mode_norm == "pos" and mc.get("likely_ion_forms_pos"):
        return list(mc["likely_ion_forms_pos"])
    if mc.get("likely_ion_forms"):
        return list(mc["likely_ion_forms"])
    if permanent_charge:
        return ["[M]+"] if mode_norm == "pos" else ["[M]-"]
    return list(default_forms)


def _synthesize_generic_note(reagent_name, mode_norm, likely_ion_forms, permanent_charge,
                             description="", targets=None, diagnostic_ions=None, diagnostic_losses=None):
    mode_label = "负离子" if mode_norm == "neg" else "正离子"
    ion_str = " / ".join(likely_ion_forms)
    target_str = ""
    if isinstance(targets, (list, tuple)) and targets:
        target_str = f"（目标官能团：{', '.join(str(t) for t in targets)}）"
    desc_str = f" {description.strip()}" if description and str(description).strip() else ""
    if permanent_charge:
        mass_hint = "衍生化标签自带永久电荷，候选分子式与 exact_mass 对应离子质量，可直接与母离子 m/z 比较。"
    elif mode_norm == "neg":
        mass_hint = "候选 SMILES 为中性衍生化产物，其 exact_mass 需减去质子 1.007276 Da 与负离子 [M-H]- 母离子 m/z 比较。"
    else:
        mass_hint = "候选 SMILES 为中性衍生化产物，其 exact_mass 需加上质子 1.007276 Da 与正离子 [M+H]+ 母离子 m/z 比较。"
    extra = []
    if diagnostic_ions:
        ions_txt = ", ".join(f"m/z {float(x):.4f}" for x in diagnostic_ions)
        extra.append(f"特征报告离子：{ions_txt}")
    if diagnostic_losses:
        losses_txt = ", ".join(f"Δ{float(x):.4f} Da" for x in diagnostic_losses)
        extra.append(f"特征中性丢失：{losses_txt}")
    extra_str = ("；" + "；".join(extra)) if extra else ""
    rname = reagent_name or "化学衍生化试剂"
    return (
        f"实验背景（已知条件，非推断）：本谱来自 {rname}{target_str} 衍生化代谢物的{mode_label} MS/MS，{desc_str}"
        f"预期母离子形式为 {ion_str}。{mass_hint}{extra_str}"
        "请结合衍生化标签的特征碎片/中性丢失及母体骨架裂解规律对候选异构体进行排序。"
    )


def resolve_reagent_ms2_context(reagent_name=None, mode="pos", custom_reagents=None, candidates=None):
    """Resolve dynamic MS2Agent context for a given reagent, ion mode, and candidate list.

    Returns a normalized dict:
      {
        "reagent": str | None,
        "cache_slug": str,
        "is_derivatized": bool,
        "permanent_charge": bool,
        "likely_ion_forms": list[str],
        "diagnostic_ions": list[float],
        "diagnostic_losses": list[float],
        "note": str,
      }
    """
    mode_norm = "neg" if str(mode or "pos").strip().lower().startswith("neg") else "pos"
    default_forms = ["[M-H]-"] if mode_norm == "neg" else ["[M+H]+"]

    # Purely underivatized candidates (Level-0 / db_mode="original")
    if candidates and all(
        isinstance(c, dict) and (c.get("source") == "metabolites" or c.get("derivatization_level") == 0)
        and c.get("source") != "derivatives"
        for c in candidates
    ):
        return {
            "reagent": None,
            "cache_slug": "underivatized_neg" if mode_norm == "neg" else "underivatized",
            "is_derivatized": False,
            "permanent_charge": False,
            "likely_ion_forms": list(default_forms),
            "diagnostic_ions": [],
            "diagnostic_losses": [],
            "note": "",
        }

    detected = str(reagent_name or "").strip() or _infer_reagent_from_candidates(candidates)

    # 1. Built-in presets
    preset_key = _find_preset_name(detected)
    if preset_key:
        rule = PRESET_RULES[preset_key]
        mc = rule.get("ms2_context") or {}
        perm = bool(mc.get("permanent_charge", False))
        forms = _pick_ion_forms(mc, mode_norm, perm, default_forms)
        slug = "fmp10" if (preset_key == "FMP-10" and mode_norm == "pos") else _slugify(preset_key)
        if mode_norm == "neg":
            slug = f"{slug}_neg"
        return {
            "reagent": preset_key,
            "cache_slug": slug,
            "is_derivatized": True,
            "permanent_charge": perm,
            "likely_ion_forms": forms,
            "diagnostic_ions": [float(x) for x in (mc.get("diagnostic_ions") or [])],
            "diagnostic_losses": [float(x) for x in (mc.get("diagnostic_losses") or [])],
            "note": str(mc.get("note") or ""),
        }

    # 2. User-defined custom reagents (from reagents.json)
    custom_key, custom_info = _find_custom_entry(detected, custom_reagents)
    if custom_key and isinstance(custom_info, dict):
        mc = custom_info.get("ms2_context") if isinstance(custom_info.get("ms2_context"), dict) else {}
        perm = bool(mc.get("permanent_charge", False))
        if not perm and candidates:
            perm = all(c.get("adduct") == "[M]+" for c in candidates if isinstance(c, dict))
        forms = _pick_ion_forms(mc, mode_norm, perm, default_forms)
        diag_ions = [float(x) for x in (mc.get("diagnostic_ions") or [])]
        diag_losses = [float(x) for x in (mc.get("diagnostic_losses") or [])]
        note = str(mc.get("note") or "").strip()
        if not note:
            note = _synthesize_generic_note(
                custom_key, mode_norm, forms, perm,
                description=custom_info.get("description", ""),
                targets=custom_info.get("targets"),
                diagnostic_ions=diag_ions,
                diagnostic_losses=diag_losses,
            )
        slug = _slugify(custom_key)
        if mode_norm == "neg":
            slug = f"{slug}_neg"
        return {
            "reagent": custom_key,
            "cache_slug": slug,
            "is_derivatized": True,
            "permanent_charge": perm,
            "likely_ion_forms": forms,
            "diagnostic_ions": diag_ions,
            "diagnostic_losses": diag_losses,
            "note": note,
        }

    # 3. Unknown derivatization reagent fallback (never leaks FMP-10)
    perm = bool(candidates) and all(
        isinstance(c, dict) and c.get("adduct") == "[M]+" for c in candidates
    )
    forms = ["[M]+"] if (perm and mode_norm == "pos") else list(default_forms)
    note = _synthesize_generic_note(detected, mode_norm, forms, perm)
    slug = _slugify(detected) if detected else "generic_deriv"
    if mode_norm == "neg":
        slug = f"{slug}_neg"
    return {
        "reagent": detected or None,
        "cache_slug": slug,
        "is_derivatized": True,
        "permanent_charge": perm,
        "likely_ion_forms": forms,
        "diagnostic_ions": [],
        "diagnostic_losses": [],
        "note": note,
    }


def get_combined_smirks(reagent_name, selected_targets=None):
    """
    Returns a list of SMIRKS strings for the selected targets of a reagent.
    If selected_targets is None, returns all available targets for that reagent.
    """
    preset_key = _find_preset_name(reagent_name)
    rule = PRESET_RULES.get(preset_key) if preset_key else None
    if not rule:
        return None

    target_map = rule.get("targets", {})
    if selected_targets is None:
        return list(target_map.values())

    selected_smirks = [target_map[t] for t in selected_targets if t in target_map]
    return selected_smirks if selected_smirks else None


def list_rules():
    """Returns a list of rules with their descriptions, available targets, and MS2 contexts."""
    return [
        {
            "name": k,
            "description": v["description"],
            "targets": list(v["targets"].keys()),
            "ms2_context": v.get("ms2_context"),
        }
        for k, v in PRESET_RULES.items()
    ]

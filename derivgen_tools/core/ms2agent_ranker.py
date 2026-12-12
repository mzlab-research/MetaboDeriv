# -*- coding: utf-8 -*-
"""MS2Agent 排序适配层（动态试剂上下文注入版）。

使用「谱/结构文本化 → 语义向量初排 → LLM 证据重排」对衍生化及原生代谢物
候选进行无监督排序，无需针对特定衍生化试剂重新训练深度学习模型。

设计要点：
  1. 代码 vendor 进 core/ms2agent_vendor/（纯 Python + requests/openai，
     不依赖 torch/DGL —— 全 API 配置）。
  2. 结构特征本地 RDKit 计算，不查 PubChem（衍生化产物 PubChem 没有）。
  3. 按试剂动态注入 MS2Agent 实验上下文（来自 core/rules.py 内置规则或
     reagents.json 自定义配置，原生 Level-0 代谢物则使用干净无标签上下文）。
  4. 正确写入 mass_anchor.likely_ion_forms 与 neutral_mass_hypotheses，
     并按 reagent slug 隔离质谱签名缓存（FMP-10 保持既有缓存名向后兼容）。
  5. 结构签名按 SMILES 全局缓存（同一结构跨谱只文本化一次）。
  6. API embedding 后端显式传 key 且每次排序前硬校验。
  7. 三档可选：ms2_method = 'ms1' / 'matcher' / 'ms2agent'（默认）。
"""
import os
import sys
import json
import time
from pathlib import Path

from core.rules import FMP_NOTE, PROTON_MASS, resolve_reagent_ms2_context

_HERE = Path(__file__).resolve().parent
_VENDOR = _HERE / "ms2agent_vendor"

# 签名缓存目录（可写、随引擎走，不依赖外部仓库）
CACHE_DIR = _HERE / "ms2agent_cache"

_rr = None          # vendor run_real 模块（懒加载）
_initialized = False

# 当前正在处理的峰所对应的动态试剂上下文（单线程串行峰循环内更新）
_ACTIVE_CTX = resolve_reagent_ms2_context(reagent_name="FMP-10", mode="pos")


def _sig_cache_path_for(cache_slug, no_scaffold_guard=False):
    """Return isolated MS signature cache path for a reagent slug.

    Preserves legacy filenames (`signatures.json` / `signatures_noguard.json`)
    for FMP-10 positive-mode runs so existing 58-standard caches remain valid.
    """
    slug = str(cache_slug or "").strip().lower()
    if slug in ("", "fmp10", "fmp_10", "fmp-10"):
        fname = "signatures_noguard.json" if no_scaffold_guard else "signatures.json"
    else:
        suffix = "_noguard" if no_scaffold_guard else ""
        fname = f"signatures_{slug}{suffix}.json"
    return CACHE_DIR / fname


def _compute_neutral_mass_hypotheses(parent_mz, ctx, ion_mode="positive"):
    """Compute neutral/anchor mass hypotheses from precursor m/z and reagent context."""
    if parent_mz is None:
        return []
    try:
        mz = float(parent_mz)
    except (TypeError, ValueError):
        return []
    if ctx.get("permanent_charge"):
        return [round(mz, 4)]
    if str(ion_mode or "").lower().startswith("neg"):
        return [round(mz + PROTON_MASS, 4)]
    return [round(mz - PROTON_MASS, 4)]


def _apply_context_to_ms_sig(sig, ctx, parent_mz=None, ion_mode="positive"):
    """Inject active reagent context into raw MS signature dict (in-place)."""
    if not isinstance(sig, dict):
        return sig
    hints = sig.get("chemical_hints") or []
    if isinstance(hints, str):
        hints = [hints]
    # Remove any stale FMP_NOTE when active reagent is not FMP-10
    if ctx.get("reagent") != "FMP-10":
        hints = [h for h in hints if h != FMP_NOTE]
    note = (ctx.get("note") or "").strip()
    if note and note not in hints:
        hints = hints + [note]
    sig["chemical_hints"] = hints

    forms = list(ctx.get("likely_ion_forms") or [])
    ma = sig.get("mass_anchor")
    if not isinstance(ma, dict):
        ma = {}
        sig["mass_anchor"] = ma
    if forms:
        existing_forms = [f for f in (ma.get("likely_ion_forms") or []) if f not in forms]
        if ctx.get("reagent") != "FMP-10":
            existing_forms = [f for f in existing_forms if f != "[M+C20H14N]+"]
        ma["likely_ion_forms"] = forms + existing_forms
        sig["likely_ion_forms"] = list(ma["likely_ion_forms"])

    neutral_hyps = _compute_neutral_mass_hypotheses(parent_mz, ctx, ion_mode=ion_mode)
    if neutral_hyps:
        ma["neutral_mass_hypotheses"] = neutral_hyps
    return sig


def _apply_context_to_rerank_query(query_row, ctx):
    """Prepare a deep copy of query_row with active reagent context and observed peaks."""
    q = json.loads(json.dumps(query_row))
    ar = q.setdefault("res_ms_ana", {}).setdefault("analysis_row", {})
    ms = ar.setdefault("ms_analysis", {})
    ps = ar.get("peak_summary") or {}
    norm = ar.get("normalized_record") or {}
    precursor_mz = norm.get("parent_mz")
    ion_mode = norm.get("ion_mode") or "positive"

    hints = ms.get("chemical_hints") or []
    if isinstance(hints, str):
        hints = [hints]
    if ctx.get("reagent") != "FMP-10":
        hints = [h for h in hints if h != FMP_NOTE]
    note = (ctx.get("note") or "").strip()
    if note and note not in hints:
        hints = hints + [note]
    ms["chemical_hints"] = hints

    forms = list(ctx.get("likely_ion_forms") or [])
    if forms:
        ms["likely_ion_forms"] = forms

    neutral_hyps = _compute_neutral_mass_hypotheses(precursor_mz, ctx, ion_mode=ion_mode)
    if neutral_hyps:
        ms["neutral_mass_hypotheses"] = neutral_hyps

    # Inject exact observed top fragment peaks so LLM cites real m/z & loss values
    top_peaks = ps.get("top_fragment_peaks") or []
    if top_peaks and not ms.get("observed_fragment_peaks"):
        peak_lines = []
        for p in top_peaks[:12]:
            if not isinstance(p, dict) or p.get("mz") is None:
                continue
            mz_val = float(p["mz"])
            entry = {
                "mz": round(mz_val, 4),
                "rel_pct": round(float(p.get("relative_intensity") or 0.0), 2),
            }
            if precursor_mz is not None:
                entry["loss_da"] = round(float(precursor_mz) - mz_val, 4)
            peak_lines.append(entry)
        if peak_lines:
            ms["observed_fragment_peaks"] = peak_lines

    return q, ms


def _ensure_vendor():
    """懒加载 vendor 包并打补丁（幂等）。"""
    global _rr, _initialized
    if _initialized:
        return _rr
    if not _VENDOR.exists():
        raise RuntimeError(f"MS2Agent vendor 包缺失: {_VENDOR}")
    if str(_VENDOR) not in sys.path:
        sys.path.insert(0, str(_VENDOR))
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    # 国内端点走代理反而出问题（原仓库实测 ProxyError）
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
              "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)

    import requests  # noqa: F401  (vendor 依赖，先确认可用)
    import run_real as rr

    # ---- 补丁 1：结构特征本地 RDKit 计算，不查 PubChem ----
    from rdkit import Chem
    from rdkit.Chem import Descriptors, rdMolDescriptors
    from casmi_pipeline.structure_features import (
        parse_formula_counts, build_heteroatom_signature, classify_xlogp,
        guess_adduct_compatibility)

    def local_build_structure_features(session, smiles, image_meta, timeout,
                                       cache_dir=None, force=False):
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            raise ValueError(f"SMILES 解析失败: {smiles[:60]}")
        formula = rdMolDescriptors.CalcMolFormula(mol)
        counts = parse_formula_counts(formula)
        exact = rdMolDescriptors.CalcExactMolWt(mol)
        xlogp = Descriptors.MolLogP(mol)
        return {
            "pubchem_cid": None,
            "molecular_formula": formula,
            "exact_mass": round(exact, 6),
            "hbd": rdMolDescriptors.CalcNumHBD(mol),
            "hba": rdMolDescriptors.CalcNumHBA(mol),
            "xlogp": round(xlogp, 3),
            "xlogp_class": classify_xlogp(xlogp),
            "heteroatom_signature": build_heteroatom_signature(counts),
            "formula_counts": counts,
            "adduct_compatibility": guess_adduct_compatibility(smiles),
        }

    rr.build_structure_features = local_build_structure_features

    # ---- 补丁 2：签名缓存移到引擎自己的可写目录 ----
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    rr._sig_cache_file = lambda: CACHE_DIR / "signatures.json"
    # 首次运行播种评估期的签名缓存（质谱签名与结构签名，省 API 费用）
    seed = _VENDOR / "signatures_seed.json"
    target = CACHE_DIR / "signatures.json"
    if seed.exists() and not target.exists():
        try:
            target.write_text(seed.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            pass
    # 可选结构签名缓存播种（仅当显式设置环境变量 MS2AGENT_SMILES_CACHE_SEED 时）
    ng_target = CACHE_DIR / "structure_sig_by_smiles_noguard.json"
    seed_env = os.environ.get("MS2AGENT_SMILES_CACHE_SEED", "").strip()
    if seed_env and not ng_target.exists():
        ng_seed = Path(seed_env)
        if ng_seed.exists():
            try:
                ng_target.write_text(ng_seed.read_text(encoding="utf-8"), encoding="utf-8")
            except Exception:
                pass

    # ---- 补丁 3：按当前试剂动态注入实验上下文 ----
    _orig_ms_signature = rr.ms_signature

    def ms_signature_with_ctx(spec, model, cache, use_cache):
        sig, ps, rec = _orig_ms_signature(spec, model, cache, use_cache)
        parent_mz = (spec or {}).get("parent_mz")
        ion_mode = (spec or {}).get("ion_mode") or "positive"
        _apply_context_to_ms_sig(sig, _ACTIVE_CTX, parent_mz=parent_mz, ion_mode=ion_mode)
        return sig, ps, rec

    rr.ms_signature = ms_signature_with_ctx

    from casmi_pipeline import prompts as P
    _orig_build_rerank_prompts = P.build_rerank_prompts

    def build_rerank_prompts_with_ctx(query_row, cand_rows):
        q, ms = _apply_context_to_rerank_query(query_row, _ACTIVE_CTX)
        prompts = _orig_build_rerank_prompts(q, cand_rows)

        # Augment rerank prompts to request structured peak-level attribution for Layer 1
        top_peaks_json = json.dumps(ms.get("observed_fragment_peaks") or [], ensure_ascii=False)
        extra_sys = (
            "\n\n补充输出要求（第一层 AI 归因留痕）：\n"
            "除了 ranked_record_ids、top_choice_record_id、confidence、ranking_tags 外，"
            "请在返回的 JSON 中额外包含 \"candidate_notes\" 数组，至少覆盖最终排名前 3 的候选。"
            "每个元素格式为：\n"
            "{\n"
            "  \"record_id\": \"D01\",\n"
            "  \"note\": \"1-2句简洁中文总结该候选排序依据与关键差异\",\n"
            "  \"tags\": [\"短标签\"],\n"
            "  \"evidence_items\": [\n"
            "    {\n"
            "      \"signal\": \"m/z 390.1490 或 Δ45.0580\",\n"
            "      \"observed_mz\": 390.1490,\n"
            "      \"neutral_loss_da\": 45.0580,\n"
            "      \"claim\": \"模型对该峰/丢失的化学解释（如：失去乙胺 C2H7N 保留标签+酚氧端）\",\n"
            "      \"polarity\": \"support|oppose|neutral\"\n"
            "    }\n"
            "  ]\n"
            "}\n"
            "约束：observed_mz 必须来自输入质谱中真实存在的峰（若某条理由未引用具体峰则设为 null），不要编造 m/z；"
            "每个候选给 1-5 条核心 evidence_items。"
        )
        extra_user = (
            f"\n\n实测主要碎片峰列表（供第一层 candidate_notes 引用真实 m/z 与 Δloss）：{top_peaks_json}\n"
            "请务必在 JSON 中返回 candidate_notes（含至少前 3 名的 note 与 evidence_items），"
            "且保持 ranked_record_ids 完整无误。"
        )
        prompts["ranking_system_prompt"] = prompts["ranking_system_prompt"] + extra_sys
        prompts["ranking_user_prompt"] = prompts["ranking_user_prompt"] + extra_user
        return prompts

    rr.build_rerank_prompts = build_rerank_prompts_with_ctx

    _rr = rr
    _initialized = True
    return rr


# ---------------------------------------------------------------------------
# SMILES 级结构签名缓存（跨谱复用）
# ---------------------------------------------------------------------------
_SMILES_CACHE_NAME = "structure_sig_by_smiles.json"


def _smiles_cache_file():
    return CACHE_DIR / _SMILES_CACHE_NAME


def _load_smiles_cache():
    p = _smiles_cache_file()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    seed_env = os.environ.get("MS2AGENT_SMILES_CACHE_SEED", "").strip()
    if seed_env:
        seed = Path(seed_env)
        if seed.exists():
            try:
                return json.loads(seed.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _save_smiles_cache(c):
    p = _smiles_cache_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _structure_signature_cached(rr, cand, model, cache, session, scache):
    key = f"{model}||{cand['smiles']}"
    hit = key in scache
    if hit:
        r = json.loads(json.dumps(scache[key]))
    else:
        r = rr.structure_signature(cand, model, cache, bool(rr._SCAFFOLD_GUARD), session)
        scache[key] = json.loads(json.dumps(r))
        _save_smiles_cache(scache)
    sig = r.get("signature")
    if isinstance(sig, dict):
        sig["record_id"] = cand["candidate_id"]
    return r, hit


def _normalize_evidence_items(raw_items):
    """Sanitize LLM-returned evidence_items into a uniform schema for Layer 1."""
    if not isinstance(raw_items, list):
        return []
    cleaned = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim") or item.get("reason") or "").strip()
        if not claim:
            continue
        obs_mz = item.get("observed_mz")
        try:
            obs_mz = round(float(obs_mz), 4) if obs_mz not in (None, "", "null") else None
        except (TypeError, ValueError):
            obs_mz = None
        loss_da = item.get("neutral_loss_da")
        try:
            loss_da = round(float(loss_da), 4) if loss_da not in (None, "", "null") else None
        except (TypeError, ValueError):
            loss_da = None
        signal = str(item.get("signal") or "").strip()
        if not signal:
            if obs_mz is not None:
                signal = f"m/z {obs_mz:.4f}"
            elif loss_da is not None:
                signal = f"Δ{loss_da:.4f}"
            else:
                signal = "结构/签名依据"
        pol = str(item.get("polarity") or "support").strip().lower()
        if pol not in ("support", "oppose", "neutral"):
            pol = "support"
        cleaned.append({
            "signal": signal,
            "observed_mz": obs_mz,
            "neutral_loss_da": loss_da,
            "claim": claim,
            "polarity": pol,
        })
    return cleaned


def _setup_api_embedding(rr):
    """显式补 key（ApiEmbeddingBackend 只读进程 env）并安装后端。"""
    from casmi_pipeline.embedding_backend import ApiEmbeddingBackend
    import casmi_pipeline.embedding_backend as eb
    from casmi_pipeline.llm_backend import env_or_user
    eb.DASHSCOPE_BASE_URL = env_or_user("MS2AGENT_BASE_URL") or eb.DASHSCOPE_BASE_URL
    key = ""
    for n in ("DASHSCOPE_API_KEY", "ALIYUN_API_KEY", "BAILIAN_API_KEY"):
        key = env_or_user(n)
        if key:
            break
    if not key:
        raise RuntimeError("缺少阿里云 API Key（DASHSCOPE_API_KEY 等），无法启用 MS2Agent 排序")
    rr._ST_MODEL = ApiEmbeddingBackend("text-embedding-v4", api_key=key)


def _free_local_models(rr):
    """释放本地模型权重，但保留 API embedding 后端（防口径漂移）。"""
    import gc
    try:
        from casmi_pipeline.llm_backend import LocalHFBackend
        for b in list(LocalHFBackend._instances.values()):
            b._model = None
            b._tokenizer = None
        LocalHFBackend._instances.clear()
    except Exception:
        pass
    try:
        from casmi_pipeline.embedding_backend import ApiEmbeddingBackend
        if not isinstance(rr._ST_MODEL, ApiEmbeddingBackend):
            rr._ST_MODEL = None
    except Exception:
        pass
    gc.collect()


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def rank_candidates_with_ms2agent(results, tasks, mode="pos",
                                  ms2_method="ms2agent",
                                  ms_model="maas:qwen3.5-plus",
                                  structure_model="maas:qwen3.5-plus",
                                  rerank_model="maas:qwen3.5-plus",
                                  alpha=0.5,
                                  max_candidates=0,
                                  no_scaffold_guard=False,
                                  reagent=None,
                                  custom_reagents=None,
                                  progress_callback=None,
                                  log=None):
    """对每个峰的候选做 MS2Agent 排序，写回 results（原地修改并返回）。

    results[i]: 候选 dict 列表（_identify_internal 的输出，含 smiles/ms2_peaks）
    tasks[i]:   (label, exp_mz, exp_rt, exp_ratio, ms2_peaks)
    mode:       'pos' 或 'neg'
    ms2_method: 'matcher' = 只向量初排；'ms2agent' = 初排 + LLM 重排
    max_candidates: >0 时按 MS1 分截取前 N 个候选再排序（控制 API 成本）
    no_scaffold_guard: 关闭骨架护栏（使用独立缓存，避免命中另一口径缓存）。
    reagent:    可选显式试剂名；未提供时自动根据候选元数据推断（或对非衍生化
                候选切换为干净的原生代谢物上下文）。
    custom_reagents: reagents.json 自定义试剂字典，支持自定义 ms2_context。
    """
    global _SMILES_CACHE_NAME, _ACTIVE_CTX

    mode_norm = "neg" if str(mode or "pos").strip().lower().startswith("neg") else "pos"
    ion_mode = "negative" if mode_norm == "neg" else "positive"

    rr = _ensure_vendor()
    import requests
    from casmi_pipeline.embedding_backend import ApiEmbeddingBackend

    _setup_api_embedding(rr)
    # 护栏开关改变签名内容 → 独立缓存，避免命中另一口径的旧结果
    rr._SCAFFOLD_GUARD = not no_scaffold_guard
    _SMILES_CACHE_NAME = (
        "structure_sig_by_smiles_noguard.json"
        if no_scaffold_guard
        else "structure_sig_by_smiles.json"
    )
    scache = _load_smiles_cache()
    # 按试剂缓存文件分桶保存 MS 签名缓存，避免不同试剂共享旧缓存互相污染
    sig_caches_by_path = {}
    session = requests.Session()

    n_peaks = sum(1 for i, t in enumerate(tasks)
                  if t[4] and i < len(results) and results[i])
    done = 0
    t_all = time.time()

    for idx, (label, exp_mz, exp_rt, exp_ratio, ms2_peaks) in enumerate(tasks):
        if not ms2_peaks or idx >= len(results) or not results[idx]:
            continue
        cands_all = results[idx]
        # 若混合库同时命中衍生化与母体候选，优先对衍生化候选排序（母体压底）；
        # 若仅有母体候选（如 db_mode='original' 或非衍生化标品），则直接以原生上下文排序。
        cands = [c for c in cands_all if c.get("source") == "derivatives"]
        if cands:
            if max_candidates and len(cands) > max_candidates:
                cands = sorted(cands, key=lambda c: -(c.get("ms1_score") or 0))[:max_candidates]
                kept = {id(c) for c in cands}
                dropped = [c for c in cands_all if id(c) not in kept]
            else:
                dropped = [c for c in cands_all if c.get("source") != "derivatives"]
        else:
            cands = list(cands_all)
            if max_candidates and len(cands) > max_candidates:
                cands = sorted(cands, key=lambda c: -(c.get("ms1_score") or 0))[:max_candidates]
                kept = {id(c) for c in cands}
                dropped = [c for c in cands_all if id(c) not in kept]
            else:
                dropped = []

        t0 = time.time()
        try:
            # 0. 动态解析本峰的试剂 MS2 上下文并切换对应质谱签名缓存
            ctx = resolve_reagent_ms2_context(
                reagent_name=reagent,
                mode=mode_norm,
                custom_reagents=custom_reagents,
                candidates=cands,
            )
            _ACTIVE_CTX = ctx
            cache_path = _sig_cache_path_for(ctx["cache_slug"], no_scaffold_guard=no_scaffold_guard)
            rr._sig_cache_file = (lambda p=cache_path: p)
            if cache_path not in sig_caches_by_path:
                sig_caches_by_path[cache_path] = rr._load_sig_cache()
            cache = sig_caches_by_path[cache_path]

            # 1. 候选按评估口径排序并编号（D01..Dnn）。
            #    保持 parent_name 排序键，确保 FMP-10 既定基准与签名缓存逐字节一致。
            seen = set()
            uniq = []
            for c in sorted(cands, key=lambda c: -(c.get("ms1_score") or 0)):
                k = (c.get("smiles", ""), c.get("adduct", ""))
                if k in seen:
                    continue
                seen.add(k)
                uniq.append(c)
            dropped = dropped + [c for c in cands if id(c) not in {id(x) for x in uniq}]
            cands = sorted(uniq, key=lambda c: (
                c.get("adduct", ""), c.get("formula", ""),
                round(c.get("err_ppm", 0.0), 3),
                c.get("parent_name") or (c.get("name", "") or "").replace(" (Deriv)", "")))
            for k, c in enumerate(cands, 1):
                c["_ms2agent_cid"] = f"D{k:02d}"

            # 2. 构造谱 dict（与 MGF 解析器输出同构）
            peaks = [[float(p["mz"]), float(p["intensity"])] for p in ms2_peaks]
            base = max(p[1] for p in peaks)
            peaks = [p for p in peaks
                     if p[1] >= 0.005 * base and p[0] <= exp_mz + 0.5]
            spec = {
                "spectrum_id": str(label) if label and not str(label).startswith("Row_")
                               else f"Peak_{idx}",
                "parent_mz": float(exp_mz),
                "charge": 1,
                "ion_mode": ion_mode,
                "peaks": peaks,
            }
            ms_sig, ps, rec = rr.ms_signature(spec, ms_model, cache, True)

            # 3. 结构签名（SMILES 级缓存）
            infos = {}
            for c in cands:
                cid = c["_ms2agent_cid"]
                r, hit = _structure_signature_cached(
                    rr, {"candidate_id": cid, "smiles": c["smiles"], "cid": None},
                    structure_model, cache, session, scache)
                infos[cid] = {**r, "smiles": c["smiles"], "name": c.get("name", "")}

            # 4. 硬校验 embedding 后端（防静默回退本地导致口径不一致）
            if not isinstance(rr._ST_MODEL, ApiEmbeddingBackend):
                raise RuntimeError(
                    f"Matcher 向量后端不是 API（实际 {type(rr._ST_MODEL).__name__}），中止")

            # 5. 向量初排
            ranked = rr.matcher(ms_sig, ps, rec, infos, alpha=alpha, use_bert=False)
            init_order = [c for c, *_ in ranked]

            # 6. LLM 重排
            if ms2_method == "ms2agent":
                final_order, rr_out = rr.rerank(ms_sig, ps, rec, infos, ranked, rerank_model)
            else:
                final_order, rr_out = init_order, {}

            # 7. 写回分数与证据
            fused_map = {c: f for c, f, co, be in ranked}
            cos_map = {c: co for c, f, co, be in ranked}
            notes = {n.get("record_id"): n for n in rr_out.get("candidate_notes", [])
                     if isinstance(n, dict)}
            n_final = len(final_order)
            rerank_status = ("success" if rr_out else "fallback") if ms2_method == "ms2agent" else "matcher_only"
            for c in cands:
                cid = c["_ms2agent_cid"]
                init_rank = init_order.index(cid) + 1 if cid in init_order else None
                effective_rank = final_order.index(cid) + 1 if cid in final_order else None
                final_rank = effective_rank if rerank_status == "success" else None
                c["ms2_score"] = round(fused_map.get(cid, 0.0), 4)
                c["matcher_cosine"] = round(cos_map.get(cid, 0.0), 4)
                c["initial_rank"] = init_rank
                c["final_rank"] = final_rank
                c["rerank_status"] = rerank_status
                rank_score = 1.0 - (effective_rank - 1) / max(1, n_final - 1) if effective_rank else 0.0
                c["total_score"] = round(
                    0.7 * rank_score + 0.2 * (c.get("s_ms1") or 0.5)
                    + 0.1 * (c.get("iso_score") or 0.5), 4)
                c["level"] = "Level 2 (MS2Agent ranked)"
                c["rerank_confidence"] = rr_out.get("confidence")
                note = notes.get(cid)
                if note:
                    c["rerank_note"] = note.get("note") or note.get("reason") or ""
                    ev_items = _normalize_evidence_items(note.get("evidence_items"))
                    if ev_items:
                        c["evidence_items"] = ev_items
                    if isinstance(note.get("tags"), list) and note.get("tags"):
                        c["rerank_tags"] = [str(t) for t in note["tags"] if t]
                if rr_out.get("_reasoning_content") and final_rank is not None and final_rank <= 3:
                    c["rerank_reasoning"] = str(rr_out["_reasoning_content"])[:4000]
                _sp = (ms_sig or {}).get("spectrum_profile", {}) or {}
                _info = infos.get(cid) or {}
                _sigc = _info.get("signature", {}) or {}
                _prof = _sigc.get("structure_profile", {}) or {}
                _pri = _sigc.get("fragmentation_priors", {}) or {}
                _src = _prof.get("scaffold_source")
                _scaffold = _prof.get("scaffold")
                if not _src:
                    _fixed = (_info.get("deterministic_facts") or {}).get("scaffold_fixed")
                    if _fixed:
                        if _scaffold == _fixed:
                            _src = "llm_agrees_rdkit"
                        else:
                            _scaffold = _fixed
                            _src = "rdkit_deterministic"
                c["ms2agent_evidence"] = {
                    "reagent_context": ctx.get("reagent") or ("underivatized" if not ctx.get("is_derivatized") else "generic"),
                    "spectrum": {
                        "neutral_losses": _sp.get("neutral_losses") or [],
                        "top_fragments_mz": _sp.get("top_fragments_mz") or [],
                        "chemical_hints": (ms_sig or {}).get("chemical_hints") or [],
                    },
                    "structure": {
                        "scaffold": _scaffold,
                        "scaffold_source": _src,
                        "functional_groups": _prof.get("functional_groups") or [],
                        "likely_losses": _pri.get("likely_losses") or [],
                    },
                    "matcher_cosine": c.get("matcher_cosine"),
                }
            # 未参与排序的候选（母体/被截取）压底
            for c in dropped:
                c["ms2_score"] = None
                c["final_rank"] = None
                c["rerank_status"] = "not_ranked"
                c["total_score"] = round((c.get("ms1_score") or 0.0) * 0.5, 4)
                c["level"] = "Level 3 (MS1 only)"
            results[idx] = sorted(cands + dropped,
                                  key=lambda c: -(c.get("total_score") or 0))
            if results[idx] and rr_out.get("ranking_tags") and not results[idx][0].get("rerank_tags"):
                results[idx][0]["rerank_tags"] = rr_out.get("ranking_tags")

            done += 1
            if log:
                ctx_tag = ctx.get("reagent") or ("native" if not ctx.get("is_derivatized") else "generic")
                log(f"[MS2Agent:{ctx_tag}] Peak_{idx} mz={exp_mz:.4f} 候选{len(cands)} "
                    f"conf={rr_out.get('confidence')} [{time.time()-t0:.1f}s]")
            if progress_callback and n_peaks:
                progress_callback(done, n_peaks)
        except Exception as e:
            if log:
                log(f"[MS2Agent] Peak_{idx} 排序失败（保留 MS1 排序）: "
                    f"{e.__class__.__name__}: {str(e)[:160]}")
            for c in cands_all:
                c["ms2agent_error"] = f"{e.__class__.__name__}: {str(e)[:160]}"
                c["final_rank"] = None
                c["rerank_status"] = "fallback" if ms2_method == "ms2agent" else "matcher_only"
        finally:
            _free_local_models(rr)

    if log:
        log(f"[MS2Agent] 完成 {done}/{n_peaks} 峰，总耗时 {time.time()-t_all:.1f}s")
    return results

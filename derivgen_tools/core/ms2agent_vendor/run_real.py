# -*- coding: utf-8 -*-
"""MS2Agent 真实数据入口 —— 喂 MGF / MSP / .ms，出结构排序表。

这是「能用」的入口，区别于 demo_pipeline.py（数据写死的演示）。

用法：
    # 单个文件
    python tools/run_real.py --input data/real_test/Kaempferol.ms

    # 整个目录（推荐）
    python tools/run_real.py --input data/real_test --max-candidates 10

    # 快速看初排（不花 API 额度）
    python tools/run_real.py --input data/real_test --no-rerank

    # 换重排模型
    python tools/run_real.py --input data/real_test --rerank-model maas:qwen4-max

环境变量（用户级设法，$env:XXX=... 只对当前窗口有效）：
    [Environment]::SetEnvironmentVariable("DASHSCOPE_API_KEY","sk-xxx","User")
    [Environment]::SetEnvironmentVariable("MS2AGENT_BASE_URL","https://llm-xxx.maas.aliyuncs.com/compatible-mode/v1","User")

输出：
    outputs/real_run/<时间戳>/results.json   完整结果（含各候选打分与证据）
    outputs/real_run/<时间戳>/summary.csv    排序表，可直接 Excel 打开
    控制台打印每条谱的 Top-5 与命中率统计
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
# 国内端点走代理反而出问题（实测 ProxyError），显式清掉
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import requests  # noqa: E402

from casmi_pipeline.candidate_search import search_candidates  # noqa: E402
from casmi_pipeline.llm_backend import chat_completion, env_or_user  # noqa: E402
from casmi_pipeline.llm_client import (  # noqa: E402
    build_llm_messages, extract_json_object, extract_message_content,
)
from casmi_pipeline.preprocess import (  # noqa: E402
    infer_ms_mass_anchor, normalize_input_record, summarize_peaks,
)
from casmi_pipeline.prompts import (  # noqa: E402
    MS_SYSTEM_PROMPT, MS_USER_PROMPT_TEMPLATE,
    STRUCTURE_SYSTEM_PROMPT, STRUCTURE_USER_PROMPT_TEMPLATE,
    build_rerank_prompts,
)
from casmi_pipeline.scaffold_rules import deterministic_facts  # noqa: E402
from casmi_pipeline.spectrum_io import load_dir, load_spectra  # noqa: E402
from casmi_pipeline.structure_features import build_structure_features  # noqa: E402

LOCAL_MODEL = "local:./models/ms2rep_0.8b_grpo"
EMBED_MODEL = "Qwen/Qwen3-Embedding-0.6B"

# ★ 默认文本化后端 = 本地 0.8B（2026-11-23 用户决定：稳妥优先，不要 API 提速）。
#   背景：API 文本化实测快 23×（质谱 55.8→5.9s、6 候选结构 246.0→7.4s），
#   但同一 SMILES 连打 3 次会给出 chromone / flavone / isoflavone 三个不同骨架，
#   导致排名摇摆。用户明确要求「不要修改、加速了，让它正常跑」。
#   → 默认回到原仓库行为：本地串行、零 API 成本。
#   需要提速时显式加 --fast-api（自愿承担输出方差），或 --ms-model maas:...。
API_TEXT_MODEL = "maas:qwen3.5-plus"


# ---------------------------------------------------------------------------
# 签名缓存（文本化很贵：质谱 ~67s，结构 ~38s/个）
# ---------------------------------------------------------------------------
def _sig_cache_file() -> Path:
    return REPO / "outputs" / "demo_cache" / "signatures.json"


def _load_sig_cache() -> dict:
    p = _sig_cache_file()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


_CACHE_LOCK = __import__("threading").Lock()


def _save_sig_cache(c: dict) -> None:
    # ★ 并发文本化时多线程会同时读改写同一份缓存 dict + 同一个文件，
    #   不加锁会丢条目甚至写出截断的 JSON。
    with _CACHE_LOCK:
        p = _sig_cache_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)   # 原子替换，避免半截文件


def _key(stage: str, model: str, payload: dict) -> str:
    import hashlib
    raw = json.dumps([stage, model, payload], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _llm_json(stage: str, model: str, payload: dict, sys_prompt: str,
              user_tpl: str, cache: dict, use_cache: bool = True,
              post=None) -> dict:
    """post: 可选的后处理钩子（如确定性护栏），在写缓存「之前」执行，
    这样缓存里存的就是最终生效版本，护栏留痕也不会丢。"""
    k = _key(stage, model, payload)
    if use_cache and k in cache:
        cached = cache[k]
        # 老缓存是护栏上线前写的，补跑一次护栏（幂等）
        return post(cached) if post else cached
    msgs = build_llm_messages(
        sys_prompt, user_tpl.format(input_json=json.dumps(payload, ensure_ascii=False, indent=2)))
    resp = chat_completion(model=model, messages=msgs, temperature=0.1)
    parsed = extract_json_object(extract_message_content(resp))
    if post:
        parsed = post(parsed)
    if use_cache:
        with _CACHE_LOCK:
            cache[k] = parsed
        _save_sig_cache(cache)
    return parsed


# ---------------------------------------------------------------------------
# 四个模块
# ---------------------------------------------------------------------------
def ms_signature(spec: dict, model: str, cache: dict, use_cache: bool) -> tuple[dict, dict, dict]:
    rec = normalize_input_record({
        "spectrum_id": spec["spectrum_id"], "parent_mz": spec["parent_mz"],
        "charge": spec.get("charge", 1), "ion_mode": spec.get("ion_mode", "positive"),
        "ms": spec["peaks"],
    }, 0)
    ps = summarize_peaks(rec["peaks"], rec["parent_mz"], top_k=25)
    payload = {
        "record_id": rec["record_id"],
        "precursor_mz": rec["parent_mz"],
        "charge": rec["charge"],
        "ion_mode": rec["ion_mode"],
        "peak_summary": {
            "peak_count": ps.get("peak_count", 0),
            "base_peak": ps.get("base_peak"),
            "top_fragments": ps.get("top_fragment_peaks", []),
            "neutral_losses": ps.get("neutral_losses", []),
            "precursor_dominance": ps.get("precursor_dominance", "unknown"),
            "fragmentation_richness": ps.get("fragmentation_richness", "unknown"),
        },
    }
    sig = _llm_json("ms", model, payload, MS_SYSTEM_PROMPT, MS_USER_PROMPT_TEMPLATE, cache, use_cache)
    return sig, ps, rec


# 确定性骨架护栏开关。★ 它本身是纯 RDKit 计算、无随机、不引入任何不确定性，
# 默认开启（把 LLM 猜错的骨架纠正为化学事实）。
# 若要 100% 复刻原仓库行为，用 --no-scaffold-guard 关掉。
_SCAFFOLD_GUARD = True


def structure_signature(cand: dict, model: str, cache: dict, use_cache: bool,
                        session: requests.Session) -> dict:
    feats = build_structure_features(
        session=session, smiles=cand["smiles"],
        image_meta={"image_available": False, "image_source": "none", "cid": cand.get("cid")},
        timeout=30, cache_dir=REPO / "outputs" / "demo_cache", force=False,
    )
    # ★ 确定性事实前置（2026-11-23）。实测同一 SMILES 连打 3 次 API，
    #   Glycitein 的 scaffold 给出 chromone / flavone / isoflavone 三个不同答案
    #   （flavone 是化学上错的），导致初排余弦抖动、真值排名在 1↔4 之间跳。
    #   骨架、甲氧基数、酚羟基数这些 RDKit 能确定性算出的事实，不该让 LLM 猜。
    facts = deterministic_facts(cand["smiles"])
    payload = {
        "record_id": cand["candidate_id"],
        "smiles": cand["smiles"],
        "image_status": "unavailable", "image_source": "none",
        "derived_structure_features": {
            "molecular_formula": feats.get("molecular_formula"),
            "exact_mass": feats.get("exact_mass"),
            "heteroatom_signature": feats.get("heteroatom_signature"),
            "hbd": feats.get("hbd"), "hba": feats.get("hba"),
            "xlogp_class": feats.get("xlogp_class"),
            "adduct_compatibility": feats.get("adduct_compatibility"),
        },
        # 既定事实：LLM 必须照抄 scaffold_fixed，不得自创标签
        "deterministic_facts": facts,
    }
    sig = _llm_json("structure", model, payload, STRUCTURE_SYSTEM_PROMPT,
                    STRUCTURE_USER_PROMPT_TEMPLATE, cache, use_cache,
                    post=(lambda s: _enforce_scaffold(s, facts)) if _SCAFFOLD_GUARD else None)
    return {"signature": sig, "features": feats, "deterministic_facts": facts}


def _enforce_scaffold(sig: dict, facts: dict) -> dict:
    """★ 硬护栏：不管 LLM 说什么，scaffold 一律以 RDKit 判定为准。

    仅在 LLM 与确定性判定冲突时打标记，便于事后统计 LLM 出错率。
    甲氧基存在时确保 CH3 在 likely_losses 里（15 Da 丢失是必然可能的）。
    """
    fixed = facts.get("scaffold_fixed")
    if not fixed or not isinstance(sig, dict):
        return sig
    prof = sig.setdefault("structure_profile", {})
    llm_said = prof.get("scaffold")
    if llm_said != fixed:
        prof["scaffold_llm_raw"] = llm_said      # 留痕，可统计 LLM 出错率
        prof["scaffold"] = fixed
        prof["scaffold_source"] = "rdkit_deterministic"
    else:
        prof["scaffold_source"] = "llm_agrees_rdkit"
    if facts.get("ch3_loss_expected"):
        pri = sig.setdefault("fragmentation_priors", {})
        losses = list(pri.get("likely_losses") or [])
        if "CH3" not in losses:
            losses.append("CH3")
        pri["likely_losses"] = losses
    return sig


_ST_MODEL = None


def _get_st():
    global _ST_MODEL
    if _ST_MODEL is None:
        import torch
        from sentence_transformers import SentenceTransformer
        # ★ CPU 上必须显式 float32。sentence-transformers 默认按权重 dtype 加载成
        #   bfloat16，而 Intel CPU 的 bf16 走软件模拟 —— 实测同一批 7 条签名文本
        #   （padded 7×302）bf16 26.61s vs fp32 4.40s，慢 6 倍。GPU 上 bf16 才是快路径。
        kw = {} if torch.cuda.is_available() else {"model_kwargs": {"dtype": torch.float32}}
        _ST_MODEL = SentenceTransformer(EMBED_MODEL, local_files_only=True, **kw)
    return _ST_MODEL


def matcher(ms_sig, ps, rec, struct_infos: dict, alpha: float = 0.5,
            use_bert: bool = True) -> list[tuple[str, float, float, float]]:
    """返回 [(candidate_id, fused, cosine, bert)]，按 fused 降序。

    ★ 签名文本用官方 summaries.py 构造，不自己拼 —— 必须与论文/BERT-Sim
      训练时的格式完全一致（含 record_id / precursor_mz / likely_ion_forms 等行）。
    """
    import numpy as np
    from casmi_pipeline.summaries import (
        make_ms_summary_text, make_structure_summary_text,
        normalize_ms_analysis, normalize_structure_analysis,
    )
    st = _get_st()
    ids = list(struct_infos)
    ms_text = make_ms_summary_text(
        rec, ps, infer_ms_mass_anchor(rec["parent_mz"], rec["ion_mode"], rec["charge"]),
        normalize_ms_analysis(ms_sig))
    st_texts = [
        make_structure_summary_text(
            {"record_id": i, "smiles": struct_infos[i]["smiles"]},
            struct_infos[i]["features"],
            normalize_structure_analysis(struct_infos[i]["signature"]))
        for i in ids
    ]
    vecs = st.encode([ms_text] + st_texts, normalize_embeddings=True,
                     show_progress_bar=False, convert_to_numpy=True)
    mv = vecs[0]
    cos = [float(np.dot(mv, v)) for v in vecs[1:]]

    bert = [0.0] * len(ids)
    if use_bert:
        try:
            from casmi_pipeline.bert_sim_scorer import BertSimScorer
            scorer = BertSimScorer(str(REPO / "models" / "bert_sim"))
            bert = scorer.score_batch([ms_text] * len(ids), st_texts)
        except Exception as e:
            print(f"    [warn] BERT-Sim 不可用（{e.__class__.__name__}），alpha→1.0")
            alpha = 1.0
    # BERT-Sim 塌缩时（全相同）退化为纯余弦，避免拉平分数
    if bert and max(bert) - min(bert) < 1e-3:
        alpha = 1.0

    fused = [alpha * c + (1 - alpha) * b for c, b in zip(cos, bert)]
    rows = list(zip(ids, fused, cos, bert))
    rows.sort(key=lambda r: -r[1])
    return rows


def _skeleton_key(smiles: str) -> str:
    """InChIKey 第一段 = 骨架层（忽略立体化学与质子化）。

    ★ 为什么需要这个：PubChem 把同一化合物的不同立体表示登记成不同 CID
      （实测 laudanosine CID73397 与 (+-)-Laudanosine CID15548 骨架相同；
       Bicuculline 与其 3 个立体变体骨架全同）。
      常规 MS2 **无法区分立体异构体**，严格按 CID 判命中会把「答对了骨架」
      误判为失败。质谱领域标准做法是按骨架层评价。
    """
    try:
        from rdkit import Chem
        m = Chem.MolFromSmiles(smiles)
        if m is None:
            return ""
        k = Chem.MolToInchiKey(m)
        return k.split("-")[0] if k else ""
    except Exception:
        return ""


def rerank(ms_sig, ps, rec, struct_infos, ranked, model: str, api_url: str = "") -> tuple[list[str], dict]:
    query_row = {
        "spectrumid": rec["record_id"],
        "res_ms_ana": {"analysis_row": {
            "ms_analysis": ms_sig, "peak_summary": ps, "normalized_record": rec}},
        "ms_mass_anchor": infer_ms_mass_anchor(rec["parent_mz"], rec["ion_mode"], rec["charge"]),
    }
    cand_rows = []
    for cid, *_ in ranked:
        info = struct_infos[cid]
        sig = info["signature"]
        cand_rows.append({
            "candidate_id": cid,
            "res_smile_ana": {"analysis_row": {
                "structure_analysis": {
                    **(sig.get("structure_profile", {}) or {}),
                    **(sig.get("fragmentation_priors", {}) or {}),
                    "retrieval_terms": sig.get("retrieval_terms"),
                },
                "structure_features": info["features"],
                "normalized_record": {"smiles": info["smiles"]},
            }},
        })
    prompts = build_rerank_prompts(query_row, cand_rows)
    msgs = build_llm_messages(prompts["ranking_system_prompt"], prompts["ranking_user_prompt"])
    try:
        # ★ 重排与文本化要分开对待：
        #   文本化 = 结构化抽取，thinking 纯浪费（实测 83s→5.9s，质量不降）；
        #   重排   = 多证据权衡推理，thinking 有实质贡献。实测同一批候选，
        #            关 thinking 的重排把初排第 1 的真值压到第 4。
        #   所以这里显式打开，覆盖 llm_backend 的全局默认 False。
        resp = chat_completion(model=model, messages=msgs, temperature=0.1,
                              timeout=600, api_url=api_url,
                              extra_body={"enable_thinking": True})
        parsed = extract_json_object(extract_message_content(resp))
        reasoning = ""
        try:
            choices = resp.get("choices") or []
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                reasoning = str(msg.get("reasoning_content") or "").strip()
        except Exception:
            reasoning = ""
        if reasoning and isinstance(parsed, dict):
            parsed["_reasoning_content"] = reasoning
        order = parsed.get("ranked_record_ids")
        if isinstance(order, list) and order:
            valid = [c for c in order if c in struct_infos]
            missing = [c for c in struct_infos if c not in valid]
            return valid + missing, parsed
        top = parsed.get("top_choice_record_id")
        if top:
            rest = [c for c in struct_infos if c != top]
            return [top] + rest, parsed
    except Exception as e:
        print(f"    [warn] 重排失败（{e.__class__.__name__}）: {str(e)[:160]}")
    return [c for c, *_ in ranked], {}


# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="MGF/MSP/.ms 文件或目录")
    ap.add_argument("--output-dir", default="")
    ap.add_argument("--max-candidates", type=int, default=10)
    ap.add_argument("--ms-model", default=LOCAL_MODEL,
                    help=f"质谱文本化后端，默认本地 {LOCAL_MODEL}（零 API 成本、行为稳定）。"
                         f"要走 API 传 {API_TEXT_MODEL} 或直接用 --fast-api")
    ap.add_argument("--structure-model", default=LOCAL_MODEL,
                    help=f"结构文本化后端，默认本地 {LOCAL_MODEL}（强制串行）。"
                         f"API 后端会自动并发，见 --text-workers")
    ap.add_argument("--rerank-model", default="maas:qwen3.5-plus",
                    help="重排后端。重排会显式开启 thinking —— 实测关掉会把真值从第 1 压到第 4，不要关")
    ap.add_argument("--api-url", default="")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--no-bert", action="store_true", default=True,
                    help="跳过 BERT-Sim（默认跳过：已确认权重塌缩，加载纯浪费 30s）")
    ap.add_argument("--use-bert", action="store_true",
                    help="强制启用 BERT-Sim（拿到好权重后再用）")
    ap.add_argument("--alpha", type=float, default=0.5)
    ap.add_argument("--min-intensity-ratio", type=float, default=0.005,
                    help="按基峰比例过滤噪声峰，默认 0.5%%")
    ap.add_argument("--local-library", default="", help="本地 SMILES 库 csv/tsv/txt")
    ap.add_argument("--split-collisions", action="store_true",
                    help="不同碰撞能量当独立样本（默认合并）")
    ap.add_argument("--text-workers", type=int, default=6,
                    help="结构文本化并发数（仅 API 后端生效；local: 后端强制串行）。"
                         "实测 6 候选并发 7.4s vs 串行 542.8s")
    ap.add_argument("--local-text", action="store_true",
                    help="（已是默认行为，保留此开关仅为兼容旧命令行）强制本地文本化")
    ap.add_argument("--fast-api", action="store_true",
                    help=f"★ 自愿开启 API 提速：文本化改用 {API_TEXT_MODEL}（关 thinking + 并发），"
                         "单谱约 636s→165s。代价：LLM 自由文本字段每次措辞不同，"
                         "排名可能摇摆（骨架已被 RDKit 护栏锁死，其余字段仍有方差）")
    ap.add_argument("--no-scaffold-guard", action="store_true",
                    help="关掉 RDKit 确定性骨架护栏，100%% 复刻原仓库行为。"
                         "护栏本身无随机、不引入不确定性，只是把 LLM 猜错的骨架纠正为化学事实，"
                         "一般不建议关")
    args = ap.parse_args()

    global _SCAFFOLD_GUARD
    _SCAFFOLD_GUARD = not args.no_scaffold_guard

    if args.fast_api:
        args.ms_model = API_TEXT_MODEL
        args.structure_model = API_TEXT_MODEL
    if args.local_text:
        args.ms_model = LOCAL_MODEL
        args.structure_model = LOCAL_MODEL

    if args.api_url:
        os.environ["MS2AGENT_BASE_URL"] = args.api_url

    # 文本化走 API 时提前检查凭据，别等跑到一半才报错
    _api_models = [args.ms_model, args.structure_model]
    if not args.no_rerank:
        _api_models.append(args.rerank_model)
    _needs_api = any(not m.startswith("local:") for m in _api_models)
    if _needs_api:
        _base = env_or_user("MS2AGENT_BASE_URL")
        _key = env_or_user("DASHSCOPE_API_KEY")
        if not _key or not _base:
            print("文本化/重排需要 API 凭据，但环境变量缺失：")
            if not _key:
                print("  - DASHSCOPE_API_KEY 未设置")
            if not _base:
                print("  - MS2AGENT_BASE_URL 未设置（阿里云专属实例端点）")
            print("默认文本化已是本地模式，无需 API。若只想完全离线跑，加 --no-rerank 跳过重排")
            return 2

    inp = Path(args.input)
    if not inp.exists():
        print(f"输入不存在: {inp}")
        return 2

    specs = (load_dir(inp, merge_collisions=not args.split_collisions,
                      min_intensity_ratio=args.min_intensity_ratio)
             if inp.is_dir() else
             load_spectra(inp, merge_collisions=not args.split_collisions,
                          min_intensity_ratio=args.min_intensity_ratio))
    if not specs:
        print("没解析出任何 MS2 谱。检查文件是否含 MSLEVEL=2 或 >collision 段。")
        return 2

    ts = time.strftime("%Y%m%d_%H%M%S")
    outdir = Path(args.output_dir) if args.output_dir else REPO / "outputs" / "real_run" / ts
    outdir.mkdir(parents=True, exist_ok=True)

    print("=" * 74)
    print(f"  MS2Agent 真实数据流水线   {len(specs)} 条谱")
    _tw = 1 if args.structure_model.startswith("local:") else max(1, args.text_workers)
    print(f"  质谱文本化 {args.ms_model}"
          + ("  [thinking 关]" if not args.ms_model.startswith("local:") else ""))
    print(f"  结构文本化 {args.structure_model}"
          + (f"  [thinking 关, 并发×{_tw}]" if _tw > 1 else "  [串行]"))
    print(f"  重排   {'(跳过)' if args.no_rerank else args.rerank_model + '  [thinking 开 · 推理有价值]'}")
    print(f"  骨架护栏 {'开（RDKit 确定性，无随机）' if _SCAFFOLD_GUARD else '关（原仓库行为）'}")
    print(f"  候选上限 {args.max_candidates}   噪声过滤 {args.min_intensity_ratio:.3%}")
    print(f"  输出 {outdir}")
    print("=" * 74)

    cache = {} if args.no_cache else _load_sig_cache()
    use_cache = not args.no_cache
    session = requests.Session()
    all_results = []
    t_all = time.time()

    # ★ 增量落盘：每条谱跑完立刻写盘。长时间任务可能被中断（实测过），
    #   全攒到最后一次性写会丢掉全部已完成结果。
    partial_path = outdir / "results.json"

    def _flush() -> None:
        partial_path.write_text(
            json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
        with (outdir / "summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["化合物", "源文件", "precursor_mz", "加合物", "分子式", "峰数",
                        "候选数", "真值CID", "初排排名", "终排排名", "骨架层排名", "重排置信度", "耗时s"])
            for r in all_results:
                w.writerow([r["compound_name"], r["source_file"], r["parent_mz"], r["adduct"],
                            r["formula"], r["n_peaks"], r["n_candidates"], r["truth_candidate_id"],
                            r["initial_rank"], r["final_rank"], r.get("skeleton_rank"),
                            r["rerank_confidence"], r["elapsed_s"]])

    for si, spec in enumerate(specs, 1):
        print(f"\n[{si}/{len(specs)}] {spec['compound_name'] or spec['spectrum_id']}"
              f"  precursor={spec['parent_mz']:.4f}  {spec.get('adduct') or ''}"
              f"  {len(spec['peaks'])} 峰")
        t_spec = time.time()

        # 1. 候选检索
        cands = search_candidates(
            spec, max_candidates=args.max_candidates, session=session,
            local_library=args.local_library or None)
        if not cands:
            print("    没找到候选，跳过")
            continue
        truth_ids = [c["candidate_id"] for c in cands if c["is_truth"]]
        print(f"    候选 {len(cands)} 个" + (f"，真值 {truth_ids[0]}" if truth_ids else "（无真值标注）"))

        # 2. 质谱文本化
        t = time.time()
        ms_sig, ps, rec = ms_signature(spec, args.ms_model, cache, use_cache)
        print(f"    质谱签名 [{time.time() - t:.1f}s]")

        # 3. 结构文本化
        #    ★ 候选之间彼此独立，API 后端可并发；本地后端必须串行
        #      （单例模型 + CPU 已满线程，并发只会互相抢核，实测无收益）。
        t = time.time()
        infos: dict[str, dict] = {}
        _is_local = args.structure_model.startswith("local:")
        _workers = 1 if _is_local else max(1, args.text_workers)

        def _one_struct(c):
            # 每线程独立 Session：requests.Session 非线程安全
            s = session if _workers == 1 else requests.Session()
            r = structure_signature(c, args.structure_model, cache, use_cache, s)
            return c, {**r, "smiles": c["smiles"], "name": c["name"], "is_truth": c["is_truth"]}

        if _workers == 1:
            for c in cands:
                try:
                    c, v = _one_struct(c)
                    infos[c["candidate_id"]] = v
                except Exception as e:
                    print(f"    [warn] {c['candidate_id']} 结构文本化失败: {str(e)[:100]}")
        else:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=_workers) as ex:
                futs = {ex.submit(_one_struct, c): c for c in cands}
                for f in as_completed(futs):
                    c0 = futs[f]
                    try:
                        c, v = f.result()
                        infos[c["candidate_id"]] = v
                    except Exception as e:
                        print(f"    [warn] {c0['candidate_id']} 结构文本化失败: {str(e)[:100]}")
        if not infos:
            print("    所有候选都失败，跳过")
            continue
        print(f"    结构签名 {len(infos)} 个 [{time.time() - t:.1f}s]"
              + (f"  并发×{_workers}" if _workers > 1 else ""))

        # 4. Matcher
        t = time.time()
        ranked = matcher(ms_sig, ps, rec, infos, args.alpha, use_bert=args.use_bert)
        print(f"    初排 [{time.time() - t:.1f}s]")
        init_order = [c for c, *_ in ranked]
        init_rank = (init_order.index(truth_ids[0]) + 1) if truth_ids and truth_ids[0] in init_order else None

        # 5. Reranker
        if args.no_rerank:
            final_order, rr = init_order, {}
        else:
            t = time.time()
            final_order, rr = rerank(ms_sig, ps, rec, infos, ranked, args.rerank_model, args.api_url)
            print(f"    重排 [{time.time() - t:.1f}s]  confidence={rr.get('confidence', '?')}")
            if rr.get("ranking_tags"):
                print(f"      证据: {', '.join(rr['ranking_tags'][:6])}")

        final_rank = (final_order.index(truth_ids[0]) + 1) if truth_ids and truth_ids[0] in final_order else None

        # 打印 Top-5
        print(f"    ── 排序结果 ──")
        score_map = {c: (f, co, be) for c, f, co, be in ranked}
        for i, cid in enumerate(final_order[:5], 1):
            info = infos[cid]
            f, co, be = score_map.get(cid, (0, 0, 0))
            mark = "  ★真值" if info["is_truth"] else ""
            ir = init_order.index(cid) + 1
            arrow = f"(初排{ir})" if ir != i else ""
            print(f"      {i}. {cid:<12} {info['name'][:34]:<34} cos={co:.4f} {arrow}{mark}")

        # 骨架层排名（忽略立体异构体差异）
        truth_skel = ""
        if truth_ids:
            truth_skel = _skeleton_key(infos[truth_ids[0]]["smiles"])
        skel_rank = None
        if truth_skel:
            for i, cid in enumerate(final_order, 1):
                if _skeleton_key(infos[cid]["smiles"]) == truth_skel:
                    skel_rank = i
                    break

        if final_rank:
            moved = f"  初排 {init_rank} → 终排 {final_rank}" if init_rank else ""
            extra = ""
            if skel_rank and skel_rank != final_rank:
                extra = f"   骨架层排名 {skel_rank}（立体异构体视为同一化合物）"
            print(f"    真值排名: {final_rank}{moved}{extra}")

        all_results.append({
            "skeleton_rank": skel_rank,
            "truth_skeleton": truth_skel,
            "spectrum_id": spec["spectrum_id"],
            "compound_name": spec["compound_name"],
            "source_file": spec["source_file"],
            "parent_mz": spec["parent_mz"],
            "adduct": spec.get("adduct", ""),
            "formula": spec.get("formula", ""),
            "n_peaks": len(spec["peaks"]),
            "n_candidates": len(infos),
            "truth_candidate_id": truth_ids[0] if truth_ids else None,
            "initial_rank": init_rank,
            "final_rank": final_rank,
            "final_order": final_order,
            "rerank_confidence": rr.get("confidence"),
            "rerank_tags": rr.get("ranking_tags", []),
            "scores": [{"candidate_id": c, "name": infos[c]["name"],
                        "fused": f, "cosine": co, "bert_sim": be,
                        "is_truth": infos[c]["is_truth"]} for c, f, co, be in ranked],
            "elapsed_s": round(time.time() - t_spec, 1),
        })
        _flush()   # ★ 立刻落盘，中断也不丢

    # ---- 汇总 ----
    print("\n" + "=" * 74)
    print(f"  汇总   总耗时 {time.time() - t_all:.1f}s")
    print("=" * 74)
    graded = [r for r in all_results if r["final_rank"]]
    if graded:
        n = len(graded)
        r1 = sum(1 for r in graded if r["final_rank"] == 1)
        r3 = sum(1 for r in graded if r["final_rank"] <= 3)
        r5 = sum(1 for r in graded if r["final_rank"] <= 5)
        i1 = sum(1 for r in graded if r["initial_rank"] == 1)
        sk = [r for r in graded if r.get("skeleton_rank")]
        s1 = sum(1 for r in sk if r["skeleton_rank"] == 1)
        s3 = sum(1 for r in sk if r["skeleton_rank"] <= 3)
        print(f"  可评估 {n} 条")
        print(f"  初排 Recall@1 = {i1}/{n} = {i1 / n:.3f}")
        print(f"  终排 Recall@1 = {r1}/{n} = {r1 / n:.3f}   "
              f"@3 = {r3 / n:.3f}   @5 = {r5 / n:.3f}    （严格 CID 匹配）")
        if sk:
            print(f"  骨架层 Recall@1 = {s1}/{len(sk)} = {s1 / len(sk):.3f}   "
                  f"@3 = {s3 / len(sk):.3f}    （★立体异构体视为同一化合物）")
            print(f"\n  说明：常规 MS2 无法区分立体异构体。PubChem 把同一化合物的")
            print(f"        不同立体表示登记成不同 CID，所以严格匹配会低估准确率。")
            print(f"        骨架层用 InChIKey 第一段判定，是质谱领域的标准口径。")
        print(f"\n  {'化合物':<16} {'初排':>4} {'终排':>4} {'骨架':>4}  变化")
        for r in graded:
            d = r["initial_rank"] - r["final_rank"]
            arrow = f"↑{d}" if d > 0 else (f"↓{-d}" if d < 0 else "—")
            sr = r.get("skeleton_rank") or "-"
            print(f"  {r['compound_name'][:16]:<16} {r['initial_rank']:>4} {r['final_rank']:>4} {str(sr):>4}  {arrow}")

    _flush()   # 复用增量落盘逻辑，保证列定义一致
    # 明细长表
    with (outdir / "candidates.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["化合物", "候选ID", "候选名", "融合分", "余弦", "BERT-Sim", "是否真值", "终排名"])
        for r in all_results:
            for s in r["scores"]:
                fr = r["final_order"].index(s["candidate_id"]) + 1 if s["candidate_id"] in r["final_order"] else ""
                w.writerow([r["compound_name"], s["candidate_id"], s["name"],
                            round(s["fused"], 6), round(s["cosine"], 6), round(s["bert_sim"], 6),
                            int(s["is_truth"]), fr])
    print(f"\n  已写出:\n    {outdir / 'results.json'}\n    {outdir / 'summary.csv'}\n    {outdir / 'candidates.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
# -*- coding: utf-8 -*-
"""候选结构检索：按分子式 / 精确质量从 PubChem 拉候选，或读本地库。

这是官方仓库缺失的一环 —— 它只有「按 SMILES 查 CID」，没有「按质量找候选」，
所以主流程要求的 retrieval_top50 一直没人生成。

三种候选来源：
    1. formula   : 已知分子式（.ms 文件自带 >formula），直接 fastformula 检索
    2. mass      : 只知 precursor m/z，先按质量窗口搜分子式，再取结构
    3. local     : 本地 SMILES 库（csv/tsv/txt，含 smiles 列）

★ 真值处理：验证准确率时必须保证正确化合物在候选里，否则 Recall 永远是 0。
   `ensure_truth` 会按化合物名查 PubChem 拿到 SMILES 并强制插入候选集，
   同时标记 is_truth=True。这模拟的是「候选检索召回了正确结构」的理想前置条件，
   与论文设定一致（论文也是在 retrieval_top50 已含真值的前提下评重排）。
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

PUG = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
_CACHE_DIR = Path(__file__).resolve().parents[2] / "outputs" / "pubchem_cache"

# 常见加合物 → (质量偏移, 说明)。正离子为主，负离子补充。
ADDUCT_DELTA = {
    "[M+H]+": 1.007276,
    "[M+Na]+": 22.989218,
    "[M+K]+": 38.963158,
    "[M+NH4]+": 18.033823,
    "[M+H-H2O]+": -17.002740,
    "[M-H]-": -1.007276,
    "[M+Cl]-": 34.969402,
    "[M+FA-H]-": 44.998201,
    "[M+HCOO]-": 44.998201,
}
PROTON = 1.007276


def _cache_path(key: str) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)[:120]
    return _CACHE_DIR / f"{safe}.json"


def _cached_get(url: str, cache_key: str, session: requests.Session,
                timeout: int = 60, retries: int = 2) -> Optional[Dict[str, Any]]:
    p = _cache_path(cache_key)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    for attempt in range(retries + 1):
        try:
            r = session.get(url, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                return data
            if r.status_code in (404, 400):
                return None
            # 503 = PubChem 限流，等一下
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def neutral_mass_from_precursor(precursor_mz: float, adduct: str = "[M+H]+",
                                charge: int = 1) -> float:
    delta = ADDUCT_DELTA.get(adduct.strip(), PROTON)
    return (precursor_mz - delta) * abs(charge) if charge else precursor_mz - delta


# ---------------------------------------------------------------------------
# PubChem 查询
# ---------------------------------------------------------------------------
def cids_by_formula(formula: str, session: requests.Session,
                    max_cids: int = 300) -> List[int]:
    url = f"{PUG}/compound/fastformula/{formula}/cids/JSON"
    data = _cached_get(url, f"formula_{formula}", session)
    if not data:
        return []
    cids = data.get("IdentifierList", {}).get("CID", [])
    return cids[:max_cids]


def cid_by_name(name: str, session: requests.Session) -> Optional[int]:
    url = f"{PUG}/compound/name/{requests.utils.quote(name)}/cids/JSON"
    data = _cached_get(url, f"name_{name}", session)
    if not data:
        return None
    cids = data.get("IdentifierList", {}).get("CID", [])
    return cids[0] if cids else None


def properties_by_cids(cids: List[int], session: requests.Session,
                       batch: int = 100) -> List[Dict[str, Any]]:
    """批量取 SMILES / 分子式 / 精确质量 / 名称。"""
    out: List[Dict[str, Any]] = []
    props = "CanonicalSMILES,IsomericSMILES,MolecularFormula,MolecularWeight,IUPACName,Title"
    for i in range(0, len(cids), batch):
        chunk = cids[i:i + batch]
        idstr = ",".join(str(c) for c in chunk)
        # 新版 PubChem 用 SMILES / ConnectivitySMILES；老字段名做兜底
        for propset in ("SMILES,MolecularFormula,MolecularWeight,Title",
                        "CanonicalSMILES,MolecularFormula,MolecularWeight,Title"):
            url = f"{PUG}/compound/cid/{idstr}/property/{propset}/JSON"
            data = _cached_get(url, f"props_{propset.split(',')[0]}_{idstr[:60]}_{len(chunk)}", session)
            if data and "PropertyTable" in data:
                out.extend(data["PropertyTable"]["Properties"])
                break
    return out


def _norm_prop(p: Dict[str, Any]) -> Dict[str, Any]:
    smi = (p.get("SMILES") or p.get("IsomericSMILES") or
           p.get("CanonicalSMILES") or p.get("ConnectivitySMILES") or "")
    return {
        "cid": p.get("CID"),
        "smiles": smi,
        "formula": p.get("MolecularFormula", ""),
        "mw": p.get("MolecularWeight"),
        "name": p.get("Title") or p.get("IUPACName") or "",
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def search_candidates(spec: Dict[str, Any],
                      max_candidates: int = 20,
                      ensure_truth: bool = True,
                      session: Optional[requests.Session] = None,
                      local_library: Optional[str | Path] = None,
                      mass_tolerance_ppm: float = 10.0,
                      verbose: bool = True) -> List[Dict[str, Any]]:
    """返回候选列表，每项含 candidate_id / smiles / formula / name / is_truth。

    spec 需含 parent_mz；可选 formula / compound_name / adduct。
    """
    session = session or requests.Session()
    truth_name = (spec.get("compound_name") or "").strip()
    formula = (spec.get("formula") or "").strip()
    adduct = (spec.get("adduct") or "[M+H]+").strip()

    cands: List[Dict[str, Any]] = []
    truth_cid = None
    truth_smiles = ""

    # ---- 1. 先拿真值（保证它在候选里）----
    if ensure_truth and truth_name:
        truth_cid = cid_by_name(truth_name, session)
        if truth_cid:
            props = properties_by_cids([truth_cid], session)
            if props:
                t = _norm_prop(props[0])
                truth_smiles = t["smiles"]
                if not formula:
                    formula = t["formula"]
                if verbose:
                    print(f"    真值: {truth_name} → CID {truth_cid}  {t['formula']}")

    # ---- 2. 本地库优先 ----
    if local_library:
        cands = _load_local_library(local_library, spec, mass_tolerance_ppm, adduct)
        if verbose:
            print(f"    本地库候选 {len(cands)} 个")

    # ---- 3. PubChem 按分子式 ----
    if not cands and formula:
        cids = cids_by_formula(formula, session, max_cids=max_candidates * 15)
        if verbose:
            print(f"    分子式 {formula} → PubChem {len(cids)} 个 CID")
        # 真值 CID 提到最前，保证不被截断丢掉
        if truth_cid and truth_cid in cids:
            cids.remove(truth_cid)
            cids.insert(0, truth_cid)
        elif truth_cid:
            cids.insert(0, truth_cid)
        take = cids[:max_candidates]
        props = properties_by_cids(take, session)
        cands = [_norm_prop(p) for p in props if _norm_prop(p)["smiles"]]

    # ---- 4. 兜底：只有真值 ----
    if not cands and truth_smiles:
        cands = [{"cid": truth_cid, "smiles": truth_smiles,
                  "formula": formula, "mw": None, "name": truth_name}]

    # ---- 5. 组装 + 标真值 ----
    out: List[Dict[str, Any]] = []
    seen = set()
    for c in cands:
        smi = c.get("smiles", "")
        if not smi or smi in seen:
            continue
        seen.add(smi)
        is_truth = bool(
            (truth_cid and c.get("cid") == truth_cid) or
            (truth_name and c.get("name", "").lower() == truth_name.lower()) or
            (truth_smiles and smi == truth_smiles)
        )
        out.append({
            "candidate_id": f"CID{c.get('cid')}" if c.get("cid") else f"C{len(out) + 1}",
            "smiles": smi,
            "formula": c.get("formula", ""),
            "name": c.get("name", ""),
            "cid": c.get("cid"),
            "is_truth": is_truth,
        })

    # 真值不在里面就强制插进去
    if ensure_truth and truth_smiles and not any(c["is_truth"] for c in out):
        out.insert(0, {
            "candidate_id": f"CID{truth_cid}" if truth_cid else "TRUTH",
            "smiles": truth_smiles, "formula": formula,
            "name": truth_name, "cid": truth_cid, "is_truth": True,
        })
        if verbose:
            print(f"    真值不在检索结果中，已强制插入")

    return out[:max_candidates]


def _load_local_library(path: str | Path, spec: Dict[str, Any],
                        tol_ppm: float, adduct: str) -> List[Dict[str, Any]]:
    """本地库：csv/tsv 需含 smiles 列（可选 name/formula）；txt 每行一个 SMILES。"""
    p = Path(path)
    target_neutral = neutral_mass_from_precursor(spec["parent_mz"], adduct, spec.get("charge", 1))
    rows: List[Dict[str, Any]] = []

    if p.suffix.lower() in (".csv", ".tsv"):
        delim = "\t" if p.suffix.lower() == ".tsv" else ","
        with p.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f, delimiter=delim):
                low = {k.lower().strip(): v for k, v in row.items() if k}
                smi = low.get("smiles", "")
                if smi:
                    rows.append({"smiles": smi, "name": low.get("name", ""),
                                 "formula": low.get("formula", ""), "cid": None})
    else:
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip().split("\t")[0].split(",")[0]
            if s and not s.lower().startswith("smiles"):
                rows.append({"smiles": s, "name": "", "formula": "", "cid": None})

    # 用 RDKit 算精确质量做窗口过滤
    try:
        from rdkit import Chem
        from rdkit.Chem import Descriptors, rdMolDescriptors
        out = []
        for r in rows:
            mol = Chem.MolFromSmiles(r["smiles"])
            if mol is None:
                continue
            exact = rdMolDescriptors.CalcExactMolWt(mol)
            if abs(exact - target_neutral) / target_neutral * 1e6 <= tol_ppm:
                r["formula"] = r["formula"] or rdMolDescriptors.CalcMolFormula(mol)
                r["mw"] = exact
                out.append(r)
        return out
    except ImportError:
        return rows
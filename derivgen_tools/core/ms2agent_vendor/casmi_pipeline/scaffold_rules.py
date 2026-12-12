# -*- coding: utf-8 -*-
"""确定性骨架判定 —— 给 LLM 文本化加一道「不许胡说」的护栏。

为什么需要这个模块
------------------
2026-11-23 重复性实测：同一个 SMILES（PubChem 官方，RDKit 校验分子式 C16H12O5）
连打 3 次 qwen3.5-plus（temperature=0.1、thinking 关），Glycitein 的 scaffold 给出：

    #1 chromone      #2 flavone      #3 isoflavone

**三次三个答案，而且 #2 是化学上错的** —— Glycitein 是异黄酮（3-苯基色原酮），
flavone 是 2-苯基色原酮，两者苯基挂的位置不同，正是本任务要区分的关键。
Prunetin 同样在 isoflavone / flavone_core 之间摇摆。

后果：文本化输出不可复现 → 初排余弦抖动 → 真值排名在 1 和 4 之间跳。
实测同一张谱两次跑：163.1s/排名4 与 165.8s/排名1，候选集完全相同。
所以「换 API 提速」这件事本身成立（23×），但**不能把骨架这种可确定性计算的
事实交给 LLM 猜**。

本模块用 RDKit 环拓扑给出确定答案，作为 payload 里的既定事实喂给 LLM，
让它只负责「描述」而不负责「判断」。判定逻辑不依赖芳香感知（醌环羰基碳非芳香，
全芳香 SMARTS 会漏），改用环拓扑 + 最短路径，实测 6/6 全对。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# 骨架标签受控词表：LLM 只能从这里选，不许自创 flavone_core / benzopyran_phenyl 之类
SCAFFOLD_VOCAB = [
    "isoflavone",       # 3-苯基色原酮
    "flavone",          # 2-苯基色原酮
    "flavonol",         # 3-羟基黄酮
    "flavanone",        # 二氢黄酮
    "chromone",         # 色原酮（无外挂苯基）
    "anthraquinone",    # 蒽醌
    "coumarin",         # 香豆素
    "benzofuran",       # 苯并呋喃
    "other",
]


def _six_rings(mol) -> List[set]:
    return [set(r) for r in mol.GetRingInfo().AtomRings() if len(r) == 6]


def _ring_keto(mol, ring: set) -> List[int]:
    """环上带「环外双键 O」的碳（即环内羰基碳）。"""
    out = []
    for i in ring:
        a = mol.GetAtomWithIdx(i)
        if a.GetSymbol() != "C":
            continue
        for nb in a.GetNeighbors():
            if nb.GetSymbol() == "O" and nb.GetIdx() not in ring:
                b = mol.GetBondBetweenAtoms(i, nb.GetIdx())
                if b is not None and b.GetBondTypeAsDouble() == 2.0:
                    out.append(i)
                    break
    return out


def _all_carbon(mol, ring: set) -> bool:
    return all(mol.GetAtomWithIdx(i).GetSymbol() == "C" for i in ring)


def _dist(mol, i: int, j: int) -> int:
    """键数距离。★ RDKit 的 GetShortestPath(i, i) 会抛 Invariant Violation，必须先判等。"""
    if i == j:
        return 0
    from rdkit import Chem
    return len(Chem.GetShortestPath(mol, i, j)) - 1


def detect_scaffold(smiles: str) -> Dict[str, Any]:
    """返回 {'scaffold': 受控标签, 'evidence': 人类可读依据, 'confidence': ...}。

    只用 RDKit，无网络、无 LLM，同一 SMILES 永远同一答案。
    """
    from rdkit import Chem

    mol = Chem.MolFromSmiles(smiles or "")
    if mol is None:
        return {"scaffold": None, "evidence": "SMILES 解析失败", "confidence": "none"}

    six = _six_rings(mol)

    # ---- 蒽醌：三个线性稠合六元环，中间环含 2 个羰基碳 ----
    #      不能用全芳香 SMARTS —— 中间醌环的羰基碳不是芳香原子。
    for mid in six:
        keto = _ring_keto(mol, mid)
        if len(keto) != 2:
            continue
        sides = [r for r in six if r is not mid and len(r & mid) == 2 and _all_carbon(mol, r)]
        if len(sides) >= 2:
            return {"scaffold": "anthraquinone",
                    "evidence": "三个线性稠合六元环，中间环含 2 个环内羰基碳",
                    "confidence": "high"}

    # ---- 色原酮家族：含 1 个环内 O 的六元环 + 环内羰基 + 稠合苯环 ----
    for py in six:
        oxs = [i for i in py if mol.GetAtomWithIdx(i).GetSymbol() == "O"]
        if len(oxs) != 1:
            continue
        ring_o = oxs[0]
        keto = _ring_keto(mol, py)
        if not keto:
            continue
        fused = [r for r in six if r is not py and len(r & py) == 2 and _all_carbon(mol, r)]
        if not fused:
            continue
        core = py | fused[0]

        # 外挂苯基（与核心不共享原子，单键相连）
        pendant = None
        for r in six:
            if r & core or not _all_carbon(mol, r):
                continue
            links = [(i, j) for i in r for j in core
                     if mol.GetBondBetweenAtoms(i, j) is not None]
            if links and links[0][1] in py:
                pendant = links[0][1]
                break

        if pendant is None:
            # 香豆素：羰基碳直接邻接环内 O（内酯）；否则是色原酮
            if any(_dist(mol, k, ring_o) == 1 for k in keto):
                return {"scaffold": "coumarin",
                        "evidence": "苯并吡喃酮，羰基碳直接邻接环内氧（内酯），无外挂苯基",
                        "confidence": "high"}
            return {"scaffold": "chromone",
                    "evidence": "苯并吡喃酮核心，无外挂苯基",
                    "confidence": "medium"}

        # ★ 关键判别：外挂苯基在吡喃酮环上的位置
        #   到环内 O 距离 1 + 到羰基碳距离 2  → 2-位 → flavone
        #   到环内 O 距离 2 + 到羰基碳距离 1  → 3-位 → isoflavone
        d_o = _dist(mol, pendant, ring_o)
        d_k = min(_dist(mol, pendant, k) for k in keto)

        # ★ 先判 C2–C3 饱和度：二氢黄酮（flavanone）的 pendant 碳是 sp3，
        #   且它到羰基碳走的是 C3（单键）。Naringenin 就属这类，
        #   若只按 d_o/d_k 判会误落到 flavone。
        pa = mol.GetAtomWithIdx(pendant)
        if pa.GetHybridization().name == "SP3":
            return {"scaffold": "flavanone",
                    "evidence": f"外挂苯基所连吡喃酮环碳为 sp3（C2–C3 饱和），距环内 O {d_o} 键",
                    "confidence": "high"}

        if d_o == 2 and d_k == 1:
            # 3-位有 OH 则是异黄酮醇，仍归 isoflavone（保留 flavonol 词给黄酮醇）
            return {"scaffold": "isoflavone",
                    "evidence": f"外挂苯基连在吡喃酮环 3-位（距环内 O {d_o} 键、距羰基碳 {d_k} 键）",
                    "confidence": "high"}
        if d_o == 1 and d_k == 2:
            # 3-位（羰基 α 位）带 OH → flavonol
            has_3oh = False
            for i in py:
                a = mol.GetAtomWithIdx(i)
                if a.GetSymbol() != "C" or i == pendant:
                    continue
                if any(_dist(mol, i, k) == 1 for k in keto) and \
                   any(nb.GetSymbol() == "O" and nb.GetDegree() == 1 for nb in a.GetNeighbors()):
                    has_3oh = True
            return {"scaffold": "flavonol" if has_3oh else "flavone",
                    "evidence": f"外挂苯基连在吡喃酮环 2-位（距环内 O {d_o} 键、距羰基碳 {d_k} 键）"
                                + ("，3-位带羟基" if has_3oh else ""),
                    "confidence": "high"}
        # C2–C3 饱和 → 二氢黄酮
        return {"scaffold": "flavanone",
                "evidence": f"苯并吡喃酮 + 外挂苯基，但位置不匹配 flavone/isoflavone"
                            f"（距 O {d_o}、距羰基 {d_k}）",
                "confidence": "low"}

    # ---- 苯并呋喃：五元含 O 环稠合苯环 ----
    five = [set(r) for r in mol.GetRingInfo().AtomRings() if len(r) == 5]
    for f in five:
        if sum(1 for i in f if mol.GetAtomWithIdx(i).GetSymbol() == "O") != 1:
            continue
        if any(len(r & f) == 2 and _all_carbon(mol, r) for r in six):
            return {"scaffold": "benzofuran",
                    "evidence": "含氧五元环稠合苯环", "confidence": "medium"}

    return {"scaffold": "other", "evidence": "未匹配已实现的骨架规则", "confidence": "low"}


def deterministic_facts(smiles: str) -> Dict[str, Any]:
    """给 LLM payload 用的确定性事实块。全部由 RDKit 算出，可复现。"""
    from rdkit import Chem
    from rdkit.Chem import Descriptors, rdMolDescriptors

    mol = Chem.MolFromSmiles(smiles or "")
    sc = detect_scaffold(smiles)
    if mol is None:
        return {"scaffold_fixed": None, "scaffold_evidence": sc["evidence"]}

    n_methoxy = len(mol.GetSubstructMatches(Chem.MolFromSmarts("[CH3][O][c,C]")))
    n_phenol = len(mol.GetSubstructMatches(Chem.MolFromSmarts("[OX2H][c]")))
    return {
        # ★ 既定事实，LLM 不得改写
        "scaffold_fixed": sc["scaffold"],
        "scaffold_evidence": sc["evidence"],
        "scaffold_vocab": SCAFFOLD_VOCAB,
        "n_methoxy": n_methoxy,
        "n_phenolic_oh": n_phenol,
        "n_aromatic_rings": rdMolDescriptors.CalcNumAromaticRings(mol),
        "n_rotatable_bonds": rdMolDescriptors.CalcNumRotatableBonds(mol),
        "tpsa": round(Descriptors.TPSA(mol), 2),
        # 甲氧基存在 → CH3 丢失（15 Da）必然可能，不该让 LLM 猜
        "ch3_loss_expected": n_methoxy > 0,
    }
from rdkit import Chem
from rdkit.Chem import Draw
from rdkit.Chem import rdFMCS
from rdkit.Chem.Draw import rdMolDraw2D
import os

class DerivVisualizer:
    """
    Module 3: Interactive Visualization Engine
    Functionality: Generates highlighted comparison diagrams. 
    Enhanced with signature-based highlighting for large molecules.
    """
    def __init__(self):
        # Configure drawing options
        self.draw_opts = Draw.MolDrawOptions()
        self.draw_opts.addAtomIndices = False
        self.draw_opts.continuousHighlight = True
        
        # Pre-defined high-precision patterns for highlighting preset reagents
        # 3-NPH: Looking for the nitrophenyl-hydrazine/hydrazone part
        # FMP-10: Looking for the characteristic big aromatic system
        self.reagent_patterns = {
            "3-NPH": "[NH0,NH1,NH2][NH0,NH1,NH2]c1cccc(c1)[N+](=O)[O-]",
            "FMP-10": "c1ccc2c(c1)cc3ccc4cc[n+](C)cc4c3c2"
        }

    def get_comparison_svg(self, parent_smi, product_smi, size=(800, 400)):
        """Generates SVG with smart reagent-aware highlighting."""
        parent = Chem.MolFromSmiles(parent_smi)
        product = Chem.MolFromSmiles(product_smi)
        if not parent or not product: return None

        highlight_atoms = []
        
        # Strategy 1: Reagent-Aware Signature Matching (Absolute Accuracy)
        # This directly addresses the "red in the wrong place" issue by identifying the reagent fingerprint
        for r_name, smarts in self.reagent_patterns.items():
            pattern = Chem.MolFromSmarts(smarts)
            matches = product.GetSubstructMatches(pattern)
            if matches:
                # We take the first match. For multiple derivatives, 
                # we'd ideally highlight all, but this fixes the "misplaced" red.
                highlight_atoms = list(matches[0])
                # Special Case: 3-NPH often connects via C=N or C-N. 
                # We try to find the connection atom to make it look better.
                for match in matches:
                    for atom_idx in match:
                        atom = product.GetAtomWithIdx(atom_idx)
                        for neighbor in atom.GetNeighbors():
                            if neighbor.GetIdx() not in match:
                                # This neighbor is likely the connection point (the C in C=N-NH)
                                # We add it to highlight the full "derivatization site"
                                highlight_atoms.append(neighbor.GetIdx())
                break

        # Strategy 2: Fallback to MCS with high timeout and greedy matching
        if not highlight_atoms:
            # We use a 5 second timeout for massive molecules like Punicalagin
            res = rdFMCS.FindMCS([parent, product], 
                                 bondCompare=rdFMCS.BondCompare.CompareOrder,
                                 matchValences=False,
                                 timeout=5)
            if res.smartsString:
                mcs_mol = Chem.MolFromSmarts(res.smartsString)
                # Find atoms that are NOT part of the parent-like core
                match = product.GetSubstructMatch(mcs_mol)
                mcs_atoms = set(match)
                highlight_atoms = [a.GetIdx() for a in product.GetAtoms() if a.GetIdx() not in mcs_atoms]

        # Identify bonds connected to the highlight atoms
        highlight_bonds = []
        for bond in product.GetBonds():
            if bond.GetBeginAtomIdx() in highlight_atoms and bond.GetEndAtomIdx() in highlight_atoms:
                highlight_bonds.append(bond.GetIdx())

        # Rendering
        mols = [parent, product]
        img = Draw.MolsToGridImage(
            mols, 
            molsPerRow=2, 
            subImgSize=(size[0]//2, size[1]), 
            legends=["Original", "Derivatized (Highlighted)"],
            highlightAtomLists=[[], highlight_atoms],
            highlightBondLists=[[], highlight_bonds],
            useSVG=True
        )
        
        import re
        img = re.sub(r'width="\d+(\.\d+)?px"', 'width="100%"', img)
        img = re.sub(r'height="\d+(\.\d+)?px"', 'height="auto"', img)
        return img

    # ---- 碎片↔结构高亮联动（Identi-Hub 第四行右面板） ----
    # 两类映射：
    #   1) 试剂报告离子/标签碎片 → 现成试剂 SMARTS（确定性，单色）
    #   2) Δmass/碎片 m/z/语义行 → 通用质量驱动母体连通子集归属（解释性，双色）

    def _fmp_tag_atoms(self, mol):
        """FMP-10 标签原子集：吡啶鎓环命中 + 邻接检查 + 连通芳香环扩展（蒽基）。
        与 identi_engine.generate_theoretical_fragments 的判据一致，对芳香性感知差异稳健。"""
        patt = Chem.MolFromSmarts("[n+]1ccccc1")
        tag = set()
        for h in mol.GetSubstructMatches(patt):
            n_atom = mol.GetAtomWithIdx(h[0])
            if not any(nb.GetSymbol() == "C" and not nb.GetIsAromatic()
                       for nb in n_atom.GetNeighbors()):
                continue
            has_aryl = False
            for ring_idx in h[1:]:
                if any(nb.GetIdx() not in h and nb.GetIsAromatic() and nb.GetSymbol() == "C"
                       for nb in mol.GetAtomWithIdx(ring_idx).GetNeighbors()):
                    has_aryl = True
            if not has_aryl:
                continue
            tag.update(h)
            # N 上的甲基
            for nb in n_atom.GetNeighbors():
                if nb.GetSymbol() == "C" and not nb.GetIsAromatic():
                    tag.add(nb.GetIdx())
            # 扩展：从环碳出发收集所有相连的芳香碳（蒽基三环）
            frontier = list(h[1:])
            while frontier:
                idx = frontier.pop()
                for nb in mol.GetAtomWithIdx(idx).GetNeighbors():
                    if nb.GetIsAromatic() and nb.GetSymbol() == "C" and nb.GetIdx() not in tag:
                        tag.add(nb.GetIdx())
                        frontier.append(nb.GetIdx())
        return tag

    def _nph_tag_atoms(self, mol):
        patt = Chem.MolFromSmarts("NNc1cccc([N+](=O)[O-])c1")
        tag = set()
        for h in mol.GetSubstructMatches(patt):
            tag.update(h)
        return tag

    # FMP-10 标签特征质量（用于把碎片 m/z 分类到标签子结构）
    FMP_CATION_MZ = 268.1121   # C20H14N+ 完整标签阳离子
    FMP_FRAGMENT_MZ = 252.0813 # 标签脱甲基碎片（-CH4 近似，引擎启发式值）

    def _parent_atoms(self, mol, fmp, nph):
        """母体原子 = 全分子 − 标签原子（含连接原子归属判断）。"""
        tag = fmp | nph
        return {a.GetIdx() for a in mol.GetAtoms()} - tag

    def _fmp_core_atoms(self, mol, fmp):
        """FMP 标签中吡啶鎓环 + N-甲基（252 碎片对应的较小共轭部分）。"""
        core = set()
        patt = Chem.MolFromSmarts("[n+]1ccccc1")
        for h in mol.GetSubstructMatches(patt):
            if h[0] in fmp:
                core.update(h)
                n_atom = mol.GetAtomWithIdx(h[0])
                for nb in n_atom.GetNeighbors():
                    if nb.GetSymbol() == "C" and not nb.GetIsAromatic():
                        core.add(nb.GetIdx())
        return core

    def _classify_fragment_mz(self, mz, mol, fmp, nph):
        """按真实质量把碎片 m/z 分类：返回 (atoms, method, note) 或 None。
        优先级：标签特征质量（SMARTS 确定性）→ 其余一律质量驱动母体归属。"""
        if mz is None:
            return None
        mz = float(mz)
        from rdkit.Chem import Descriptors
        parent_mass = Descriptors.ExactMolWt(mol)
        tol = 0.02  # Da，低分辨标称值容差
        # 1) FMP 完整标签阳离子 268.1121
        if fmp and abs(mz - self.FMP_CATION_MZ) <= tol:
            return (set(fmp), "rdkit_smarts",
                    "RDKit 确定性命中：FMP-10 完整标签阳离子 C20H14N+ (m/z 268.11)")
        # 2) FMP 标签脱甲基碎片 252.0813 → 吡啶鎓环+N-甲基
        if fmp and abs(mz - self.FMP_FRAGMENT_MZ) <= tol:
            core = self._fmp_core_atoms(mol, fmp)
            if core:
                return (core, "rdkit_smarts",
                        "RDKit 确定性命中：FMP 标签脱甲基碎片 (m/z 252.08)，吡啶鎓环部分")
        # 3) 3-NPH 报告离子
        if nph and (abs(mz - 138.0304) <= tol or abs(mz - 152.0436) <= tol):
            return (set(nph), "rdkit_smarts",
                    "RDKit 确定性命中：3-NPH 报告离子来源子结构")
        # 4) 其余一律走质量驱动归属（含小 Δ）。
        #    ★ 不再对"近母离子 Δ<20"特判成全分子高亮：那会把 Δ12（丢一个碳）
        #      画成整个分子保留，既无区分度也不诚实。小丢失同样能按质量归属。
        if mz < parent_mass:
            return self._highlight_parent_fragment(mol, parent_mass - mz, fmp, nph)
        return None

    # 精确原子质量（单同位素），用于按质量反推丢失基团
    _ATOM_MASS = {"C": 12.0, "H": 1.0078250319, "N": 14.0030740052,
                  "O": 15.9949146221, "S": 31.97207069, "P": 30.97376151,
                  "F": 18.9984032, "Cl": 34.96885271, "Br": 78.9183376}
    _H_MASS = 1.0078250319

    def _parent_connected_subsets(self, mol, pa):
        """枚举母体内部所有连通原子子集，返回 [(atoms, heavy_mass, n_H)]。
        母体原子数通常 ≤16，超过阈值则只枚举 ≤6 元子集以控算力。"""
        pa = sorted(pa)
        adj = {i: set() for i in pa}
        for b in mol.GetBonds():
            a, z = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
            if a in adj and z in adj:
                adj[a].add(z); adj[z].add(a)

        def connected(sub):
            sub = set(sub)
            start = next(iter(sub)); seen = {start}; st = [start]
            while st:
                x = st.pop()
                for y in adj[x] & sub:
                    if y not in seen:
                        seen.add(y); st.append(y)
            return len(seen) == len(sub)

        import itertools
        max_k = len(pa) if len(pa) <= 16 else 6
        out = []
        for k in range(1, max_k + 1):
            for comb in itertools.combinations(pa, k):
                if not connected(comb):
                    continue
                hm = sum(self._ATOM_MASS.get(mol.GetAtomWithIdx(i).GetSymbol(), 0.0)
                         for i in comb)
                hn = sum(mol.GetAtomWithIdx(i).GetTotalNumHs() for i in comb)
                out.append((comb, hm, hn))
        return out

    def _describe_atoms(self, mol, atoms, with_h=False, dh=0):
        """把原子集合描述成可读化学式片段（如 C2N）；with_h 时含氢总数（如 C3N2H7），
        dh 为氢重排修正。不写氢会让读者按重原子骨架算质量、与 m/z 对不上。"""
        from collections import Counter
        c = Counter(mol.GetAtomWithIdx(i).GetSymbol() for i in atoms)
        if with_h:
            nh = sum(mol.GetAtomWithIdx(i).GetTotalNumHs() for i in atoms) + dh
            if nh > 0:
                c["H"] = nh
        order = ["C", "H", "N", "O", "S", "P", "F", "Cl", "Br"]
        parts = []
        for s in order:
            if c.get(s):
                parts.append(s + (str(c[s]) if c[s] > 1 else ""))
        for s in sorted(c):
            if s not in order:
                parts.append(s + (str(c[s]) if c[s] > 1 else ""))
        return "".join(parts)

    def _highlight_parent_fragment(self, mol, loss, fmp, nph):
        """★ 通用质量驱动归属：枚举母体连通子集，按精确质量（允许 ±2H 重排）
        匹配丢失质量 loss，命中者=丢失端，母体扣除后=保留端。

        不再硬编码任何特定化合物的 Δ 值或"芳香/甲氧基"假设——
        对非芳香母体（如环己二烯）同样成立。
        返回 (keep_atoms, method, note)；无法归属时 keep=母体且标注未匹配。"""
        pa = self._parent_atoms(mol, fmp, nph)
        if not pa:
            return None
        subs = self._parent_connected_subsets(mol, pa)
        # ★ 拓扑护栏（用户质问 Spermine 342 后加）：单键断裂丢的应是端基碎片
        #   （丢失端含母体端点原子）；内部片段丢失只允许支链情形（保留端仍连通）。
        #   否则会出现"丢中间、两端蓝"的图，被读成两端重新成键，化学上不成立。
        deg = {i: sum(1 for nb in mol.GetAtomWithIdx(i).GetNeighbors()
                      if nb.GetIdx() in pa) for i in pa}
        tag_all = set(fmp) | set(nph)

        def conn(sub):
            sub = set(sub)
            if not sub:
                return True
            adj = {i: set() for i in sub}
            for b in mol.GetBonds():
                a, z = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
                if a in adj and z in adj:
                    adj[a].add(z); adj[z].add(a)
            start = next(iter(sub)); seen = {start}; st = [start]
            while st:
                x = st.pop()
                for y in adj[x] & sub:
                    if y not in seen:
                        seen.add(y); st.append(y)
            return len(seen) == len(sub)

        best = None
        for comb, hm, hn in subs:
            keep0 = pa - set(comb)
            lost_has_leaf = any(deg[i] <= 1 for i in comb)
            if not lost_has_leaf and keep0 and not conn(keep0 | tag_all):
                continue
            # 断裂常伴氢重排，允许 ±2 个 H；重排越少越可信
            for dh in (0, -1, 1, -2, 2):
                nh = hn + dh
                if nh < 0:
                    continue
                m = hm + nh * self._H_MASS
                err = abs(m - loss)
                if err > 0.015:
                    continue
                # 打分：质量误差为主，氢重排与子集大小为辅（越小越具体的丢失优先）
                score = err + abs(dh) * 0.004 + len(comb) * 0.0002
                if best is None or score < best[0]:
                    best = (score, err, dh, comb, m)
        if best is None:
            return (set(pa), "interpretive",
                    f"解释性标注：Δ{loss:.4f} Da 未能按精确质量归属到母体连通片段，"
                    f"显示母体整体（非断言断裂位点）")
        _, err, dh, comb, m = best
        lost = set(comb)
        keep = pa - lost
        hn = sum(mol.GetAtomWithIdx(i).GetTotalNumHs() for i in comb)
        if keep:
            # 断裂面 H 归丢失端（中性丢失惯例）：丢失端 H = 结构 H + 1 + 重排
            formula = self._describe_atoms(mol, lost, with_h=True, dh=dh + 1)
            htxt = "" if dh == 0 else f"（含 {dh:+d}H 重排）"
            keep_desc = self._describe_atoms(mol, keep, with_h=True)
            desc = (f"丢失 {formula}{htxt}，保留母体其余部分（{keep_desc}，"
                    f"断裂面 H 归丢失端）")
        else:
            formula = self._describe_atoms(mol, lost, with_h=True, dh=dh)
            htxt = "" if dh == 0 else f"（含 {dh:+d}H 重排）"
            desc = f"母体整体丢失（{formula}{htxt}），仅保留衍生化标签"
        note = (f"解释性标注：Δ{loss:.4f} Da ≈ {m:.4f}（质量偏差 {err*1000:.1f} mDa），"
                f"{desc}（非断言断裂位点）")
        # ★ 拓扑说明：端基断裂 vs 支链丢失，避免"丢中间、两端 reconnect"误读
        if keep and any(deg[i] <= 1 for i in lost):
            note += "；丢失端为链端/端基，单键断裂即脱离，保留端无需重新成键"
        elif keep:
            note += "；丢失端为支链，母体主链保留且连通"
        return (keep, "interpretive", note)

    def _highlight_delta(self, mol, delta, fmp, nph):
        """Δmass 行：统一走质量驱动的母体连通子集归属。

        ★ 已移除原先的"常见中性丢失关键词/SMARTS 组合"兜底路径：
          那条路径按 label 关键词猜官能团，会与质量归属结果矛盾
          （例如把非芳香母体说成"保留芳香骨架"），且不同 Δ 落到同一组
          官能团导致高亮雷同。现在唯一权威是精确质量匹配。"""
        r = self._highlight_parent_fragment(mol, delta, fmp, nph)
        if r:
            return r
        pa = self._parent_atoms(mol, fmp, nph)
        return (pa, "interpretive",
                f"解释性标注：Δ{delta:.4f} Da 无母体可归属，显示母体整体（非断言断裂位点）")

    def get_fragment_highlight_svg(self, product_smi, kind, label=None, mz=None, size=(560, 320)):
        """按碎片类型在衍生化结构上高亮对应子结构，返回 {svg, atoms, method, note}。
        kind: 'tag' | 'loss' | 'semantic' | 'delta'
        label: 碎片注释（FMP-10 Cation / -H2O / CH3, H2O 等）
        mz: 碎片实测 m/z（tag/fragment 行）或 Δmass（delta 行）
        中性丢失/语义高亮为解释性标注（多位点全高亮），非断言断裂位点。"""
        mol = Chem.MolFromSmiles(product_smi)
        if mol is None:
            return None
        lbl = (label or "").lower()
        atoms = set()
        method = "none"
        note = ""

        fmp = self._fmp_tag_atoms(mol)
        nph = self._nph_tag_atoms(mol)

        # ★ delta 行：按 Δmass 数值分解中性丢失组合，逐行区分
        if kind == "delta" and mz is not None:
            delta = float(mz)
            atoms, method, note = self._highlight_delta(mol, delta, fmp, nph)
        elif kind == "tag" or "fmp" in lbl or "3-nph" in lbl or "reporter" in lbl or "cation" in lbl or kind == "fragment":
            # ★ 优先按真实 m/z 分类（268 全标签 / 252 吡啶鎓 / 390·391·269 母体骨架）
            classified = self._classify_fragment_mz(mz, mol, fmp, nph)
            if classified:
                atoms, method, note = classified
            elif "3-nph" in lbl and nph:
                atoms, method = nph, "rdkit_smarts"
                note = "RDKit 确定性命中：3-NPH 标签子结构"
            elif fmp:
                atoms, method = fmp, "rdkit_smarts"
                note = "RDKit 确定性命中：FMP-10 标签子结构"
            elif nph:
                atoms, method = nph, "rdkit_smarts"
                note = "RDKit 确定性命中：3-NPH 标签子结构"
            else:
                for smarts in self.reagent_patterns.values():
                    ms = mol.GetSubstructMatches(Chem.MolFromSmarts(smarts))
                    if ms:
                        atoms = set(ms[0]); method = "rdkit_smarts"; break
                note = "RDKit 确定性命中：报告离子来源子结构"
        else:
            # 2/3) 中性丢失行 / 语义行
            # ★ 已弃用"按 label 关键词映射官能团 SMARTS"的做法：
            #   关键词相同（如都含 CH3/H2O）会让不同 Δ 落到同一组官能团 → 高亮雷同；
            #   且"芳香骨架"假设对非芳香母体（环己二烯等）直接失效。
            #   凡带 m/z/Δ 数值的，一律走质量驱动归属。
            if mz is not None:
                from rdkit.Chem import Descriptors as _D
                pm = _D.ExactMolWt(mol)
                delta = float(mz) if kind == "loss" and float(mz) < pm * 0.5 else pm - float(mz)
                r = self._highlight_parent_fragment(mol, delta, fmp, nph)
                if r:
                    atoms, method, note = r
            if not atoms:
                # 无数值可依（如纯 scaffold 语义）：高亮母体全部重原子，
                # 不假设芳香性，避免非芳香母体高亮为空。
                atoms = self._parent_atoms(mol, fmp, nph)
                method = "interpretive"
                note = "解释性标注：母体骨架整体（无质量差可依，非断言断裂位点）"

        keep = set(atoms)
        tag_all = set(fmp) | set(nph)
        parent = self._parent_atoms(mol, fmp, nph)

        # ── 双色判定 ────────────────────────────────────────────
        # ★ 护栏：只有"母体侧丢失"语义才配丢失端（橙）。
        #   1) rdkit_smarts 确定性命中（268/252/138/152 标签离子）**不存在丢失端**，
        #      语义是"该离子来自这块结构"，硬加橙会把确定结论污染成推断。
        #   2) 保留端必须落在母体内，否则（如近母离子=全分子）无从谈丢失。
        #   3) 丢失端 = 母体 − 保留，为空则不画橙（宁缺毋滥）。
        lost = set()
        dual = False
        if method == "interpretive" and keep <= parent:
            cand_lost = parent - keep
            # 保留端若已覆盖整个母体，说明未定位到具体丢失，不画橙。
            # ★ keep 为空是合法情形：母体整体丢失、只剩标签 → 母体全橙。
            if cand_lost and len(keep) < len(parent):
                lost = cand_lost
                dual = True

        # ★ 语义 v3（用户定稿 2026-11-27）：蓝=进入碎片的全部（含标签），橙=丢失。
        #   标签是带电荷的载体，解释性档的碎片都带着它 → 解释性档一律把标签并入蓝，
        #   保证「蓝底质量 ≈ 该行 m/z」读得通（旧灰底"不参与"被读成"不在碎片里"，
        #   导致 391 行蓝底质量对不上 m/z，用户实拍指出）。
        #   SMARTS 确定性档（268/252/138/152）画的是离子精确来源子结构，不并标签。
        #   未能归属档无分解方案，不画双色、不并标签。
        assignable = dual or (method == "interpretive" and keep < parent)
        tag_blue = bool(tag_all) and method == "interpretive" and assignable
        if tag_blue:
            keep = keep | tag_all
        tag_as_keep = tag_blue and not (keep - tag_all)

        keep_l = sorted(keep)
        lost_l = sorted(lost)
        grey_l = []  # v3 取消惰性灰：标签要么蓝（在碎片里）要么不画底纹

        hl_atoms = keep_l + lost_l + grey_l
        colors = {}
        for i in keep_l:
            colors[i] = (0.62, 0.76, 1.0)      # #9EC2FF 保留端
        for i in lost_l:
            colors[i] = (1.0, 0.76, 0.60)      # #FFC299 丢失端（暖橙，避开红=错误语义）
        radii = {i: 0.42 for i in keep_l + lost_l}

        bonds, bond_colors = [], {}
        hl_set = set(hl_atoms)
        for b in mol.GetBonds():
            a, z = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
            if a not in hl_set or z not in hl_set:
                continue
            if a in keep and z in keep:
                bonds.append(b.GetIdx()); bond_colors[b.GetIdx()] = (0.18, 0.44, 0.93)
            elif a in lost and z in lost:
                bonds.append(b.GetIdx()); bond_colors[b.GetIdx()] = (0.88, 0.45, 0.12)
            # 跨端键与标签内部键保持默认黑，不误导为"同一碎片"

        d = rdMolDraw2D.MolDraw2DSVG(size[0], size[1])
        opts = d.drawOptions()
        opts.continuousHighlight = True
        opts.legendFontSize = 15
        rdMolDraw2D.PrepareAndDrawMolecule(
            d, mol, legend=label or "",
            highlightAtoms=hl_atoms, highlightBonds=bonds,
            highlightAtomColors=colors, highlightAtomRadii=radii,
            highlightBondColors=bond_colors)
        d.FinishDrawing()
        svg = d.GetDrawingText()
        import re
        svg = re.sub(r'width="\d+(\.\d+)?px"', 'width="100%"', svg)
        svg = re.sub(r'height="\d+(\.\d+)?px"', 'height="auto"', svg)

        if dual:
            note = (note.rstrip("）)") +
                    "；丢失端为保留端之补集，随分解方案而变）")
        if tag_blue:
            note += "；蓝=碎片（母体保留+衍生化标签），橙=丢失"
        if tag_as_keep:
            note += "；此档碎片=标签阳离子+H（≈269.12），母体守恒按 0/" \
                    f"{len(parent)} 读"
        from rdkit.Chem import Descriptors as _Desc
        # 碎片组成账本：标签质量 + 母体保留质量（含氢），供前端核对 蓝底≈m/z
        keep_pk = len(keep_l) - (len(tag_all) if tag_blue else 0)
        tag_mass = parent_keep_mass = None
        if tag_blue and keep_pk > 0:
            pk_set = set(keep_l) - tag_all
            # 保留端 H 按产物结构计（断裂面 H 归丢失端，中性丢失惯例）
            parent_keep_mass = round(sum(
                self._ATOM_MASS.get(mol.GetAtomWithIdx(i).GetSymbol(), 0.0)
                + mol.GetAtomWithIdx(i).GetTotalNumHs() * self._H_MASS
                for i in pk_set), 4)
            # 标签作为阳离子载体：FMP 用 C20H14N+ 268.1121（中性片段减 H），
            # 使 标签+保留端(结构H) ≈ 碎片 m/z；3-NPH 按中性标签质量近似。
            tag_mass = round(self.FMP_CATION_MZ if fmp else
                             _Desc.ExactMolWt(mol)
                             - sum(self._ATOM_MASS.get(mol.GetAtomWithIdx(i).GetSymbol(), 0.0)
                                   + mol.GetAtomWithIdx(i).GetTotalNumHs() * self._H_MASS
                                   for i in parent), 4)
        return {"svg": svg, "n_atoms": len(keep_l), "method": method, "note": note,
                "dual": dual, "n_keep": len(keep_l), "n_lost": len(lost_l),
                "n_tag": len(tag_all) if tag_blue else 0, "n_parent": len(parent),
                "n_parent_keep": keep_pk,
                "tag_as_keep": tag_as_keep, "tag_blue": tag_blue,
                "tag_mass": tag_mass, "parent_keep_mass": parent_keep_mass,
                "precursor_mass": round(_Desc.ExactMolWt(mol), 4),
                "keep_atoms": keep_l, "lost_atoms": lost_l, "tag_atoms": grey_l}

    def save_comparison_png(self, parent_smi, product_smi, path, size=(800, 400)):
        """Saves comparison image as a high-resolution PNG file"""
        parent = Chem.MolFromSmiles(parent_smi)
        product = Chem.MolFromSmiles(product_smi)
        
        res = rdFMCS.FindMCS([parent, product])
        mcs_mol = Chem.MolFromSmarts(res.smartsString)
        match = product.GetSubstructMatch(mcs_mol)
        mcs_atoms = set(match)
        highlight_atoms = [a.GetIdx() for a in product.GetAtoms() if a.GetIdx() not in mcs_atoms]
        
        img = Draw.MolsToGridImage(
            [parent, product], 
            molsPerRow=2, 
            subImgSize=(400, 400),
            highlightAtomLists=[[], highlight_atoms]
        )
        img.save(path)

if __name__ == "__main__":
    # Test visualization logic
    viz = DerivVisualizer()
    parent = "NCCc1ccc(O)c(O)c1" # Dopamine
    product = "NCCc1ccc(OC(=O)C)c(OC(=O)C)c1" # Di-acetylated product example
    
    svg_data = viz.get_comparison_svg(parent, product)
    output_dir = "/mnt/d/work/huada/ai/metid/derivgen_tools/outputs/"
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
        
    with open(os.path.join(output_dir, "test_comparison.svg"), "w") as f:
        f.write(svg_data)
    print(f"Test SVG generated in: {output_dir}test_comparison.svg")

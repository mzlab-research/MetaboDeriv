from collections import defaultdict
from functools import lru_cache
from itertools import combinations
import re

from rdkit import Chem


C13_SHIFT = 1.00335483507
ELECTRON_MASS = 0.000548579909
PROTON_MASS = 1.007276466621
ATOM_MASSES = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "S": 31.9720711744,
    "P": 30.97376199842,
    "F": 18.99840316273,
    "Cl": 34.968852682,
    "Br": 78.9183376,
}
FORMULA_ORDER = ("C", "H", "N", "O", "S", "P", "F", "Cl", "Br")

FMP_BACKGROUND_IONS = (
    {
        "formula": "C19H12NO+",
        "atoms": {"C": 19, "H": 12, "N": 1, "O": 1},
        "description": "FMP-10 去甲基水解/吡啶酮背景离子（非目标物直接断键）",
    },
    {
        "formula": "C20H16NO+",
        "atoms": {"C": 20, "H": 16, "N": 1, "O": 1},
        "description": "FMP-10 水解/吡啶酮背景离子 [FMP-OH+H]+（MALDI 基质背景，非目标物直接断键）",
    },
    {
        "formula": "C19H13+",
        "atoms": {"C": 19, "H": 13},
        "description": "FMP-10 标签阳离子 C20H14N+ 吡啶环开环失 HCN 重排产物",
    },
)


def formula_text(atoms, charge=0):
    parts = []
    for element in FORMULA_ORDER:
        count = int(atoms.get(element, 0))
        if count:
            parts.append(element + (str(count) if count > 1 else ""))
    suffix = ""
    if charge:
        suffix = "+" if charge == 1 else "-" if charge == -1 else f"{charge:+d}"
    return "".join(parts) + suffix


def neutral_mass(atoms):
    return sum(ATOM_MASSES[element] * count for element, count in atoms.items())


def ion_mass(atoms, charge=1):
    return neutral_mass(atoms) - charge * ELECTRON_MASS


def mass_tolerance_da(mz, ppm=20.0, absolute_da=0.005):
    return min(float(mz) * ppm * 1e-6, absolute_da)


def match_ion_formula(mz, atoms, charge=1, ppm=20.0, absolute_da=0.005):
    theoretical = ion_mass(atoms, charge)
    error_da = float(mz) - theoretical
    if abs(error_da) > mass_tolerance_da(mz, ppm, absolute_da):
        return None
    return {
        "formula": formula_text(atoms, charge),
        "atoms": dict(atoms),
        "charge": charge,
        "theoretical_mz": theoretical,
        "error_da": error_da,
        "error_ppm": error_da / theoretical * 1e6,
    }


def assign_neutral_loss_formulas(precursor_mz, fragment_mz, precursor_atoms,
                                 ppm=20.0, absolute_da=0.005):
    precursor_mz = float(precursor_mz)
    fragment_mz = float(fragment_mz)
    tolerance = mass_tolerance_da(fragment_mz, ppm, absolute_da)
    elements = [element for element in FORMULA_ORDER if precursor_atoms.get(element, 0)]
    assignments = []

    def visit(position, atoms):
        if position == len(elements):
            if not atoms:
                return
            loss_mass = neutral_mass(atoms)
            expected = precursor_mz - loss_mass
            error_da = fragment_mz - expected
            if abs(error_da) > tolerance:
                return
            hydrogen = atoms.get("H", 0)
            carbon = atoms.get("C", 0)
            nitrogen = atoms.get("N", 0)
            dbe = carbon - hydrogen / 2 + nitrogen / 2 + 1
            if dbe < -0.5:
                return
            assignments.append({
                "formula": formula_text(atoms),
                "atoms": dict(atoms),
                "mass": loss_mass,
                "theoretical_mz": expected,
                "error_da": error_da,
                "error_ppm": error_da / expected * 1e6 if expected else 0.0,
            })
            return
        element = elements[position]
        for count in range(int(precursor_atoms.get(element, 0)) + 1):
            if count:
                atoms[element] = count
            else:
                atoms.pop(element, None)
            visit(position + 1, atoms)
        atoms.pop(element, None)

    visit(0, {})
    assignments.sort(key=lambda item: (abs(item["error_ppm"]), len(item["atoms"]), item["formula"]))
    return assignments


def _fmp_tag_atoms(mol):
    pattern = Chem.MolFromSmarts("[n+]1ccccc1")
    tag = set()
    for hit in mol.GetSubstructMatches(pattern):
        nitrogen = mol.GetAtomWithIdx(hit[0])
        if not any(neighbor.GetSymbol() == "C" and not neighbor.GetIsAromatic()
                   for neighbor in nitrogen.GetNeighbors()):
            continue
        if not any(neighbor.GetIdx() not in hit and neighbor.GetIsAromatic()
                   and neighbor.GetSymbol() == "C"
                   for index in hit[1:]
                   for neighbor in mol.GetAtomWithIdx(index).GetNeighbors()):
            continue
        tag.update(hit)
        for neighbor in nitrogen.GetNeighbors():
            if neighbor.GetSymbol() == "C" and not neighbor.GetIsAromatic():
                tag.add(neighbor.GetIdx())
        frontier = list(hit[1:])
        while frontier:
            index = frontier.pop()
            for neighbor in mol.GetAtomWithIdx(index).GetNeighbors():
                if neighbor.GetIsAromatic() and neighbor.GetSymbol() == "C" and neighbor.GetIdx() not in tag:
                    tag.add(neighbor.GetIdx())
                    frontier.append(neighbor.GetIdx())
    return frozenset(tag)


def _fmp_tag_core_atoms(mol, tag):
    """FMP-10 tag atoms excluding any exocyclic N-methyl carbon on quaternary [n+]."""
    if not tag:
        return frozenset()
    n_methyl = set()
    for idx in tag:
        atom = mol.GetAtomWithIdx(idx)
        if atom.GetAtomicNum() == 7 and atom.GetFormalCharge() == 1:
            for neighbor in atom.GetNeighbors():
                if (
                    neighbor.GetIdx() in tag
                    and neighbor.GetAtomicNum() == 6
                    and not neighbor.GetIsAromatic()
                ):
                    n_methyl.add(neighbor.GetIdx())
    return frozenset(set(tag) - n_methyl)


def _atom_counts(mol, indices):
    counts = {}
    hydrogen = 0
    for index in indices:
        atom = mol.GetAtomWithIdx(index)
        symbol = atom.GetSymbol()
        counts[symbol] = counts.get(symbol, 0) + 1
        hydrogen += atom.GetTotalNumHs()
    if hydrogen:
        counts["H"] = counts.get("H", 0) + hydrogen
    return counts


@lru_cache(maxsize=128)
def _structure_data(smiles):
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    tag = _fmp_tag_atoms(mol)
    tag_core = _fmp_tag_core_atoms(mol, tag)
    parent = frozenset(atom.GetIdx() for atom in mol.GetAtoms()) - tag
    precursor_atoms = _atom_counts(mol, range(mol.GetNumAtoms()))
    charge = sum(atom.GetFormalCharge() for atom in mol.GetAtoms())
    return mol, tag, tag_core, parent, precursor_atoms, charge


def bond_cleavage_penalty(bond):
    """Chemical plausibility penalty for breaking a bond (lower = more plausible, None = forbidden)."""
    if bond.GetIsAromatic() or bond.IsInRing():
        return None
    btype = bond.GetBondType()
    a1, a2 = bond.GetBeginAtom(), bond.GetEndAtom()
    z1, z2 = a1.GetAtomicNum(), a2.GetAtomicNum()
    if btype == Chem.BondType.SINGLE:
        if (z1 == 7 and a1.GetFormalCharge() == 1) or (z2 == 7 and a2.GetFormalCharge() == 1):
            return 1.0
        if a1.GetIsAromatic() and a2.GetIsAromatic() and z1 == 6 and z2 == 6:
            return 3.2
        if z1 in (7, 8, 15, 16) or z2 in (7, 8, 15, 16):
            return 1.2
        return 1.5
    if btype == Chem.BondType.DOUBLE:
        return 5.0
    return 4.5


@lru_cache(maxsize=256)
def _enumerate_cleavage_subgraphs(smiles, max_bonds=2):
    """Enumerate connected subgraphs generated by breaking 1..max_bonds acyclic bonds."""
    data = _structure_data(smiles)
    if data is None:
        return ()
    mol = data[0]

    breakable = []
    penalty_map = {}
    for bond in mol.GetBonds():
        pen = bond_cleavage_penalty(bond)
        if pen is not None:
            b_idx = bond.GetIdx()
            breakable.append((b_idx, pen))
            penalty_map[b_idx] = pen

    adj = defaultdict(list)
    bond_endpoints = {}
    for bond in mol.GetBonds():
        b_idx = bond.GetIdx()
        u, v = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        adj[u].append((v, b_idx))
        adj[v].append((u, b_idx))
        bond_endpoints[b_idx] = (u, v)

    num_atoms = mol.GetNumAtoms()
    seen = {}
    for k in range(1, max_bonds + 1):
        for comb in combinations(breakable, k):
            cut_set = {item[0] for item in comb}
            visited = set()
            for start in range(num_atoms):
                if start in visited:
                    continue
                comp = set()
                stack = [start]
                visited.add(start)
                while stack:
                    cur = stack.pop()
                    comp.add(cur)
                    for nxt, b_idx in adj[cur]:
                        if b_idx not in cut_set and nxt not in visited:
                            visited.add(nxt)
                            stack.append(nxt)
                if len(comp) < 3:
                    continue
                touching = tuple(
                    sorted(
                        b_idx for b_idx in cut_set
                        if (bond_endpoints[b_idx][0] in comp) != (bond_endpoints[b_idx][1] in comp)
                    )
                )
                if not touching:
                    continue
                cleavage_pen = sum(penalty_map[b_idx] for b_idx in touching)
                comp_key = frozenset(comp)
                prev = seen.get(comp_key)
                if prev is None or (len(touching), cleavage_pen) < (len(prev[0]), prev[1]):
                    seen[comp_key] = (touching, cleavage_pen)

    out = []
    for comp_key, (touching, cleavage_pen) in seen.items():
        keep_tuple = tuple(sorted(comp_key))
        counts = _atom_counts(mol, keep_tuple)
        out.append((keep_tuple, touching, round(cleavage_pen, 4), counts))
    return tuple(out)


def _solution(smiles, mz, precursor_mz, mode, tag_status, keep, lost, broken_bond_idxs,
              cleavage_penalty, score, atoms, charge, theoretical_mz, hydrogen_shift,
              neutral_loss_atoms=None):
    error_da = float(mz) - theoretical_mz
    contains_tag = tag_status != "no_tag"
    return {
        "mode": mode,
        "tag_status": tag_status,
        "contains_tag": contains_tag,
        "fragment_formula": formula_text(atoms, charge),
        "fragment_atoms": atoms,
        "neutral_loss_formula": formula_text(neutral_loss_atoms) if neutral_loss_atoms else None,
        "neutral_loss_observed": float(precursor_mz) - float(mz),
        "theoretical_mz": theoretical_mz,
        "error_da": error_da,
        "error_ppm": error_da / theoretical_mz * 1e6,
        "broken_bonds": len(broken_bond_idxs),
        "broken_bond_idxs": tuple(broken_bond_idxs),
        "cleavage_penalty": round(cleavage_penalty, 2),
        "score": round(score, 4),
        "hydrogen_shift": hydrogen_shift,
        "keep_atoms": tuple(sorted(keep)),
        "lost_atoms": tuple(sorted(lost)),
        "smiles": smiles,
    }


def enumerate_fragment_hypotheses(smiles, mz, precursor_mz, max_solutions=3,
                                  ppm=20.0, absolute_da=0.005,
                                  max_bonds=2, delta_h_range=(-4, 2)):
    data = _structure_data(smiles)
    if data is None:
        return []
    mol, tag, tag_core, _parent, precursor_atoms, precursor_charge = data
    all_atoms = frozenset(range(mol.GetNumAtoms()))
    tolerance = mass_tolerance_da(mz, ppm, absolute_da)
    subgraphs = _enumerate_cleavage_subgraphs(smiles, max_bonds=max_bonds)
    solutions = []

    for keep_tuple, broken_bond_idxs, cleavage_penalty, base_counts in subgraphs:
        keep = frozenset(keep_tuple)
        lost = all_atoms - keep

        if tag and tag <= keep:
            tag_status = "intact_tag"
            mode = "tag_retained"
        elif tag_core and tag_core <= keep:
            tag_status = "modified_tag"
            mode = "tag_demethylated"
        elif tag_core and (keep & tag_core):
            tag_status = "partial_tag"
            mode = "tag_partial"
        else:
            tag_status = "no_tag"
            mode = "parent_cation"

        contains_tag = tag_status != "no_tag"
        charge = precursor_charge if (contains_tag and precursor_charge >= 1) else 1
        base_h = base_counts.get("H", 0)

        for delta_h in range(delta_h_range[0], delta_h_range[1] + 1):
            frag_h = base_h + delta_h
            if frag_h < 0:
                continue
            frag_atoms = dict(base_counts)
            if frag_h:
                frag_atoms["H"] = frag_h
            else:
                frag_atoms.pop("H", None)

            dbe = frag_atoms.get("C", 0) - frag_h / 2 + frag_atoms.get("N", 0) / 2 + 1
            if dbe < -0.5:
                continue

            neutral_loss_atoms = None
            if contains_tag:
                neutral_loss_atoms = {}
                impossible = False
                for element in set(precursor_atoms) | set(frag_atoms):
                    diff = precursor_atoms.get(element, 0) - frag_atoms.get(element, 0)
                    if diff < 0:
                        impossible = True
                        break
                    if diff > 0:
                        neutral_loss_atoms[element] = diff
                if impossible or not neutral_loss_atoms:
                    continue

            theoretical = ion_mass(frag_atoms, charge)
            if abs(float(mz) - theoretical) > tolerance:
                continue

            error_ppm = (float(mz) - theoretical) / theoretical * 1e6
            if tag_status == "partial_tag" and abs(error_ppm) > 8.0:
                continue

            score = cleavage_penalty + 0.35 * abs(delta_h) + 0.08 * abs(error_ppm)
            solutions.append(_solution(
                smiles, mz, precursor_mz, mode, tag_status, keep, lost,
                broken_bond_idxs, cleavage_penalty, score, frag_atoms, charge,
                theoretical, delta_h, neutral_loss_atoms,
            ))

    unique = {}
    for solution in solutions:
        key = (solution["mode"], solution["keep_atoms"], solution["fragment_formula"])
        current = unique.get(key)
        if current is None or (solution["score"], abs(solution["error_da"])) < (
            current["score"], abs(current["error_da"])
        ):
            unique[key] = solution

    ordered = sorted(unique.values(), key=lambda item: (
        item["score"], abs(item["error_ppm"]), item["broken_bonds"],
        abs(item["hydrogen_shift"]), len(item["keep_atoms"]), item["fragment_formula"],
    ))
    if not ordered:
        return []

    if ordered[0]["cleavage_penalty"] < 3.0:
        ordered = [item for item in ordered if item["cleavage_penalty"] < 5.0]

    best_by_formula = {}
    for item in ordered:
        best_by_formula.setdefault(item["fragment_formula"], item)

    pruned = []
    for item in ordered:
        best = best_by_formula[item["fragment_formula"]]
        if item["broken_bonds"] > best["broken_bonds"] and (
            best["cleavage_penalty"] < 3.0 or item["score"] >= best["score"] + 0.8
        ):
            continue
        pruned.append(item)

    return pruned[:max_solutions]


def match_reagent_background_ion(mz, smiles=None, ppm=15.0, absolute_da=0.003):
    """Match known FMP-10 reagent/hydrolysis/rearrangement background ions."""
    if smiles:
        data = _structure_data(smiles)
        if data is None or not data[1]:
            return None
    matches = []
    for entry in FMP_BACKGROUND_IONS:
        matched = match_ion_formula(mz, entry["atoms"], charge=1, ppm=ppm, absolute_da=absolute_da)
        if matched:
            matches.append({
                "formula": matched["formula"],
                "theoretical_mz": matched["theoretical_mz"],
                "error_da": matched["error_da"],
                "error_ppm": matched["error_ppm"],
                "description": entry["description"],
                "kind": "reagent_background",
            })
    if not matches:
        return None
    matches.sort(key=lambda item: abs(item["error_ppm"]))
    return matches[0]


def select_diagnostic_peaks(processed_peaks, precursor_mz, top_n=8, high_mass_n=3):
    eligible = [
        peak for peak in processed_peaks
        if peak["status"] == "fragment" and peak["mz"] < float(precursor_mz) - 0.5
    ]
    strongest = sorted(eligible, key=lambda peak: peak["intensity"], reverse=True)[:top_n]
    high_mass = sorted(eligible, key=lambda peak: peak["mz"], reverse=True)[:high_mass_n]
    selected = {peak["peak_id"]: peak for peak in strongest + high_mass}
    return sorted(selected.values(), key=lambda peak: peak["mz"])


def fragment_hypothesis_svg(solution, size=(640, 360)):
    from rdkit.Chem.Draw import rdMolDraw2D
    import re

    mol = Chem.MolFromSmiles(solution["smiles"])
    if mol is None:
        return ""
    keep = set(solution["keep_atoms"])
    lost = set(solution["lost_atoms"]) if solution.get("contains_tag") else set()
    broken_bonds = set(solution.get("broken_bond_idxs") or ())
    atoms = sorted(keep | lost)
    colors = {index: (0.62, 0.76, 1.0) for index in keep}
    colors.update({index: (1.0, 0.76, 0.60) for index in lost})
    bonds = []
    bond_colors = {}
    for bond in mol.GetBonds():
        b_idx = bond.GetIdx()
        first, second = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if b_idx in broken_bonds:
            bonds.append(b_idx)
            bond_colors[b_idx] = (0.90, 0.20, 0.20)
        elif first in keep and second in keep:
            bonds.append(b_idx)
            bond_colors[b_idx] = (0.18, 0.44, 0.93)
        elif first in lost and second in lost:
            bonds.append(b_idx)
            bond_colors[b_idx] = (0.88, 0.45, 0.12)

    if solution.get("contains_tag") and solution.get("neutral_loss_formula"):
        legend = (
            f"{solution['fragment_formula']} | -{solution['neutral_loss_formula']} | "
            f"H: {solution['hydrogen_shift']:+d} | {solution['error_ppm']:+.1f} ppm | "
            f"{solution['broken_bonds']} bond(s)"
        )
    else:
        legend = (
            f"{solution['fragment_formula']} | parent cation | "
            f"H: {solution['hydrogen_shift']:+d} | {solution['error_ppm']:+.1f} ppm | "
            f"{solution['broken_bonds']} bond(s)"
        )
    drawer = rdMolDraw2D.MolDraw2DSVG(size[0], size[1])
    drawer.drawOptions().legendFontSize = 14
    drawer.drawOptions().continuousHighlight = True
    rdMolDraw2D.PrepareAndDrawMolecule(
        drawer, mol, legend=legend,
        highlightAtoms=atoms, highlightBonds=bonds,
        highlightAtomColors=colors,
        highlightAtomRadii={index: 0.42 for index in atoms},
        highlightBondColors=bond_colors,
    )
    drawer.FinishDrawing()
    svg = drawer.GetDrawingText()
    svg = re.sub(r'width="\d+(\.\d+)?px"', 'width="100%"', svg)
    svg = re.sub(r'height="\d+(\.\d+)?px"', 'height="auto"', svg)
    return svg


def infer_observed_precursor_mz(peaks, nominal_mz, tolerance_da=0.02):
    candidates = [
        (float(peak["mz"]), float(peak.get("intensity") or 0.0))
        for peak in peaks
        if abs(float(peak["mz"]) - float(nominal_mz)) <= tolerance_da
    ]
    if not candidates:
        return float(nominal_mz)
    return max(candidates, key=lambda item: item[1])[0]


def preprocess_spectrum(peaks, precursor_mz, merge_ppm=10.0, isotope_ppm=10.0):
    normalized = sorted(
        ({"mz": float(peak["mz"]), "intensity": float(peak.get("intensity") or 0.0)}
         for peak in peaks),
        key=lambda peak: (-peak["intensity"], peak["mz"]),
    )
    clusters = []
    for peak in normalized:
        match = None
        for cluster in clusters:
            tolerance = cluster["mz"] * merge_ppm * 1e-6
            if abs(peak["mz"] - cluster["mz"]) <= tolerance:
                match = cluster
                break
        if match is None:
            clusters.append({**peak, "source_mz": [peak["mz"]], "source_peak_count": 1})
        else:
            match["source_mz"].append(peak["mz"])
            match["source_peak_count"] += 1

    clusters.sort(key=lambda peak: peak["mz"])
    max_intensity = max((peak["intensity"] for peak in clusters), default=1.0) or 1.0
    for index, peak in enumerate(clusters, 1):
        peak["peak_id"] = f"P{index:03d}"
        peak["relative_intensity"] = peak["intensity"] / max_intensity
        peak["status"] = "precursor" if abs(peak["mz"] - precursor_mz) <= 0.01 else "fragment"
        peak["isotope_of"] = None
        peak["sidelobe_of"] = None
        peak["source_mz"].sort()

    # Fold Orbitrap / FT-MS sidelobes (1st/2nd-order ringing flanking intense peaks)
    # before isotope folding while preserving genuine isobaric doublets.
    for sidelobe in clusters:
        if sidelobe["status"] != "fragment":
            continue
        anchors = []
        for anchor in clusters:
            if anchor["peak_id"] == sidelobe["peak_id"]:
                continue
            if anchor["status"] not in ("fragment", "precursor"):
                continue
            if anchor["intensity"] <= sidelobe["intensity"]:
                continue
            dm = abs(sidelobe["mz"] - anchor["mz"])
            ppm_diff = dm / anchor["mz"] * 1e6 if anchor["mz"] else 1e9
            ratio = sidelobe["intensity"] / anchor["intensity"]
            if (dm <= 0.007 and ratio <= 0.12) or (dm <= 0.013 and ppm_diff <= 28.0 and ratio <= 0.02):
                anchors.append((-anchor["intensity"], dm, anchor))
        if anchors:
            anchor = min(anchors, key=lambda item: (item[0], item[1]))[2]
            sidelobe["status"] = "sidelobe"
            sidelobe["sidelobe_of"] = anchor["peak_id"]

    for isotope in clusters:
        if isotope["status"] in ("precursor", "sidelobe"):
            continue
        candidates = []
        for base in clusters:
            if base["mz"] >= isotope["mz"] or base["status"] not in ("fragment", "precursor"):
                continue
            error = abs(isotope["mz"] - base["mz"] - C13_SHIFT)
            tolerance = max(isotope["mz"] * isotope_ppm * 1e-6, 0.001)
            if error <= tolerance and isotope["intensity"] <= base["intensity"] * 1.5:
                candidates.append((error, -base["intensity"], base))
        if candidates:
            base = min(candidates, key=lambda item: (item[0], item[1]))[2]
            isotope["status"] = "isotope"
            isotope["isotope_of"] = base["peak_id"]
    return clusters


def _parse_formula_atoms(formula):
    return {
        element: int(count or 1)
        for element, count in re.findall(r"([A-Z][a-z]?)(\d*)", str(formula or ""))
        if element in ATOM_MASSES
    }


def audit_evidence_item(smiles, formula, precursor_mz, processed_peaks, item,
                        ppm=20.0, absolute_da=0.005):
    """Deterministically audit a single Layer 1 AI evidence_item against exact masses."""
    item = item if isinstance(item, dict) else {}
    claim = str(item.get("claim") or "")
    claim_lower = claim.lower()

    obs_mz = item.get("observed_mz")
    loss_da = item.get("neutral_loss_da")
    target_mz = None
    if obs_mz is not None:
        try:
            target_mz = float(obs_mz)
        except (TypeError, ValueError):
            target_mz = None
    elif loss_da is not None and precursor_mz is not None:
        try:
            target_mz = float(precursor_mz) - float(loss_da)
        except (TypeError, ValueError):
            target_mz = None

    if target_mz is None:
        return {
            "status": "unverified",
            "peak_id": None,
            "matched_mz": None,
            "relative_intensity": None,
            "message": "未引用具体 m/z，无法做峰级精确质量核查",
        }

    tol = mass_tolerance_da(target_mz, ppm, absolute_da)
    matches = [p for p in (processed_peaks or []) if abs(float(p["mz"]) - target_mz) <= tol]
    if not matches:
        return {
            "status": "missing",
            "peak_id": None,
            "matched_mz": None,
            "relative_intensity": None,
            "message": f"谱图中未检出 m/z {target_mz:.4f}（可能引用噪声或不存在的峰）",
        }

    matched_peak = max(matches, key=lambda p: p["intensity"])
    pmz = float(matched_peak["mz"])
    rel = float(matched_peak.get("relative_intensity") or 0.0) * 100.0
    pstatus = matched_peak.get("status")

    if pstatus == "isotope":
        iso_of = matched_peak.get("isotope_of")
        return {
            "status": "isotope",
            "peak_id": matched_peak["peak_id"],
            "matched_mz": pmz,
            "relative_intensity": matched_peak.get("relative_intensity"),
            "isotope_of": iso_of,
            "message": f"{matched_peak['peak_id']} (m/z {pmz:.4f}) 为 {iso_of} 的 M+1 同位素峰，非独立碎片/中性丢失",
        }

    if pstatus == "sidelobe":
        side_of = matched_peak.get("sidelobe_of")
        return {
            "status": "sidelobe",
            "peak_id": matched_peak["peak_id"],
            "matched_mz": pmz,
            "relative_intensity": matched_peak.get("relative_intensity"),
            "sidelobe_of": side_of,
            "message": f"{matched_peak['peak_id']} 为 {side_of} 的 FT-MS 旁瓣峰",
        }

    if pstatus == "precursor":
        return {
            "status": "consistent",
            "peak_id": matched_peak["peak_id"],
            "matched_mz": pmz,
            "relative_intensity": matched_peak.get("relative_intensity"),
            "message": f"母离子峰 {matched_peak['peak_id']} (m/z {pmz:.4f}) 确认存在",
        }

    precursor_atoms = _parse_formula_atoms(formula)
    losses = (
        assign_neutral_loss_formulas(precursor_mz, pmz, precursor_atoms, ppm=ppm, absolute_da=absolute_da)
        if precursor_atoms else []
    )
    loss_formulas = [a["formula"] for a in losses]
    sols = enumerate_fragment_hypotheses(
        smiles, pmz, precursor_mz, max_solutions=3, ppm=ppm, absolute_da=absolute_da
    ) if smiles else []
    bg = None if sols else match_reagent_background_ion(pmz, smiles)

    details = []
    if sols:
        details.append("子结构: " + "/".join(dict.fromkeys(s["fragment_formula"] for s in sols)))
    if loss_formulas:
        details.append("可能丢失: " + "/".join(loss_formulas[:3]))
    if bg:
        details.append(f"试剂参考: {bg['formula']}")
    detail_txt = "；".join(details) if details else "未找到直接断键或中性丢失分子式"

    expected_losses = []
    if any(k in claim_lower for k in ("co2", "脱羧", "carboxyl")) and "no_co2" not in claim_lower and "无" not in claim_lower:
        expected_losses.append("CO2")
    if any(k in claim_lower for k in ("h2o", "脱水", "water")):
        expected_losses.append("H2O")
    if any(k in claim_lower for k in ("c2h7n", "乙胺", "ethylamine")):
        expected_losses.append("C2H7N")
    if any(k in claim_lower for k in ("nh3", "脱氨", "ammonia")):
        expected_losses.append("NH3")

    if expected_losses:
        hit = [exp for exp in expected_losses if exp in loss_formulas]
        if hit:
            return {
                "status": "consistent",
                "peak_id": matched_peak["peak_id"],
                "matched_mz": pmz,
                "relative_intensity": matched_peak.get("relative_intensity"),
                "message": f"核查一致：{matched_peak['peak_id']} (m/z {pmz:.4f}, {rel:.1f}%) 支持丢失 {'/'.join(hit)}（{detail_txt}）",
            }
        return {
            "status": "conflict",
            "peak_id": matched_peak["peak_id"],
            "matched_mz": pmz,
            "relative_intensity": matched_peak.get("relative_intensity"),
            "message": f"核查冲突：{matched_peak['peak_id']} (m/z {pmz:.4f}, {rel:.1f}%) 模型声称 {'/'.join(expected_losses)}，但{detail_txt}",
        }

    if any(k in claim_lower for k in ("fmp", "268.11", "标签")):
        if match_ion_formula(pmz, {"C": 20, "H": 14, "N": 1}, ppm=ppm, absolute_da=absolute_da) or any(
            s["contains_tag"] for s in sols
        ):
            return {
                "status": "consistent",
                "peak_id": matched_peak["peak_id"],
                "matched_mz": pmz,
                "relative_intensity": matched_peak.get("relative_intensity"),
                "message": f"核查一致：{matched_peak['peak_id']} (m/z {pmz:.4f}, {rel:.1f}%) — {detail_txt}",
            }

    return {
        "status": "consistent" if sols else "unverified",
        "peak_id": matched_peak["peak_id"],
        "matched_mz": pmz,
        "relative_intensity": matched_peak.get("relative_intensity"),
        "message": f"谱峰确认：{matched_peak['peak_id']} (m/z {pmz:.4f}, {rel:.1f}%) — {detail_txt}",
    }

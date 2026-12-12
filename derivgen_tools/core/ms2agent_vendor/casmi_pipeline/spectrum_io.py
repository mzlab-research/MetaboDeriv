# -*- coding: utf-8 -*-
"""真实质谱数据读取：MGF / MSP / .ms（MS-DIAL 风格）。

设计要点（都是照真实文件实测出来的，不是猜的）：

1. **MGF 一个文件里可能有多条谱**，且 MSLEVEL=1 的块要丢掉（那是母离子同位素峰）。
   同一个 PEPMASS 的多个 MS2 块通常是不同碰撞能量 —— 默认合并成一条（峰取并集，
   同 mz 取最大强度），因为下游文本化只吃一份峰列表。

2. **.ms / .msp 用 `>tag value` 格式**。关键坑：`>ms1peaks` 段通常在**文件末尾**，
   里面是 MS1 同位素峰，**绝对不能混进 MS2 峰列表**，否则中性丢失全算错。

3. `.ms` 里可能有多个 `>collision` 段（如 35/45/55），每段一份 MS2 谱。
   默认合并；也可以 `merge_collisions=False` 拆开当独立样本。

4. 峰强度可能是科学计数法（`1.35545632E8`），必须用 float 解析。

5. `>parentmass` 有的是中性单同位素质量、有的已是加合物 m/z —— MS-DIAL 导出的是
   **加合物 m/z**（实测 Kaempferol 287.0555 = C15H10O6 的 [M+H]+）。
   本模块按「已是 precursor m/z」处理，与 normalize_input_record 的 parent_mz 语义一致。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 一行峰：mz 强度（强度可科学计数法）
_PEAK_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s+"
                      r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")

SUPPORTED_EXT = {".mgf", ".msp", ".ms", ".txt"}


# ---------------------------------------------------------------------------
# 加合物 → 电荷 / 极性
# ---------------------------------------------------------------------------
def parse_ionization(text: str) -> Tuple[str, int]:
    """'[M+H]+' -> ('positive', 1); '[M-H]-' -> ('negative', 1); '[M+2H]2+' -> ('positive', 2)"""
    if not text:
        return "positive", 1
    t = text.strip()
    mode = "negative" if t.endswith("-") or "-" in t.split("]")[-1] else "positive"
    # 末尾形如 2+ / 2- 的多电荷
    m = re.search(r"(\d+)\s*[+-]\s*$", t)
    charge = int(m.group(1)) if m else 1
    if "[M-H]" in t or "[M+Cl]" in t or "[M+FA-H]" in t or "[M+HCOO]" in t:
        mode = "negative"
    return mode, charge


def parse_charge_field(text: str) -> Tuple[str, int]:
    """MGF 的 CHARGE=1+ / 2- / 1"""
    if not text:
        return "positive", 1
    t = text.strip()
    mode = "negative" if "-" in t else "positive"
    m = re.search(r"(\d+)", t)
    return mode, int(m.group(1)) if m else 1


# ---------------------------------------------------------------------------
# 峰列表工具
# ---------------------------------------------------------------------------
def _merge_peaks(peak_lists: List[List[List[float]]], mz_decimals: int = 3) -> List[List[float]]:
    """多份峰列表取并集，同 mz 保留最大强度。

    ★ mz_decimals 默认 3（即 1 mDa 容差）：不同碰撞能量段里同一个碎片会有
      微小质量差（实测 Kaempferol 的 287.0552 / 287.0547），按 6 位小数归并
      会留下重复峰，把中性丢失算成一堆近零值。3 位小数足以合并同一碎片，
      又不会把真正不同的碎片误并（高分辨质谱区分同分异构碎片通常 >5 mDa）。
    """
    bucket: Dict[float, float] = {}
    for peaks in peak_lists:
        for mz, inten in peaks:
            key = round(float(mz), mz_decimals)
            if key not in bucket or inten > bucket[key]:
                bucket[key] = float(inten)
    return [[mz, bucket[mz]] for mz in sorted(bucket)]


def _clean_peaks(peaks: List[List[float]], parent_mz: Optional[float] = None,
                 min_intensity_ratio: float = 0.0,
                 drop_above_parent: bool = True) -> List[List[float]]:
    """去噪：可选按基峰比例过滤；丢掉高于母离子的峰（噪声/共流出）。"""
    if not peaks:
        return []
    base = max(p[1] for p in peaks)
    out = []
    for mz, inten in peaks:
        if min_intensity_ratio > 0 and inten < base * min_intensity_ratio:
            continue
        if drop_above_parent and parent_mz and mz > parent_mz + 0.5:
            continue
        out.append([mz, inten])
    return out


# ---------------------------------------------------------------------------
# MGF
# ---------------------------------------------------------------------------
def read_mgf(path: Path, merge_collisions: bool = True,
             min_intensity_ratio: float = 0.0) -> List[Dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    blocks = re.findall(r"BEGIN IONS(.*?)END IONS", text, re.S | re.I)

    ms2: List[Dict[str, Any]] = []
    for bi, block in enumerate(blocks):
        meta: Dict[str, str] = {}
        peaks: List[List[float]] = []
        for line in block.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            if "=" in line and not _PEAK_RE.match(line):
                k, _, v = line.partition("=")
                meta[k.strip().upper()] = v.strip()
                continue
            m = _PEAK_RE.match(line)
            if m:
                peaks.append([float(m.group(1)), float(m.group(2))])

        level = meta.get("MSLEVEL", "2")
        if str(level).strip() not in ("2", "3"):
            continue  # MS1 块丢掉

        pep = meta.get("PEPMASS", "")
        # PEPMASS 可能带强度："358.2015 12345"
        parent_mz = float(pep.split()[0]) if pep else None
        if parent_mz is None:
            continue

        mode, charge = parse_charge_field(meta.get("CHARGE", "1+"))
        title = meta.get("TITLE", "") or meta.get("FEATURE_ID", "")
        # MGF 通常不带化合物名，用文件名兜底作真值标注（如 laudanosine.mgf）
        fname_guess = Path(path).stem
        ms2.append({
            "spectrum_id": title or f"{fname_guess}_MS2_{bi + 1}",
            "parent_mz": parent_mz,
            "charge": charge,
            "ion_mode": mode,
            "peaks": _clean_peaks(peaks, parent_mz, min_intensity_ratio),
            "collision_energy": meta.get("COLLISION_ENERGY", meta.get("RTINSECONDS", "")),
            "compound_name": meta.get("NAME", meta.get("COMPOUND", "")) or fname_guess,
            "formula": meta.get("FORMULA", ""),
            "adduct": meta.get("ADDUCT", ""),
            "source_file": Path(path).name,
            "source_format": "mgf",
        })

    if merge_collisions and len(ms2) > 1:
        # 同母离子（0.01 Da 内）视为同一化合物的不同能量，合并
        groups: Dict[float, List[Dict[str, Any]]] = {}
        for r in ms2:
            key = round(r["parent_mz"], 2)
            groups.setdefault(key, []).append(r)
        merged = []
        for key, rs in groups.items():
            base = dict(rs[0])
            base["peaks"] = _merge_peaks([r["peaks"] for r in rs])
            base["n_spectra_merged"] = len(rs)
            base["spectrum_id"] = rs[0]["spectrum_id"]
            merged.append(base)
        return merged
    return ms2


# ---------------------------------------------------------------------------
# MSP / .ms（MS-DIAL、NIST 风格）
# ---------------------------------------------------------------------------
def read_msp(path: Path, merge_collisions: bool = True,
             min_intensity_ratio: float = 0.0) -> List[Dict[str, Any]]:
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()

    # 先按 >compound 切分成多个化合物记录（一个文件可能含多条）
    records: List[List[str]] = []
    cur: List[str] = []
    for line in lines:
        if re.match(r"^>\s*compound", line, re.I) and cur:
            records.append(cur)
            cur = []
        cur.append(line)
    if cur:
        records.append(cur)

    out: List[Dict[str, Any]] = []
    for rec in records:
        header: Dict[str, str] = {}
        # segments: [(collision_energy, peaks)]；ms1peaks 单独存，绝不进 MS2
        segments: List[Tuple[str, List[List[float]]]] = []
        cur_energy = ""
        cur_peaks: List[List[float]] = []
        in_ms1 = False
        saw_collision = False

        def flush():
            if cur_peaks and not in_ms1:
                segments.append((cur_energy, list(cur_peaks)))

        for line in rec:
            s = line.strip()
            if not s:
                continue
            if s.startswith(">"):
                tag, _, val = s[1:].partition(" ")
                tag = tag.strip().lower()
                val = val.strip()
                if tag == "ms1peaks":
                    flush()
                    cur_peaks = []
                    in_ms1 = True
                    continue
                if tag == "collision":
                    flush()
                    cur_peaks = []
                    in_ms1 = False
                    cur_energy = val
                    saw_collision = True
                    continue
                # 其它 >tag 都当元数据；遇到新元数据段也结束当前峰段
                if tag in ("compound", "formula", "parentmass", "ionization",
                           "precursormz", "precursor_mz", "name", "smiles",
                           "inchikey", "ionmode", "charge", "adduct", "mslevel"):
                    flush()
                    cur_peaks = []
                    in_ms1 = False
                header[tag] = val
                continue
            if in_ms1:
                continue  # ★ MS1 同位素峰，丢掉
            m = _PEAK_RE.match(s)
            if m:
                cur_peaks.append([float(m.group(1)), float(m.group(2))])
        flush()

        if not segments:
            continue

        name = header.get("compound") or header.get("name") or Path(path).stem
        pm = header.get("parentmass") or header.get("precursormz") or header.get("precursor_mz")
        parent_mz = float(pm.split()[0]) if pm else None
        mode, charge = parse_ionization(header.get("ionization", ""))
        if header.get("ionmode", "").lower().startswith("n"):
            mode = "negative"
        if header.get("charge"):
            try:
                charge = abs(int(re.sub(r"[^0-9]", "", header["charge"]) or "1"))
            except ValueError:
                pass

        if not saw_collision:
            # 没有 >collision 段，整个峰列表当一条 MS2
            segments = [("", _merge_peaks([p for _, p in segments]))]

        if merge_collisions:
            segments = [("+".join(e for e, _ in segments if e),
                         _merge_peaks([p for _, p in segments]))]

        for ei, (energy, peaks) in enumerate(segments):
            out.append({
                "spectrum_id": f"{name}" + (f"_CE{energy}" if energy and len(segments) > 1 else ""),
                "parent_mz": parent_mz,
                "charge": charge,
                "ion_mode": mode,
                "peaks": _clean_peaks(peaks, parent_mz, min_intensity_ratio),
                "collision_energy": energy,
                "compound_name": name,
                "formula": header.get("formula", ""),
                "adduct": header.get("ionization", ""),
                "smiles": header.get("smiles", ""),
                "inchikey": header.get("inchikey", ""),
                "source_file": Path(path).name,
                "source_format": "msp",
            })
    return out


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------
def load_spectra(path: str | Path, merge_collisions: bool = True,
                 min_intensity_ratio: float = 0.0) -> List[Dict[str, Any]]:
    """按扩展名自动选解析器。返回 normalize_input_record 可直接吃的 dict 列表。

    每个 dict 含：spectrum_id / parent_mz / charge / ion_mode / peaks /
                  compound_name / formula / adduct / source_file
    其中 compound_name / formula 是**真值标注**，用于算命中率，不喂给模型。
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".mgf":
        return read_mgf(p, merge_collisions, min_intensity_ratio)
    if ext in (".msp", ".ms", ".txt"):
        return read_msp(p, merge_collisions, min_intensity_ratio)
    raise ValueError(f"不支持的格式 {ext}；支持 {sorted(SUPPORTED_EXT)}")


def load_dir(directory: str | Path, **kwargs) -> List[Dict[str, Any]]:
    """目录下所有支持的文件。"""
    out: List[Dict[str, Any]] = []
    for p in sorted(Path(directory).iterdir()):
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXT:
            out.extend(load_spectra(p, **kwargs))
    return out


def to_pipeline_record(spec: Dict[str, Any], index: int = 0) -> Dict[str, Any]:
    """转成 casmi_pipeline.preprocess.normalize_input_record 认识的形状。

    ★ 关键：峰字段名必须是 "ms"，不是 "peaks"（踩过这个坑）。
    """
    return {
        "spectrum_id": spec.get("spectrum_id") or f"SPEC_{index}",
        "parent_mz": spec["parent_mz"],
        "charge": spec.get("charge", 1),
        "ion_mode": spec.get("ion_mode", "positive"),
        "ms": [[float(mz), float(it)] for mz, it in spec.get("peaks", [])],
    }
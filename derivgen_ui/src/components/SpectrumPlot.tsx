import React from "react";

export interface SpecPeak { mz: number; intensity: number; }
export interface TheoPeak { mz: number; intensity: number; annotation?: string; }

interface Props {
  peaks: SpecPeak[];
  precursorMz?: number;
  mode?: "single" | "mirror";
  theoretical?: TheoPeak[];
  height?: number;
  title?: string;
  /** 镜像模式：点击理论峰 → 碎片↔结构高亮联动 */
  onTheoClick?: (t: TheoPeak) => void;
  activeTheoMz?: number | null;
  /** 实验谱模式：L1 AI引用峰(紫)、L2直接匹配峰(绿)、当前选中峰、点击峰联动 */
  citedMzs?: number[];
  matchedMzs?: number[];
  activeExpMz?: number | null;
  onPeakClick?: (p: SpecPeak) => void;
}

const W = 640;
const PAD_L = 46;
const PAD_R = 18;

/** SVG stick-plot 谱图组件：单谱 / 实测-理论镜像双模式。
 *  母离子橙色标注；L1引用峰紫色、L2直接匹配峰绿色；支持点击联动下方结构映射。 */
const SpectrumPlot: React.FC<Props> = ({
  peaks, precursorMz, mode = "single", theoretical = [], height = 170, title,
  onTheoClick, activeTheoMz, citedMzs = [], matchedMzs = [], activeExpMz, onPeakClick,
}) => {
  if (!peaks || peaks.length === 0) {
    return <div style={{ color: "#999", fontSize: "0.85em", textAlign: "center", padding: "30px 10px" }}>No experimental MS2 spectrum for this peak (MS1 only).</div>;
  }
  const mzs = peaks.map(p => p.mz);
  const x0 = Math.min(...mzs, precursorMz ?? Infinity) - 12;
  const x1 = Math.max(...mzs, precursorMz ?? -Infinity) + 12;
  const sx = (m: number) => PAD_L + ((m - x0) / (x1 - x0)) * (W - PAD_L - PAD_R);
  const maxI = Math.max(...peaks.map(p => p.intensity), 1);
  const top5 = [...peaks].sort((a, b) => b.intensity - a.intensity).slice(0, 5);

  const mirror = mode === "mirror";
  const base = mirror ? Math.round(height * 0.5) : height - 26;
  const hUp = mirror ? base - 24 : base - 26;
  const hDown = mirror ? height - base - 26 : 0;
  const maxT = Math.max(...theoretical.map(t => t.intensity), 1);

  const ticks: number[] = [];
  const span = x1 - x0;
  const step = span > 300 ? 100 : span > 150 ? 50 : 25;
  for (let m = Math.ceil(x0 / step) * step; m <= x1; m += step) ticks.push(m);

  const isPrec = (m: number) => precursorMz !== undefined && Math.abs(m - precursorMz) < 0.015;
  const hasNear = (arr: number[], m: number) => arr.some(v => Math.abs(v - m) <= 0.008);

  const precPeaks = peaks.filter(p => isPrec(p.mz));
  const precLabelMz = precPeaks.length
    ? precPeaks.reduce((a, b) => (b.intensity > a.intensity ? b : a)).mz
    : null;

  type Lab = { mz: number; x: number; y: number; text: string; prec: boolean };
  const cand: Lab[] = [];
  if (precLabelMz !== null) {
    const p = precPeaks.find(q => q.mz === precLabelMz)!;
    const hh = Math.max(2, (p.intensity / maxI) * hUp);
    cand.push({ mz: p.mz, x: sx(p.mz), y: base - hh - 14, text: `[M+tag]+ ${p.mz.toFixed(2)}`, prec: true });
  }
  top5.forEach(p => {
    if (isPrec(p.mz)) return;
    const hh = Math.max(2, (p.intensity / maxI) * hUp);
    cand.push({ mz: p.mz, x: sx(p.mz), y: base - hh - 4, text: p.mz.toFixed(2), prec: false });
  });
  const placed: Lab[] = [];
  const labels: Lab[] = [];
  cand.forEach(c => {
    const halfW = c.prec ? 38 : 15;
    let y = c.y;
    for (let attempt = 0; attempt < 3; attempt++) {
      const clash = placed.some(q => Math.abs(q.x - c.x) < halfW + (q.prec ? 38 : 15) && Math.abs(q.y - y) < 10);
      if (!clash) break;
      y -= 10;
      if (attempt === 2) return;
    }
    if (y < 10) return;
    const lab = { ...c, y };
    placed.push(lab);
    labels.push(lab);
  });
  const labelFor = (mz: number) => labels.find(l => l.mz === mz);

  return (
    <div className="spectrum-plot">
      {title && <div style={{ fontFamily: "monospace", fontSize: "0.72em", color: "#68788f", display: "flex", justifyContent: "space-between", padding: "0 4px 2px" }}><span>{title}</span><span>m/z →</span></div>}
      <svg viewBox={`0 0 ${W} ${height}`} width="100%" height={height} preserveAspectRatio="xMidYMid meet" style={{ display: "block", background: "#fbfcfe", border: "1px solid #dfe6ee", borderRadius: 8 }}>
        <line x1={PAD_L - 6} y1={base} x2={W - PAD_R + 4} y2={base} stroke="#c6d0dc" strokeWidth={1.2} />
        {ticks.map(m => (
          <g key={m}>
            <line x1={sx(m)} y1={base} x2={sx(m)} y2={base + 4} stroke="#c6d0dc" />
            <text x={sx(m)} y={base + (mirror ? -4 : 15)} fontSize={9} fill="#8a97a8" textAnchor="middle">{m}</text>
          </g>
        ))}
        {peaks.map((p, i) => {
          const hh = Math.max(2, (p.intensity / maxI) * hUp);
          const prec = isPrec(p.mz);
          const isCited = !prec && hasNear(citedMzs, p.mz);
          const isMatched = !prec && hasNear(matchedMzs, p.mz);
          const isActive = activeExpMz != null && Math.abs(p.mz - activeExpMz) <= 0.008;
          const lab = labelFor(p.mz);
          const tipY = base - hh;
          const stroke = prec ? "#e8930c" : isCited ? "#7a4fd0" : isMatched ? "#177a48" : "#2f6fed";
          const sw = isActive ? 2.9 : prec ? 2.4 : (isCited || isMatched) ? 1.85 : 1.3;
          const roleNotes: string[] = [];
          if (isCited) roleNotes.push("L1 AI引用");
          if (isMatched) roleNotes.push("L2 已匹配");
          if (onPeakClick && !prec) roleNotes.push("点击查看结构映射");
          return (
            <g key={i}
               style={onPeakClick && !prec ? { cursor: "pointer" } : undefined}
               onClick={onPeakClick && !prec ? () => onPeakClick(p) : undefined}>
              {onPeakClick && !prec && (
                <rect x={sx(p.mz) - 5} y={tipY - 6} width={10} height={hh + 8} fill="transparent" />
              )}
              <line x1={sx(p.mz)} y1={base} x2={sx(p.mz)} y2={tipY} stroke={stroke} strokeWidth={sw}>
                <title>{`m/z ${p.mz.toFixed(4)} · int ${Math.round(p.intensity).toLocaleString()}${roleNotes.length ? ` · ${roleNotes.join(' / ')}` : ''}`}</title>
              </line>
              {isActive && (
                <circle cx={sx(p.mz)} cy={tipY} r={3.2} fill={stroke} stroke="#fff" strokeWidth={1} />
              )}
              {isCited && !isActive && (
                <circle cx={sx(p.mz)} cy={tipY - 2} r={2.2} fill="#7a4fd0" />
              )}
              {lab && lab.y < tipY - 8 && (
                <line x1={sx(p.mz)} y1={tipY - 2} x2={sx(p.mz)} y2={lab.y + 3}
                      stroke={lab.prec ? "#e0a94a" : "#9fb0c8"} strokeWidth={0.7} strokeDasharray="2 2" />
              )}
              {lab && (
                <text x={lab.x} y={lab.y} fontSize={lab.prec ? 9 : 8.5}
                      fill={lab.prec ? "#b26a05" : isCited ? "#5c34b0" : isMatched ? "#177a48" : "#41537a"}
                      textAnchor="middle" fontWeight={lab.prec || isCited ? 600 : 400}>{lab.text}</text>
              )}
            </g>
          );
        })}
        {mirror && theoretical.map((t, i) => {
          const hh = Math.max(2, (t.intensity / maxT) * hDown);
          const match = peaks.find(p => Math.abs(p.mz - t.mz) < 0.01);
          const isActive = activeTheoMz != null && Math.abs(t.mz - activeTheoMz) < 0.001;
          return (
            <g key={`t${i}`}
               style={onTheoClick ? { cursor: "pointer" } : undefined}
               onClick={onTheoClick ? () => onTheoClick(t) : undefined}>
              {onTheoClick && <rect x={sx(t.mz) - 7} y={base} width={14} height={hh + 16} fill="transparent" />}
              <line x1={sx(t.mz)} y1={base} x2={sx(t.mz)} y2={base + hh} stroke={isActive ? "#2f6fed" : "#7a4fd0"} strokeWidth={isActive ? 3 : 1.8}>
                <title>{`theo ${t.mz.toFixed(4)} · ${t.annotation || ""}${onTheoClick ? " · 点击高亮对应子结构" : ""}`}</title>
              </line>
              <text x={sx(t.mz)} y={base + hh + 11} fontSize={8.5} fill={isActive ? "#1d4fc4" : "#6a3fc0"} fontWeight={isActive ? 700 : 400} textAnchor="middle">{t.annotation || t.mz.toFixed(2)}</text>
              {match && <line x1={sx(t.mz)} y1={base - Math.max(2, (match.intensity / maxI) * hUp)} x2={sx(t.mz)} y2={base + hh} stroke="#1fa860" strokeWidth={1} strokeDasharray="3 3" opacity={0.8} />}
            </g>
          );
        })}
        {mirror && <>
          <text x={W - 20} y={16} fontSize={9} fill="#2f6fed" textAnchor="end">EXP ↑</text>
          <text x={W - 20} y={height - 8} fontSize={9} fill="#7a4fd0" textAnchor="end">THEO ↓</text>
        </>}
      </svg>
    </div>
  );
};

export default SpectrumPlot;

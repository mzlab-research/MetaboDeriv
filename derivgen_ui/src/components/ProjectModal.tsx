import React, { useEffect, useState } from "react";

export interface ProjectFormPayload {
  name: string;
  default_library: string;
  reagent: string;
  sample_type: string;
  instrument: string;
  default_mode: "pos" | "neg";
  notes: string;
}

interface ProjectModalProps {
  isOpen: boolean;
  mode: "create" | "edit";
  initialProject?: any;
  availableDbs: any[];
  onClose: () => void;
  onSave: (payload: ProjectFormPayload) => Promise<void> | void;
}

const REAGENT_PRESETS = ["FMP-10", "3-NPH", "Dansylation", "None"];
const SAMPLE_PRESETS = ["Standards", "Serum / Plasma", "Tissue", "Urine", "Cell Extract"];
const INSTRUMENT_PRESETS = ["Orbitrap", "Q-TOF", "FT-ICR"];

const chipStyle = (active: boolean): React.CSSProperties => ({
  padding: "3px 9px",
  borderRadius: 12,
  border: active ? "1px solid #2f6fed" : "1px solid #d4dde8",
  background: active ? "#eef4ff" : "#f8fafc",
  color: active ? "#2253b8" : "#4b5b73",
  fontSize: "0.78em",
  fontWeight: active ? 700 : 500,
  cursor: "pointer",
});

export const ProjectModal: React.FC<ProjectModalProps> = ({
  isOpen,
  mode,
  initialProject,
  availableDbs,
  onClose,
  onSave,
}) => {
  const [name, setName] = useState("");
  const [defaultLibrary, setDefaultLibrary] = useState("");
  const [reagent, setReagent] = useState("");
  const [reagentDirty, setReagentDirty] = useState(false);
  const [sampleType, setSampleType] = useState("");
  const [instrument, setInstrument] = useState("");
  const [defaultMode, setDefaultMode] = useState<"pos" | "neg">("pos");
  const [notes, setNotes] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    if (mode === "edit" && initialProject) {
      setName(initialProject.name || "");
      setDefaultLibrary(String(initialProject.default_library || initialProject.database || "").replace(/\.db$/i, ""));
      setReagent(initialProject.reagent || "");
      setReagentDirty(Boolean(initialProject.reagent));
      setSampleType(initialProject.sample_type || "");
      setInstrument(initialProject.instrument || "");
      setDefaultMode(initialProject.default_mode === "neg" ? "neg" : "pos");
      setNotes(initialProject.notes || "");
    } else {
      const preferredDb =
        availableDbs.find((d) => Number(d.derivatives_count || 0) > 0) ||
        availableDbs.find((d) => d.name === "HMDB") ||
        availableDbs[0];
      const libName = preferredDb?.name || "";
      setName("");
      setDefaultLibrary(libName);
      setReagent(Array.isArray(preferredDb?.reagents) ? preferredDb.reagents.join(" + ") : "");
      setReagentDirty(false);
      setSampleType("");
      setInstrument("");
      setDefaultMode("pos");
      setNotes("");
    }
    setSaving(false);
  }, [isOpen, mode, initialProject, availableDbs]);

  if (!isOpen) return null;

  const handleLibChange = (libName: string) => {
    setDefaultLibrary(libName);
    if (!reagentDirty) {
      const db = availableDbs.find((d) => d.name === libName);
      setReagent(Array.isArray(db?.reagents) ? db.reagents.join(" + ") : "");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim();
    if (!cleanName) return alert("请输入项目名称 (Project Name)");
    setSaving(true);
    try {
      await onSave({
        name: cleanName,
        default_library: defaultLibrary ? `${defaultLibrary.replace(/\.db$/i, "")}.db` : "",
        reagent: reagent === "None" ? "" : reagent.trim(),
        sample_type: sampleType.trim(),
        instrument: instrument.trim(),
        default_mode: defaultMode,
        notes: notes.trim(),
      });
      onClose();
    } catch (err) {
      alert("Save project failed: " + err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        backgroundColor: "rgba(15, 28, 46, 0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 1100,
        padding: 16,
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{
          width: "min(580px, 95vw)",
          maxHeight: "90vh",
          overflowY: "auto",
          margin: 0,
          padding: "22px 24px",
          boxShadow: "0 18px 42px rgba(15, 28, 46, 0.25)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <h3 style={{ margin: 0, fontSize: "1.15em", color: "#16233a" }}>
            {mode === "edit" ? "✏️ Edit Project Metadata" : "📁 New Experimental Project"}
          </h3>
          <button
            type="button"
            className="button-secondary"
            style={{ padding: "4px 10px", fontSize: "0.85em" }}
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <p style={{ margin: "0 0 14px", fontSize: "0.82em", color: "#5e6f87" }}>
          仅「Project Name」必填；共享衍生化库可在多个项目之间直接复用，项目内每次运行将保留为独立 Annotation Run。
        </p>

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 13 }}>
          <div>
            <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
              Project Name <span style={{ color: "#e74c3c" }}>*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：FMP-10_58标品验证 或 血清Batch1"
              autoFocus
              required
              style={{ width: "100%", padding: "8px 10px", borderRadius: 6, border: "1px solid #cbd5e1", boxSizing: "border-box" }}
            />
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1.2fr 0.8fr", gap: 12 }}>
            <div>
              <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
                Default Shared Library
              </label>
              <select
                value={defaultLibrary}
                onChange={(e) => handleLibChange(e.target.value)}
                style={{ width: "100%", padding: "8px 10px", borderRadius: 6, border: "1px solid #cbd5e1", background: "#fff" }}
              >
                <option value="">-- Select Shared Library --</option>
                {availableDbs.map((db) => (
                  <option key={db.name} value={db.name}>
                    {db.name} ({Number(db.derivatives_count || 0).toLocaleString()} 衍生物
                    {db.reagents?.length ? ` · ${db.reagents.join("+")}` : ""})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
                Default Ion Mode
              </label>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  type="button"
                  onClick={() => setDefaultMode("pos")}
                  style={{
                    flex: 1,
                    padding: "8px",
                    borderRadius: 6,
                    border: defaultMode === "pos" ? "1px solid #2980b9" : "1px solid #cbd5e1",
                    background: defaultMode === "pos" ? "#3498db" : "#f8fafc",
                    color: defaultMode === "pos" ? "#fff" : "#334155",
                    fontWeight: 600,
                    cursor: "pointer",
                  }}
                >
                  Positive (+)
                </button>
                <button
                  type="button"
                  onClick={() => setDefaultMode("neg")}
                  style={{
                    flex: 1,
                    padding: "8px",
                    borderRadius: 6,
                    border: defaultMode === "neg" ? "1px solid #2980b9" : "1px solid #cbd5e1",
                    background: defaultMode === "neg" ? "#3498db" : "#f8fafc",
                    color: defaultMode === "neg" ? "#fff" : "#334155",
                    fontWeight: 600,
                    cursor: "pointer",
                  }}
                >
                  Negative (-)
                </button>
              </div>
            </div>
          </div>

          <div>
            <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
              Derivatization Reagent（选填，选库可自动带出）
            </label>
            <input
              type="text"
              value={reagent}
              onChange={(e) => { setReagentDirty(true); setReagent(e.target.value); }}
              placeholder="例如：FMP-10, 3-NPH, Dansylation"
              style={{ width: "100%", padding: "7px 10px", borderRadius: 6, border: "1px solid #cbd5e1", boxSizing: "border-box" }}
            />
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
              {REAGENT_PRESETS.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  style={chipStyle((preset === "None" && !reagent) || reagent === preset)}
                  onClick={() => { setReagentDirty(true); setReagent(preset === "None" ? "" : preset); }}
                >
                  {preset}
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
                Sample Type（选填）
              </label>
              <input
                type="text"
                value={sampleType}
                onChange={(e) => setSampleType(e.target.value)}
                placeholder="例如：Standards / Serum"
                style={{ width: "100%", padding: "7px 10px", borderRadius: 6, border: "1px solid #cbd5e1", boxSizing: "border-box" }}
              />
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap", marginTop: 6 }}>
                {SAMPLE_PRESETS.map((preset) => (
                  <button key={preset} type="button" style={chipStyle(sampleType === preset)} onClick={() => setSampleType(preset)}>
                    {preset}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
                Instrument（选填）
              </label>
              <input
                type="text"
                value={instrument}
                onChange={(e) => setInstrument(e.target.value)}
                placeholder="例如：Orbitrap / Q-TOF"
                style={{ width: "100%", padding: "7px 10px", borderRadius: 6, border: "1px solid #cbd5e1", boxSizing: "border-box" }}
              />
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap", marginTop: 6 }}>
                {INSTRUMENT_PRESETS.map((preset) => (
                  <button key={preset} type="button" style={chipStyle(instrument === preset)} onClick={() => setInstrument(preset)}>
                    {preset}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div>
            <label style={{ display: "block", fontSize: "0.86em", fontWeight: 700, marginBottom: 5 }}>
              Notes（选填：碰撞能量、衍生化反应条件、实验目的等）
            </label>
            <textarea
              rows={3}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="例如：NCE 20/40/60，FMP-10 室温衍生 30 min..."
              style={{ width: "100%", padding: "8px 10px", borderRadius: 6, border: "1px solid #cbd5e1", resize: "vertical", boxSizing: "border-box" }}
            />
          </div>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="button-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="button-primary" disabled={saving}>
              {saving ? "Saving..." : mode === "edit" ? "Save Metadata" : "Create Project"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};

export default ProjectModal;

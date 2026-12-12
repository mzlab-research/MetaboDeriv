import React from 'react';
import { engineInvoke } from "../engine";

export interface ReagentMs2Context {
  permanent_charge?: boolean;
  likely_ion_forms?: string[];
  diagnostic_ions?: number[];
  diagnostic_losses?: number[];
  note?: string;
}

interface ReagentModalProps {
  onClose: () => void;
  onSave: (
    name: string,
    targetMap: Record<string, string>,
    description: string,
    ms2Context?: ReagentMs2Context
  ) => void;
  initial?: {
    name: string;
    description: string;
    rules: Record<string, string>;
    ms2_context?: ReagentMs2Context | null;
  } | null;
}

interface RuleEntry { targetName: string; smirks: string; }

interface ValResult {
  target: string; ok: boolean; error?: string | null; warn?: string;
  tag_placeholder?: boolean; example_parent?: string; example_product?: string; example_name?: string;
}

// 向导模式：官能团 → 反应物/产物模板。{TAG} 由用户填写的「标签结构」替换。
// 标签结构 = 试剂连接到目标原子之后的那一段 SMILES（从与目标相连的第一个原子写起）。
interface FG {
  key: string; label: string; desc: string; smirks: string; tagHint: string; tagExample: string;
}
const FGS: FG[] = [
  { key: 'carboxyl', label: 'Carboxyl', desc: '羧基 -COOH（脂肪酸、氨基酸的酸端）',
    smirks: '[CX3:1](=[OX1:2])[OX2H1]>>[C:1](=[O:2]){TAG}',
    tagHint: '从与羰基碳相连的原子写起（常见为 N）', tagExample: '[NH][NH]c1cccc(c1)[N+](=O)[O-]' },
  { key: 'carbonyl', label: 'Carbonyl', desc: '醛/酮羰基 C=O（不含羧酸、酰胺）',
    smirks: '[CX3;!$(C(=O)[O,N]):1]=[OX1:2]>>[C:1]={TAG}',
    tagHint: '从与碳形成双键的原子写起（常见为 N，如腙）', tagExample: 'N[NH]c1cccc(c1)[N+](=O)[O-]' },
  { key: 'phosphoryl', label: 'Phosphoryl', desc: '磷酸基 P-OH',
    smirks: '[P:1](=[O:2])[OH:3]>>[P:1](=[O:2]){TAG}',
    tagHint: '从与磷相连的原子写起', tagExample: '[NH][NH]c1cccc(c1)[N+](=O)[O-]' },
  { key: 'phenol', label: 'Phenolic Hydroxyl', desc: '酚羟基 Ar-OH（酪氨酸、多巴胺等）',
    smirks: '[OH:1][c:2]>>[c:2][O:1]{TAG}',
    tagHint: '从与氧相连的原子写起', tagExample: 'c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C' },
  { key: 'amine', label: 'Primary Amine', desc: '伯胺 -NH2（氨基酸、多巴胺、腐胺等）',
    smirks: '[NX3H2:1]>>[NH:1]{TAG}',
    tagHint: '从与氮相连的原子写起', tagExample: 'c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C' },
  { key: 'alcohol', label: 'Alcohol Hydroxyl', desc: '醇羟基 C-OH',
    smirks: '[CX4:1][OH:2]>>[C:1][O:2]{TAG}',
    tagHint: '从与氧相连的原子写起', tagExample: 'C(=O)C' },
  { key: 'thiol', label: 'Thiol', desc: '巯基 -SH（半胱氨酸）',
    smirks: '[SX2H1:1]>>[S:1]{TAG}',
    tagHint: '从与硫相连的原子写起', tagExample: 'C(=O)C' },
];

// 完整示例（一键载入）
const EXAMPLES: {
  name: string;
  description: string;
  rows: { fg: string; tag: string }[];
  ms2_context?: ReagentMs2Context;
}[] = [
  { name: 'FMP-10-example', description: 'MALDI 成像反应基质，靶点酚羟基与伯胺',
    rows: [
      { fg: 'phenol', tag: 'c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C' },
      { fg: 'amine', tag: 'c3cc(-c4c5ccccc5cc5ccccc45)cc[n+]3C' } ],
    ms2_context: {
      permanent_charge: true,
      likely_ion_forms: ['[M+C20H14N]+'],
      diagnostic_ions: [268.1121],
      note: 'FMP-10 带永久正电荷（[M+C20H14N]+），常见基峰/强峰为标签阳离子 m/z 268.1121，结合母体官能团中性丢失区分同分异构体。',
    } },
  { name: '3-NPH-example', description: '羰基/羧基/磷酸基衍生化，提高 LC-MS 灵敏度',
    rows: [
      { fg: 'carboxyl', tag: '[NH][NH]c1cccc(c1)[N+](=O)[O-]' },
      { fg: 'carbonyl', tag: 'N[NH]c1cccc(c1)[N+](=O)[O-]' },
      { fg: 'phosphoryl', tag: '[NH][NH]c1cccc(c1)[N+](=O)[O-]' } ],
    ms2_context: {
      permanent_charge: false,
      likely_ion_forms: ['[M-H]-', '[M+H]+'],
      diagnostic_ions: [138.0304, 152.0436],
      note: '3-NPH 为中性衍生化标签（单衍生物净增 +135.0433 Da），负离子常见标签碎片 m/z 138.0304 与 m/z 152.0436。',
    } },
];

// 手动模式的模板（保留原有 5 个）
const TEMPLATES: Record<string, string> = {
  "Phosphate": "[P:1](=[O:2])([OH:3])>>[P:1](=[O:2])([O:3][Tag])",
  "Carboxyl": "[CX3:1](=[OX1:2])[OX2H1:3]>>[C:1](=[O:2])[NH][Tag]",
  "Carbonyl": "[CX3:1]=[OX1:2]>>[C:1]=N[Tag]",
  "Phenolic OH": "[c:1][OH:2]>>[c:1][O:2][Tag]",
  "Primary Amine": "[N:1][H2:2]>>[N:1][H:2][Tag]"
};

const box: React.CSSProperties = { border: '1px solid #eee', padding: '15px', borderRadius: '8px', backgroundColor: '#fafafa' };
const help: React.CSSProperties = { fontSize: '0.75em', color: '#6b7a90', marginTop: 4, lineHeight: 1.5 };
const tabBtn = (on: boolean): React.CSSProperties => ({
  padding: '6px 16px', border: '1px solid #cfd8e3', cursor: 'pointer', fontWeight: 600, fontSize: '0.85em',
  background: on ? '#3498db' : 'white', color: on ? 'white' : '#445', borderRadius: 6 });

function parseNumberList(raw: string): { values: number[]; invalid: string[] } {
  const tokens = raw.split(/[,，;；\s]+/).map(s => s.trim()).filter(Boolean);
  const values: number[] = [];
  const invalid: string[] = [];
  tokens.forEach(tok => {
    const num = Number(tok);
    if (Number.isFinite(num) && num > 0) {
      values.push(num);
    } else {
      invalid.push(tok);
    }
  });
  return { values, invalid };
}

const ReagentModal: React.FC<ReagentModalProps> = ({ onClose, onSave, initial }) => {
  const [mode, setMode] = React.useState<'wizard' | 'manual'>(initial ? 'manual' : 'wizard');
  const [name, setName] = React.useState(initial?.name || '');
  const [description, setDescription] = React.useState(initial?.description || '');
  const [showGuide, setShowGuide] = React.useState(!initial);

  const initCtx = initial?.ms2_context;
  const hasInitialCtx = Boolean(
    initCtx && (
      initCtx.permanent_charge ||
      (initCtx.likely_ion_forms && initCtx.likely_ion_forms.length > 0) ||
      (initCtx.diagnostic_ions && initCtx.diagnostic_ions.length > 0) ||
      (initCtx.diagnostic_losses && initCtx.diagnostic_losses.length > 0) ||
      (initCtx.note && initCtx.note.trim().length > 0)
    )
  );
  const [showMs2Ctx, setShowMs2Ctx] = React.useState(hasInitialCtx);
  const [permanentCharge, setPermanentCharge] = React.useState(Boolean(initCtx?.permanent_charge));
  const [ionFormsText, setIonFormsText] = React.useState((initCtx?.likely_ion_forms || []).join(', '));
  const [diagIonsText, setDiagIonsText] = React.useState((initCtx?.diagnostic_ions || []).join(', '));
  const [diagLossesText, setDiagLossesText] = React.useState((initCtx?.diagnostic_losses || []).join(', '));
  const [ms2Note, setMs2Note] = React.useState(initCtx?.note || '');

  // 向导状态
  const [wizRows, setWizRows] = React.useState<{ fg: string; tag: string }[]>([]);
  // 手动状态
  const [manualRules, setManualRules] = React.useState<RuleEntry[]>(
    initial?.rules && Object.keys(initial.rules).length > 0
      ? Object.entries(initial.rules).map(([targetName, smirks]) => ({ targetName, smirks }))
      : [{ targetName: '', smirks: '' }]);

  const wizardRules: RuleEntry[] = React.useMemo(() => wizRows.map(r => {
    const fg = FGS.find(f => f.key === r.fg)!;
    return { targetName: fg.label, smirks: fg.smirks.replace('{TAG}', r.tag.trim() || '[Tag]') };
  }), [wizRows]);

  const rules = mode === 'wizard' ? wizardRules : manualRules;

  const [valResults, setValResults] = React.useState<ValResult[] | null>(null);
  const [validating, setValidating] = React.useState(false);
  const [previews, setPreviews] = React.useState<Record<number, string>>({});

  const incomplete = rules.length === 0 || rules.some(r => !r.targetName || !r.smirks);

  // 校验（silent=true 时不弹窗）；返回结果并顺带为每条有效规则生成预览图
  const runValidation = async (silent: boolean, snapshot: RuleEntry[] = rules): Promise<ValResult[] | null> => {
    if (snapshot.length === 0 || snapshot.some(r => !r.targetName || !r.smirks)) {
      if (!silent) alert('请先填写完整：每条规则都需要「目标名称」和 SMIRKS。');
      return null;
    }
    setValidating(true);
    try {
      const targetMap: Record<string, string> = {};
      snapshot.forEach(r => { targetMap[r.targetName] = r.smirks; });
      const res: string = await engineInvoke(JSON.stringify({ command: "validate_reagent", params: { rules: targetMap } }));
      const d = JSON.parse(res);
      if (d.status !== 'success') { if (!silent) alert('Validation error: ' + d.message); return null; }
      const results: ValResult[] = d.results;
      setValResults(results);
      const imgs: Record<number, string> = {};
      for (let i = 0; i < results.length; i++) {
        const vr = results[i];
        if (vr.ok && vr.example_parent && vr.example_product) {
          try {
            const ir: string = await engineInvoke(JSON.stringify({ command: "get_image", params: { parent_smi: vr.example_parent, product_smi: vr.example_product } }));
            const svg = JSON.parse(ir).svg;
            if (svg) imgs[i] = svg;
          } catch (e) { console.error(e); }
        }
      }
      setPreviews(imgs);
      return results;
    } catch (e) { if (!silent) alert('Validation failed: ' + e); return null; }
    finally { setValidating(false); }
  };

  // 规则变化后停顿 0.7 秒自动校验并出预览图
  const rulesKey = JSON.stringify(rules);
  React.useEffect(() => {
    setValResults(null); setPreviews({});
    if (incomplete) return;
    const t = setTimeout(() => { runValidation(true, rules); }, 700);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rulesKey]);

  // —— 向导操作 ——
  const toggleFg = (key: string) => {
    setWizRows(rows => rows.some(r => r.fg === key) ? rows.filter(r => r.fg !== key) : [...rows, { fg: key, tag: '' }]);
  };
  const setTag = (key: string, tag: string) => setWizRows(rows => rows.map(r => r.fg === key ? { ...r, tag } : r));
  const applyTagToAll = (tag: string) => setWizRows(rows => rows.map(r => ({ ...r, tag })));
  const loadExample = (idx: number) => {
    const ex = EXAMPLES[idx];
    setName(ex.name); setDescription(ex.description); setWizRows(ex.rows.map(r => ({ ...r })));
    if (ex.ms2_context) {
      setPermanentCharge(Boolean(ex.ms2_context.permanent_charge));
      setIonFormsText((ex.ms2_context.likely_ion_forms || []).join(', '));
      setDiagIonsText((ex.ms2_context.diagnostic_ions || []).join(', '));
      setDiagLossesText((ex.ms2_context.diagnostic_losses || []).join(', '));
      setMs2Note(ex.ms2_context.note || '');
      setShowMs2Ctx(true);
    }
    setMode('wizard');
  };
  const switchToManual = () => { if (mode === 'wizard' && wizardRules.length > 0) setManualRules(wizardRules); setMode('manual'); };

  // —— 手动操作 ——
  const addRule = () => setManualRules([...manualRules, { targetName: '', smirks: '' }]);
  const removeRule = (i: number) => setManualRules(manualRules.filter((_, k) => k !== i));
  const updateRule = (i: number, field: keyof RuleEntry, v: string) => {
    const n = manualRules.map(r => ({ ...r })); n[i][field] = v; setManualRules(n);
  };
  const applyTemplate = (i: number, key: string) => {
    if (!key) return;
    const n = manualRules.map(r => ({ ...r })); n[i].targetName = key; n[i].smirks = TEMPLATES[key]; setManualRules(n);
  };

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result as string;
      try {
        const data = JSON.parse(content);
        if (data.name) setName(data.name);
        if (data.description) setDescription(data.description);
        if (data.ms2_context && typeof data.ms2_context === 'object') {
          const mc = data.ms2_context;
          setPermanentCharge(Boolean(mc.permanent_charge));
          setIonFormsText(Array.isArray(mc.likely_ion_forms) ? mc.likely_ion_forms.join(', ') : '');
          setDiagIonsText(Array.isArray(mc.diagnostic_ions) ? mc.diagnostic_ions.join(', ') : '');
          setDiagLossesText(Array.isArray(mc.diagnostic_losses) ? mc.diagnostic_losses.join(', ') : '');
          setMs2Note(typeof mc.note === 'string' ? mc.note : '');
          setShowMs2Ctx(true);
        }
        if (data.rules && typeof data.rules === 'object') {
          setManualRules(Object.entries(data.rules).map(([targetName, smirks]) => ({ targetName, smirks: smirks as string })));
          setMode('manual');
          return;
        }
      } catch (err) {
        const lines = content.split('\n').map(l => l.trim()).filter(l => l.length > 5);
        const imported: RuleEntry[] = [];
        lines.forEach(line => {
          const sep = line.includes(':') ? ':' : (line.includes('\t') ? '\t' : ',');
          const parts = line.split(sep);
          if (parts.length >= 2) imported.push({ targetName: parts[0].trim(), smirks: parts.slice(1).join(sep).trim() });
        });
        if (imported.length > 0) { setManualRules(imported); setMode('manual'); }
        else alert("Could not find valid rules in file. Use 'Name:SMIRKS' format.");
      }
    };
    reader.readAsText(file);
  };

  const handleConfirm = async () => {
    if (!name.trim()) return alert('请填写试剂名称（Reagent Name）。');
    if (rules.length === 0) return alert(mode === 'wizard' ? '请至少选择一个目标官能团。' : '请至少添加一条规则。');
    if (mode === 'wizard' && wizRows.some(r => !r.tag.trim())) return alert('向导模式下，每个已选官能团都需要填写「标签结构」。可点「载入示例」查看写法。');

    const parsedIons = parseNumberList(diagIonsText);
    if (parsedIons.invalid.length > 0) {
      return alert(`特征报告离子 m/z 格式无效：${parsedIons.invalid.join(', ')}（请输入正数，多值用逗号分隔）。`);
    }
    const parsedLosses = parseNumberList(diagLossesText);
    if (parsedLosses.invalid.length > 0) {
      return alert(`特征中性丢失 Da 格式无效：${parsedLosses.invalid.join(', ')}（请输入正数，多值用逗号分隔）。`);
    }
    const ionForms = ionFormsText.split(/[,，;；]+/).map(s => s.trim()).filter(Boolean);
    const trimmedNote = ms2Note.trim();
    const ms2Ctx: ReagentMs2Context = {};
    if (permanentCharge) ms2Ctx.permanent_charge = true;
    if (ionForms.length > 0) ms2Ctx.likely_ion_forms = ionForms;
    if (parsedIons.values.length > 0) ms2Ctx.diagnostic_ions = parsedIons.values;
    if (parsedLosses.values.length > 0) ms2Ctx.diagnostic_losses = parsedLosses.values;
    if (trimmedNote) ms2Ctx.note = trimmedNote;
    const ms2ContextPayload = Object.keys(ms2Ctx).length > 0 ? ms2Ctx : undefined;

    const results = await runValidation(false);
    if (!results) return;
    if (results.some(r => !r.ok)) return;
    const targetMap: Record<string, string> = {};
    rules.forEach(r => { targetMap[r.targetName] = r.smirks; });
    onSave(name.trim(), targetMap, description || "Custom reagent", ms2ContextPayload);
    onClose();
  };

  const nErr = valResults?.filter(r => !r.ok).length ?? 0;

  // 每条规则下方的状态/预览区
  const renderStatus = (idx: number) => {
    if (incomplete) return <div style={help}>⏳ 填写完整后会自动校验并显示预览。</div>;
    if (validating && !valResults) return <div style={help}>⏳ 正在校验并生成预览…</div>;
    const vr = valResults?.[idx];
    if (!vr) return <div style={help}>⏳ 稍候将自动校验…</div>;
    if (!vr.ok) return <div style={{ fontSize: '0.78em', color: '#d64545', marginTop: 6, fontFamily: 'monospace' }}>❌ {vr.error}</div>;
    return (
      <div style={{ marginTop: 8 }}>
        <div style={{ fontSize: '0.78em', color: '#177a48', fontWeight: 600 }}>✅ 语法正确
          {vr.example_name ? <span style={{ fontWeight: 400, color: '#5b6b82' }}>（示例分子：{vr.example_name}，左 → 右：反应前 → 反应后）</span> : null}
        </div>
        {vr.tag_placeholder && <div style={{ ...help, color: '#b26a05' }}>规则里仍有 [Tag] 占位符：校验以 [CH3] 代替。保存前请换成真实标签结构。</div>}
        {vr.warn && <div style={{ ...help, color: '#b26a05' }}>⚠ 规则语法正确，但内置的 9 个示例分子（酪胺、乙酸、丙酮、半胱氨酸、乙醇、乙酰胺、甲胺、苯酚、磷酸甲酯）都不会发生这个反应。请检查「反应物」部分是否写对了官能团。</div>}
        {previews[idx]
          ? <div className="rg-preview" style={{ marginTop: 6, background: '#fbfcfe', border: '1px dashed #dfe6ee', borderRadius: 7, padding: 8 }} dangerouslySetInnerHTML={{ __html: previews[idx] }} />
          : (!vr.warn && <div style={help}>（预览图生成中或无法出图）</div>)}
      </div>
    );
  };

  return (
    <div className="modal-overlay">
      <style>{`.rg-preview svg{max-width:100%;height:auto;}`}</style>
      <div className="modal-content" style={{ width: '800px', maxHeight: '90vh', overflowY: 'auto' }}>
        <h2 style={{ marginTop: 0 }}>{initial ? 'Edit Custom Reagent' : 'Add Custom Reagent'}</h2>

        {/* 填写说明 */}
        <div style={{ marginBottom: 14, padding: '10px 14px', background: '#eef6fd', border: '1px solid #d1e9fb', borderRadius: 8 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', cursor: 'pointer' }} onClick={() => setShowGuide(!showGuide)}>
            <b style={{ color: '#2980b9' }}>📖 怎么填？（3 步）</b><span style={{ color: '#2980b9' }}>{showGuide ? '收起 ▲' : '展开 ▼'}</span>
          </div>
          {showGuide && (
            <div style={{ fontSize: '0.82em', lineHeight: 1.7, marginTop: 6, color: '#2c3e50' }}>
              <div>① <b>起名字</b>：给试剂起一个名字（如 <code>3-NPH</code>），会出现在建库页的试剂列表里。</div>
              <div>② <b>选官能团 + 写标签</b>：勾选试剂要反应的官能团；「标签结构」是试剂连上去的那一段分子，用 SMILES 写（看每一项下面的示例）。</div>
              <div>③ <b>看预览</b>：填完会自动校验，并画出一个示例分子反应前后的结构。结构符合预期再点保存。</div>
              <div style={{ marginTop: 4 }}>不会写标签？先点下面的 <b>载入示例</b>，照着改。需要更灵活的反应，请切到 <b>手动模式</b> 直接写 SMIRKS。</div>
              <div style={{ marginTop: 4, color: '#6b7a90' }}>说明：质量位移由程序在建库时按反应产物自动计算，无需手动填写。</div>
            </div>
          )}
        </div>

        {/* 名称与描述 */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: '16px', marginBottom: '16px' }}>
          <div className="form-group">
            <label style={{ fontWeight: 'bold' }}>Reagent Name（试剂名）</label>
            <input type="text" value={name} onChange={e => setName(e.target.value)} style={{ width: '100%', padding: '8px' }} placeholder="例如：3-NPH" />
            <div style={help}>建议用字母、数字、连字符。</div>
          </div>
          <div className="form-group">
            <label style={{ fontWeight: 'bold' }}>Description（说明，可选）</label>
            <input type="text" value={description} onChange={e => setDescription(e.target.value)} style={{ width: '100%', padding: '8px' }} placeholder="例如：羰基/羧基衍生化，提高正离子模式灵敏度" />
          </div>
        </div>

        {/* 模式切换 + 示例 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
          <button style={tabBtn(mode === 'wizard')} onClick={() => setMode('wizard')}>🧭 向导模式（推荐）</button>
          <button style={tabBtn(mode === 'manual')} onClick={switchToManual}>✍️ 手动模式（高级：直接写 SMIRKS）</button>
          <span style={{ flex: 1 }} />
          <span style={{ fontSize: '0.8em', color: '#6b7a90' }}>载入示例：</span>
          {EXAMPLES.map((ex, i) => (
            <button key={i} className="button-secondary" style={{ padding: '4px 10px', fontSize: '0.8em' }} onClick={() => loadExample(i)}>{ex.name.replace('-example', '')}</button>
          ))}
        </div>

        {mode === 'wizard' ? (
          <div style={box}>
            <h4 style={{ margin: '0 0 8px 0' }}>第 1 步：选择试剂要反应的官能团</h4>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
              {FGS.map(fg => {
                const on = wizRows.some(r => r.fg === fg.key);
                return (
                  <label key={fg.key} title={fg.desc} style={{ cursor: 'pointer', padding: '5px 10px', borderRadius: 16, fontSize: '0.82em',
                    border: `1px solid ${on ? '#3498db' : '#cfd8e3'}`, background: on ? '#e8f4fd' : 'white' }}>
                    <input type="checkbox" checked={on} onChange={() => toggleFg(fg.key)} style={{ marginRight: 5 }} />{fg.label}
                  </label>);
              })}
            </div>
            {wizRows.length === 0 && <div style={help}>勾选一个或多个官能团。把鼠标放在名称上可看说明。</div>}
            {wizRows.length > 0 && <h4 style={{ margin: '4px 0 8px 0' }}>第 2 步：填写标签结构（SMILES）</h4>}
            {wizRows.map(row => {
              const fg = FGS.find(f => f.key === row.fg)!;
              const idx = wizRows.findIndex(r => r.fg === row.fg);
              return (
                <div key={row.fg} style={{ marginBottom: 12, padding: 12, background: 'white', border: '1px solid #ddd', borderRadius: 6 }}>
                  <div style={{ fontWeight: 700 }}>{fg.label} <span style={{ fontWeight: 400, color: '#6b7a90', fontSize: '0.85em' }}>— {fg.desc}</span></div>
                  <input type="text" value={row.tag} onChange={e => setTag(row.fg, e.target.value)}
                    style={{ width: '100%', padding: '7px', marginTop: 6, fontFamily: 'monospace', fontSize: '0.85em' }}
                    placeholder={`例如：${fg.tagExample}`} />
                  <div style={help}>
                    {fg.tagHint}。
                    <span style={{ color: '#2980b9', cursor: 'pointer', marginLeft: 6 }} onClick={() => setTag(row.fg, fg.tagExample)}>填入示例</span>
                    {wizRows.length > 1 && row.tag.trim() && <span style={{ color: '#2980b9', cursor: 'pointer', marginLeft: 10 }} onClick={() => applyTagToAll(row.tag)}>应用到所有已选官能团</span>}
                  </div>
                  <div style={{ ...help, fontFamily: 'monospace' }}>自动生成的 SMIRKS：{wizardRules[idx]?.smirks}</div>
                  {renderStatus(idx)}
                </div>);
            })}
          </div>
        ) : (
          <div style={box}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '6px' }}>
              <h4 style={{ margin: 0 }}>手动规则（SMIRKS）</h4>
              <button className="button-secondary" style={{ padding: '4px 10px', fontSize: '0.8em' }} onClick={addRule}>+ 添加一条规则</button>
            </div>
            <div style={{ ...help, marginBottom: 10 }}>
              格式：<code>反应物 &gt;&gt; 产物</code>。方括号里的 <code>:1 :2</code> 是原子编号，前后编号相同的原子视为同一个原子。
              <code>[Tag]</code> 是试剂标签的占位符，保存前请换成真实结构。选「Load Template」可载入写法。
            </div>
            {manualRules.map((rule, idx) => (
              <div key={idx} style={{ marginBottom: 15, padding: 15, border: `1px solid ${valResults?.[idx] && !valResults[idx].ok ? '#f3c9c9' : '#ddd'}`, borderRadius: 6, backgroundColor: 'white' }}>
                <div style={{ display: 'flex', gap: 10, marginBottom: 10, alignItems: 'flex-end' }}>
                  <div style={{ flex: 1 }}>
                    <label style={{ fontSize: '0.8em', fontWeight: 'bold' }}>Target Name（目标名称）</label>
                    <input type="text" value={rule.targetName} onChange={e => updateRule(idx, 'targetName', e.target.value)} style={{ width: '100%', padding: 6 }} placeholder="例如：Carboxyl" />
                  </div>
                  <div style={{ flex: 1 }}>
                    <label style={{ fontSize: '0.8em', fontWeight: 'bold' }}>Load Template（载入模板）</label>
                    <select style={{ width: '100%', padding: 6 }} value="" onChange={(e) => applyTemplate(idx, e.target.value)}>
                      <option value="">-- 选择模板 --</option>
                      {Object.keys(TEMPLATES).map(k => <option key={k} value={k}>{k}</option>)}
                    </select>
                  </div>
                  {manualRules.length > 1 && (
                    <button onClick={() => removeRule(idx)} style={{ padding: 6, color: 'red', border: 'none', background: 'none', cursor: 'pointer' }}>🗑️</button>
                  )}
                </div>
                <label style={{ fontSize: '0.8em', fontWeight: 'bold' }}>SMIRKS Rule</label>
                <textarea value={rule.smirks} onChange={e => updateRule(idx, 'smirks', e.target.value)}
                  style={{ width: '100%', padding: 8, fontFamily: 'monospace', fontSize: '0.85em' }} rows={2}
                  placeholder="例如：[CX3:1](=[O:2])[OH]>>[C:1](=[O:2])[NH][NH]c1cccc(c1)[N+](=O)[O-]" />
                {renderStatus(idx)}
              </div>
            ))}
            <div style={{ marginTop: 8, padding: 10, backgroundColor: '#e8f4fd', borderRadius: 6, border: '1px solid #d1e9fb' }}>
              <div style={{ fontSize: '0.8em', fontWeight: 700, color: '#2980b9', marginBottom: 4 }}>🧪 常见官能团 SMARTS 速查</div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, fontSize: '0.75em', fontFamily: 'monospace' }}>
                <div>• Thiol: <code style={{ color: '#c0392b' }}>[S:1][H]</code></div>
                <div>• Alcohol OH: <code style={{ color: '#c0392b' }}>[O:1][H][C]</code></div>
                <div>• Amide: <code style={{ color: '#c0392b' }}>[N:1][C](=O)</code></div>
                <div>• Sulfate: <code style={{ color: '#c0392b' }}>[O:1]S(=O)(=O)O</code></div>
                <div>• Imine: <code style={{ color: '#c0392b' }}>[N:1]=[C]</code></div>
                <div>• Guanidino: <code style={{ color: '#c0392b' }}>[N:1]C(=N)N</code></div>
              </div>
            </div>
            <div style={{ marginTop: 14, borderTop: '1px solid #eee', paddingTop: 12 }}>
              <label style={{ display: 'block', fontWeight: 'bold', marginBottom: 5 }}>批量导入规则（TXT/CSV/JSON）</label>
              <input type="file" accept=".json,.txt,.csv" onChange={handleFileUpload} />
              <p style={{ fontSize: '0.72em', color: '#666', marginTop: 5 }}>TXT 格式：每行 <code>目标名称:SMIRKS</code></p>
            </div>
          </div>
        )}

        {/* MS2Agent 质谱上下文先验（可选，折叠面板） */}
        <div style={{ marginTop: 14, padding: '10px 14px', background: '#f7f9fc', border: '1px solid #dce5f0', borderRadius: 8 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer' }} onClick={() => setShowMs2Ctx(!showMs2Ctx)}>
            <b style={{ color: '#2c3e50', fontSize: '0.88em' }}>🧪 MS2Agent 质谱上下文先验（可选，不填将自动生成通用上下文）</b>
            <span style={{ color: '#2980b9', fontSize: '0.82em', fontWeight: 600 }}>{showMs2Ctx ? '收起 ▲' : '展开 ▼'}</span>
          </div>
          {showMs2Ctx && (
            <div style={{ marginTop: 12 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontSize: '0.84em', fontWeight: 600, color: '#2c3e50', marginBottom: 10 }}>
                <input type="checkbox" checked={permanentCharge} onChange={e => setPermanentCharge(e.target.checked)} />
                衍生化标签自带永久电荷（如吡啶鎓/季铵盐，候选质量直接对应母离子 m/z，无需 ±H+）
              </label>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10, marginBottom: 10 }}>
                <div>
                  <label style={{ display: 'block', fontSize: '0.78em', fontWeight: 'bold', marginBottom: 4 }}>Expected Ion Forms</label>
                  <input type="text" value={ionFormsText} onChange={e => setIonFormsText(e.target.value)}
                    style={{ width: '100%', padding: 6, fontSize: '0.82em' }} placeholder="[M+H]+ 或 [M-H]-" />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: '0.78em', fontWeight: 'bold', marginBottom: 4 }}>Diagnostic Reporter Ions (m/z)</label>
                  <input type="text" value={diagIonsText} onChange={e => setDiagIonsText(e.target.value)}
                    style={{ width: '100%', padding: 6, fontSize: '0.82em', fontFamily: 'monospace' }} placeholder="72.0808, 89.1073, 131.0637" />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: '0.78em', fontWeight: 'bold', marginBottom: 4 }}>Diagnostic Neutral Losses (Da)</label>
                  <input type="text" value={diagLossesText} onChange={e => setDiagLossesText(e.target.value)}
                    style={{ width: '100%', padding: 6, fontSize: '0.82em', fontFamily: 'monospace' }} placeholder="45.0578" />
                </div>
              </div>

              <div>
                <label style={{ display: 'block', fontSize: '0.78em', fontWeight: 'bold', marginBottom: 4 }}>Fragmentation Mechanism Note（化学裂解机理提示，可选）</label>
                <textarea value={ms2Note} onChange={e => setMs2Note(e.target.value)} rows={3}
                  style={{ width: '100%', padding: 7, fontSize: '0.82em', lineHeight: 1.5 }}
                  placeholder="例如：该试剂生成稳定酰胺/硫脲标签，MS/MS 下常见标签报告离子 m/z xxx 或末端胺中性丢失 Δ45.0578 Da..." />
              </div>

              <div style={help}>
                提示：全部留空亦可正常运行——鉴定时引擎会依据试剂名称、目标官能团、候选加合型与离子模式自动合成通用衍生化上下文，不会混入其他试剂先验。
              </div>
            </div>
          )}
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 10, marginTop: 22 }}>
          <span style={{ flex: 1, fontSize: '0.8em', color: '#6b7a90' }}>
            {validating ? '⏳ 校验中…' : (valResults ? (nErr > 0 ? `❌ ${nErr} 条规则有错误` : '✅ 全部规则通过校验') : '')}
          </span>
          <button className="button-secondary" onClick={onClose}>Cancel</button>
          <button className="button-primary" style={{ backgroundColor: nErr > 0 ? '#bdc3c7' : '#27ae60', cursor: nErr > 0 ? 'not-allowed' : 'pointer' }} onClick={handleConfirm} disabled={validating}>
            {nErr > 0 ? `Save & Register (${nErr} error${nErr > 1 ? 's' : ''})` : 'Save & Register Reagent'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default ReagentModal;

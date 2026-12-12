import { useState, useEffect, useMemo, useRef } from "react";
import { invoke } from "@tauri-apps/api/core";
import { engineInvoke } from "./engine";
import { open, save } from "@tauri-apps/plugin-dialog";
import { listen } from "@tauri-apps/api/event";
import "./styles/workstation.css";
import ReagentModal, { type ReagentMs2Context } from "./components/ReagentModal";
import ProjectModal, { type ProjectFormPayload } from "./components/ProjectModal";
import SpectrumPlot from "./components/SpectrumPlot";
import { getDisplayedFinalRank, sortCandidates, type CandidateSortMode } from "./candidateSorting";

function App() {
  // --- Navigation ---
  const [activeTab, setActiveTab] = useState<"projects" | "workspace" | "results" | "identi">("projects");

  // --- States for Library Generation ---
  const [status, setStatus] = useState("Initializing Engine...");
  const [dbPath, setDbPath] = useState("");
  const [dbSource, setDbSource] = useState<"builtin" | "custom">("builtin");
  const [availableDbs, setAvailableDbs] = useState<any[]>([{ name: "HMDB", count: 0 }]);
  const [selectedBuiltinDb, setSelectedBuiltinDb] = useState<string>("HMDB");
  const [builtinDbCount, setBuiltinDbCount] = useState<number>(0);
  const [customDbCount, setCustomDbCount] = useState<number>(0);
  const [maxIters, setMaxIters] = useState(1);
  const [outputLibName, setOutputLibName] = useState("HMDB");
  const [outputLibDirty, setOutputLibDirty] = useState(false);
  const [reagents, setReagents] = useState<any[]>([]);
  const [selectedReagents, setSelectedReagents] = useState<string[]>([]);
  const [selectedSubTargets, setSelectedSubTargets] = useState<Record<string, string[]>>({});
  const [showModal, setShowModal] = useState(false);
  const [loading, setLoading] = useState(false);
  
  // Progress State
  const [progress, setProgress] = useState(0);
  const [showProgress, setShowProgress] = useState(false);
  const [progressLabel, setProgressLabel] = useState("Processing Library...");
  const [progressDetail, setProgressDetail] = useState("");
  const [hasImportedInSession, setHasImportedInSession] = useState(false);

  // States for Results Hub (server-side pagination for 100k+ libraries)
  const [resultsList, setResultsList] = useState<any[]>([]);
  const [resultsPage, setResultsPage] = useState(0);
  const rowsPerPage = 50;
  const [selectedResultId, setSelectedResultId] = useState<number | null>(null);
  const [selectedResultSvg, setSelectedResultSvg] = useState<string | null>(null);
  const [fullRunResultCount, setFullRunResultCount] = useState<number | null>(null);
  const [rhTotalFiltered, setRhTotalFiltered] = useState(0);
  const [rhTotalDerivatives, setRhTotalDerivatives] = useState(0);
  const [rhTotalParents, setRhTotalParents] = useState(0);
  const [rhLevelCounts, setRhLevelCounts] = useState<Record<string, number>>({});
  const [rhDbName, setRhDbName] = useState("HMDB.db");
  const [rhMeta, setRhMeta] = useState<any>({});

  // States for Multi-Project Management (Project -> Multiple Independent Runs)
  const [projectsList, setProjectsList] = useState<any[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [selectedProjectDetail, setSelectedProjectDetail] = useState<any | null>(null);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [activeProjectName, setActiveProjectName] = useState<string>("");
  const [activeProjectDetail, setActiveProjectDetail] = useState<any | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [activeRunName, setActiveRunName] = useState<string>("");
  const [nextRunName, setNextRunName] = useState<string>("");
  const [showProjectModal, setShowProjectModal] = useState(false);
  const [projectModalMode, setProjectModalMode] = useState<"create" | "edit">("create");
  const [editingProject, setEditingProject] = useState<any | null>(null);

  // --- States for Identification Hub ---
  const [identiPeakPath, setIdentiPeakPath] = useState("");
  const [identiMgfPath, setIdentiMgfPath] = useState("");
  const [identiColumns, setIdentiColumns] = useState<string[]>([]);
  const [identiMapping, setIdentiMapping] = useState({ mz: "", rt: "", intensity: "" });
  const [identiResults, setIdentiResults] = useState<any[]>([]);
  const [identiSessionSavedAt, setIdentiSessionSavedAt] = useState("");
  const [selectedPeakIdx, setSelectedPeakIdx] = useState<number | null>(null);
  const [selectedCandidateUid, setSelectedCandidateUid] = useState<string | null>(null);
  const [currentCandidates, setCurrentCandidates] = useState<any[]>([]);
  const [candidateSortMode, setCandidateSortMode] = useState<CandidateSortMode>("final");
  const [expMs2Peaks, setExpMs2Peaks] = useState<any[]>([]);
  const [selectedIdentiSvg, setSelectedIdentiSvg] = useState<string | null>(null);
  const [ionMode, setIonMode] = useState<"pos" | "neg">("pos");
  const [ppmTol, setPpmTol] = useState(15);
  const [ms2Tol, setMs2Tol] = useState(20);
  const [identiDbMode, setIdentiDbMode] = useState<"original" | "deriv" | "hybrid">("hybrid");
  const [ms2Method, setMs2Method] = useState<"ms1" | "matcher" | "ms2agent">("ms2agent");
  // 骨架护栏默认关：58 组对照实测关护栏终排 R@1 62.1% vs 开 51.7%（评估最优口径）
  const [scaffoldGuard, setScaffoldGuard] = useState(false);

  // --- P1/P2：峰级谱图 / 右栏深详情（L1/L2 开关切换 + 共用结构映射） ---
  const [specView, setSpecView] = useState<"exp" | "mirror">("exp");
  const [detailView, setDetailView] = useState<"auto" | "l1" | "l2">("auto");
  const [theoFrags, setTheoFrags] = useState<any[]>([]);
  const [selectedCand, setSelectedCand] = useState<any | null>(null);
  const [layer2Analysis, setLayer2Analysis] = useState<any | null>(null);
  const [selectedL2Peak, setSelectedL2Peak] = useState<any | null>(null);
  const [selectedL2SolIdx, setSelectedL2SolIdx] = useState<number>(0);
  const [l2Svg, setL2Svg] = useState<string | null>(null);
  const [mappingOrigin, setMappingOrigin] = useState<{ source: "l1" | "l2" | "spectrum"; signal?: string; claim?: string; audit?: any } | null>(null);
  // --- P1：Results Hub 统计/筛选 ---
  const [rhSearch, setRhSearch] = useState("");
  const [rhLevel, setRhLevel] = useState<"all" | number>("all");
  // --- P3：试剂编辑 ---
  const [editingReagent, setEditingReagent] = useState<any | null>(null);
  // --- 碎片↔结构高亮联动 ---
  // fragSel: 点击锁定的碎片；fragHover: 悬停预览（优先显示锁定项）
  const [fragSel, setFragSel] = useState<{ key: string; kind: string; label: string; mz?: number } | null>(null);
  const [fragHover, setFragHover] = useState<{ key: string; kind: string; label: string; mz?: number } | null>(null);
  const [fragHlSvg, setFragHlSvg] = useState<string | null>(null);
  const [fragHlMeta, setFragHlMeta] = useState<{
    n_atoms: number; method: string; note: string;
    dual?: boolean; n_keep?: number; n_lost?: number; n_tag?: number; n_parent?: number;
    n_parent_keep?: number; tag_as_keep?: boolean; tag_blue?: boolean;
    tag_mass?: number | null; parent_keep_mass?: number | null;
    precursor_mass?: number;
  } | null>(null);
  // 图例聚焦：null=双色全显；'keep'/'lost' 只看一端（点图例切换）
  const [fragFocus, setFragFocus] = useState<"keep" | "lost" | null>(null);
  const activeFrag = fragSel || fragHover;
  const currentSortedCandidates = useMemo(
    () => sortCandidates(currentCandidates, candidateSortMode, ms2Method),
    [currentCandidates, candidateSortMode, ms2Method]
  );
  const hasRerankFallback = currentCandidates.some(candidate => candidate.rerank_status === "fallback");

  // 高亮请求：activeFrag / 候选变化时向引擎取高亮 SVG（带竞态守卫）
  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      if (!selectedCand || !activeFrag) { setFragHlSvg(null); setFragHlMeta(null); return; }
      try {
        const res: string = await engineInvoke(JSON.stringify({
          command: "get_fragment_highlight",
          params: { smiles: selectedCand.smiles, kind: activeFrag.kind, label: activeFrag.label, mz: activeFrag.mz }
        }));
        const d = JSON.parse(res);
        // 校验高亮响应字段，避免不完整的引擎响应写入状态。
        const valid = d.status === "success"
          && typeof d.svg === "string" && d.svg.length > 0
          && typeof d.n_atoms === "number"
          // 引擎回带的命令名/请求键必须与本次请求一致（防响应错位）
          && d.command === "get_fragment_highlight"
          && d.req_kind === activeFrag.kind
          && (d.req_mz == null || activeFrag.mz == null
              || Math.abs(Number(d.req_mz) - Number(activeFrag.mz)) < 1e-6);
        if (!cancelled && valid) {
          setFragHlSvg(d.svg);
          setFragHlMeta({
            n_atoms: d.n_atoms, method: d.method, note: d.note,
            dual: !!d.dual, n_keep: d.n_keep, n_lost: d.n_lost,
            n_tag: d.n_tag, n_parent: d.n_parent,
            n_parent_keep: d.n_parent_keep, tag_as_keep: !!d.tag_as_keep,
            tag_blue: !!d.tag_blue,
            tag_mass: d.tag_mass, parent_keep_mass: d.parent_keep_mass,
            precursor_mass: d.precursor_mass,
          });
        } else if (!cancelled && d.status === "success") {
          console.warn("fragment highlight: 收到非高亮响应，已丢弃", d.command ?? "(no command field)");
        }
      } catch (e) { console.error("fragment highlight:", e); }
    };
    run();
    return () => { cancelled = true; };
  }, [activeFrag?.key, selectedCand?.smiles]);

  // Layer 2：选中诊断峰或切换多解候选项时渲染含红键断裂高亮的 2D 结构图
  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      const sols = selectedL2Peak?.solutions;
      if (!selectedL2Peak || !Array.isArray(sols) || sols.length === 0) {
        setL2Svg(null);
        return;
      }
      const sol = sols[selectedL2SolIdx] || sols[0];
      const key = `${selectedL2Peak.peak_id}:${selectedL2SolIdx}:${sol.fragment_formula}`;
      try {
        const res: string = await engineInvoke(JSON.stringify({
          command: "render_fragment_solution",
          params: { solution: sol, size: [560, 320], solution_key: key }
        }));
        const d = JSON.parse(res);
        if (!cancelled && d.status === "success" && d.command === "render_fragment_solution" && d.solution_key === key) {
          setL2Svg(d.svg || null);
        }
      } catch (e) { console.error("render_fragment_solution:", e); }
    };
    run();
    return () => { cancelled = true; };
  }, [selectedL2Peak?.peak_id, selectedL2SolIdx, selectedCand?.smiles]);

  const selectL2Peak = (peak: any, origin: { source: "l1" | "l2" | "spectrum"; signal?: string; claim?: string; audit?: any } = { source: "l2" }) => {
    const deselect = selectedL2Peak?.peak_id === peak?.peak_id && mappingOrigin?.source === origin.source;
    setSelectedL2Peak(deselect ? null : peak);
    setMappingOrigin(deselect ? null : origin);
    setSelectedL2SolIdx(0);
    setFragSel(null);
    setFragHover(null);
  };

  const jumpToL2ByMz = (
    targetMz: number | null | undefined,
    origin: { source: "l1" | "l2" | "spectrum"; signal?: string; claim?: string; audit?: any }
  ) => {
    setFragSel(null);
    setFragHover(null);
    setSelectedL2SolIdx(0);
    const diag: any[] = layer2Analysis?.diagnostic_peaks || [];
    let best: any = null;
    let bestDiff = Infinity;
    if (targetMz != null && diag.length > 0) {
      for (const pk of diag) {
        const diff = Math.abs(Number(pk.mz) - targetMz);
        if (diff < bestDiff) { bestDiff = diff; best = pk; }
      }
    }
    if (best && bestDiff <= 0.02) {
      setSelectedL2Peak(best);
    } else {
      setSelectedL2Peak(null);
    }
    setMappingOrigin(origin);
    return !!(best && bestDiff <= 0.02);
  };

  const toggleFrag = (f: { key: string; kind: string; label: string; mz?: number }) => {
    setSelectedL2Peak(null);
    setMappingOrigin(null);
    setFragSel(prev => prev?.key === f.key ? null : f);
    setFragFocus(null);   // 换碎片时复位图例聚焦
  };

  const restoreLastIdentification = async () => {
    try {
      const res: string = await engineInvoke(JSON.stringify({ command: "load_identification" }));
      const response = JSON.parse(res);
      const session = response.session;
      if (response.status !== "success" || !session?.data?.length) return;
      const p = session.parameters || {};
      setIdentiPeakPath(p.peak_table || "");
      setIdentiMgfPath(p.mgf_path || "");
      setIdentiColumns(Array.isArray(p.peak_columns) ? p.peak_columns : []);
      setIdentiMapping({
        mz: p.mapping?.mz || "", rt: p.mapping?.rt || "", intensity: p.mapping?.intensity || ""
      });
      setIdentiDbMode(p.db_mode || "hybrid");
      setIonMode(p.mode === "neg" ? "neg" : "pos");
      setPpmTol(Number(p.ppm_tol) || 15);
      setMs2Tol(Number(p.ms2_tol) || 20);
      setMs2Method(p.ms2_method === "ms1" || p.ms2_method === "matcher" || p.ms2_method === "ms2agent" ? p.ms2_method : "ms2agent");
      setScaffoldGuard(!(p.ms2agent_options?.no_scaffold_guard ?? true));
      setIdentiResults(session.data);
      setIdentiSessionSavedAt(session.saved_at || "");
      setActiveProjectName(p.project_name || "");
      setCurrentCandidates([]);
      setSelectedPeakIdx(null);
      setSelectedCandidateUid(null);
      setSelectedCand(null);
      setCandidateSortMode("final");

      const database = String(p.database || "").replace(/\.db$/, "");
      if (database) {
        setDbSource(database === "UserImport" ? "custom" : "builtin");
        setSelectedBuiltinDb(database);
        try {
          await engineInvoke(JSON.stringify({ command: "select_database", params: { name: database } }));
        } catch (e) { console.warn("saved database selection:", e); }
      }
      setStatus(`Restored saved identification: ${session.data.length} peaks · no rerun needed.`);
    } catch (e) { console.warn("restore identification:", e); }
  };

  // --- Initialization ---
  // Guard against React StrictMode double-mount: start_engine must run only once,
  // otherwise the second mount's refreshConfig races with the first engine handshake.
  const engineBootRef = useRef(false);
  useEffect(() => {
    if (!engineBootRef.current) {
      engineBootRef.current = true;
      invoke("start_engine")
        .then(async () => {
          setStatus("Ready");
          await refreshConfig();
          const projs = await refreshProjects();
          if (Array.isArray(projs) && projs.length > 0) {
            setActiveTab("projects");
            setSelectedProjectId(projs[0].id);
            await fetchProjectDetail(projs[0].id, true);
          } else {
            setActiveTab("workspace");
          }
          await restoreLastIdentification();
        })
        .catch(e => setStatus("Engine Error: " + e));
    }

    const unlisten = listen("engine-progress", (event: any) => {
      try {
        const data = JSON.parse(event.payload);
        if (data.percent !== undefined) setProgress(data.percent);
        if (data.current !== undefined && data.total !== undefined) setProgressDetail(`${data.current} / ${data.total}`);
      } catch (e) { console.error("Progress error", e); }
    });

    return () => { unlisten.then(f => f()); };
  }, []);

  const refreshConfig = async () => {
    try {
      const res: string = await engineInvoke(JSON.stringify({ command: "get_preset_rules" }));
      const data = JSON.parse(res);
      if (data.status === "success" && data.data && Array.isArray(data.data.reagents)) {
        setReagents(data.data.reagents);
        const sub: Record<string, string[]> = { ...selectedSubTargets };
        data.data.reagents.forEach((r: any) => {
          if (!sub[r.name]) {
            sub[r.name] = r.targets || [];
          }
        });
        setSelectedSubTargets(sub);
      }

      const dbListStr: string = await engineInvoke(JSON.stringify({ command: "list_databases" }));
      const dbListData = JSON.parse(dbListStr);
      if (dbListData.status === "success") {
        setAvailableDbs(dbListData.databases);
        const hmdb = dbListData.databases.find((d: any) => d.name === "HMDB");
        if (hmdb) setBuiltinDbCount(hmdb.count);
        const userImport = dbListData.databases.find((d: any) => d.name === "UserImport");
        if (userImport) setCustomDbCount(userImport.count);

        const targetName = dbSource === 'custom' ? "UserImport" : selectedBuiltinDb;
        if (!dbListData.databases.some((d: any) => d.name === targetName) && dbListData.databases.length > 0) {
           const fallback = dbListData.databases.find((d: any) => d.name === "HMDB") || dbListData.databases[0];
           setSelectedBuiltinDb(fallback.name);
           await engineInvoke(JSON.stringify({ command: "select_database", params: { name: fallback.name } }));
        }
      }
      setStatus("Workspace Ready.");
    } catch (e) { setStatus("Error: " + e); }
  };

  const refreshProjects = async () => {
    try {
      const resStr: string = await engineInvoke(JSON.stringify({ command: "list_projects" }));
      const data = JSON.parse(resStr);
      if (data.status === "success" && Array.isArray(data.projects)) {
        setProjectsList(data.projects);
        return data.projects;
      }
    } catch (e) { console.warn("list_projects:", e); }
    return [];
  };

  // 方案 A：自动建议输出库名（基础库_试剂_L阶数），用户未手动修改时自动跟随
  useEffect(() => {
    if (outputLibDirty) return;
    const base = dbSource === 'custom' ? 'UserImport' : selectedBuiltinDb.replace(/_(?:FMP-10|3-NPH|Dansylation|DMEDA|DMED).*$/i, '');
    if (selectedReagents.length === 0) {
      setOutputLibName(base);
    } else {
      const safeReagents = selectedReagents.map(r => r.replace(/[^A-Za-z0-9_-]+/g, '-')).join('_');
      setOutputLibName(`${base}_${safeReagents}_L${maxIters}`);
    }
  }, [dbSource, selectedBuiltinDb, selectedReagents, maxIters, outputLibDirty]);

  // Results Hub 服务端分页同步
  useEffect(() => {
    if (activeTab === "results") {
      fetchFullResults(resultsPage, rhSearch, rhLevel);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, resultsPage, rhSearch, rhLevel]);

  const handleBrowse = async () => {
    const file = await open({ filters: [{ name: 'Metabolites', extensions: ['csv'] }] });
    if (file && typeof file === 'string') setDbPath(file);
  };

  const handleBrowseIdentiPeak = async () => {
    try {
      const selected = await open({ filters: [{ name: 'CSV', extensions: ['csv'] }] });
      if (selected && typeof selected === 'string') {
        setIdentiPeakPath(selected);
        const res: string = await engineInvoke(JSON.stringify({ command: "get_csv_columns", params: { path: selected } }));
        const data = JSON.parse(res);
        if (data.status !== "success") throw new Error(data.message || "Could not read the CSV header.");
        if (!Array.isArray(data.columns) || !data.columns.every((column: unknown) => typeof column === "string")) {
          throw new Error("The engine returned an invalid CSV column response.");
        }
        setIdentiColumns(data.columns);
        const mapping = { mz: "", rt: "", intensity: "" };
        data.columns.forEach((c: string) => {
          const l = c.toLowerCase();
          if (['mz', 'mass', 'precursor'].includes(l)) mapping.mz = c;
          if (['rt', 'time', 'retention'].includes(l)) mapping.rt = c;
          if (['intensity', 'int', 'height'].includes(l)) mapping.intensity = c;
        });
        setIdentiMapping(mapping);
        setStatus("Peak table loaded.");
      }
    } catch (e) {
      setIdentiColumns([]);
      setIdentiMapping({ mz: "", rt: "", intensity: "" });
      const message = e instanceof Error ? e.message : String(e);
      setStatus("Peak table error: " + message);
      alert("Could not load the peak table: " + message);
    }
  };

  const handleBrowseIdentiMgf = async () => {
    const selected = await open({ filters: [{ name: 'MGF', extensions: ['mgf'] }] });
    if (selected && typeof selected === 'string') setIdentiMgfPath(selected);
  };

  const handlePeakClick = (idx: number) => {
    console.log('handlePeakClick called with idx:', idx);
    console.log('identiResults length:', identiResults.length);
    console.log('identiResults[idx]:', identiResults[idx]);
    setSelectedPeakIdx(idx);
    setSelectedCandidateUid(null);
    setCandidateSortMode("final");
    setExpMs2Peaks([]);
    setSelectedIdentiSvg(null);
    setSelectedCand(null); setTheoFrags([]); setSpecView("exp");
    setLayer2Analysis(null); setSelectedL2Peak(null); setSelectedL2SolIdx(0); setL2Svg(null); setMappingOrigin(null);
    setFragSel(null); setFragHover(null);

    const candidates = identiResults[idx]?.candidates || [];
    console.log('candidates:', candidates.length, candidates[0]?.name);
    setCurrentCandidates(candidates);
  };

  // ★ 竞态守卫：快速切换候选时，旧响应不得覆盖新候选的图/碎片表。
  const candReqRef = useRef<string | null>(null);
  const handleCandidateClick = async (item: any) => {
    setSelectedCandidateUid(item.candidate_uid);
    setExpMs2Peaks(item.ms2_peaks || []);
    setSelectedIdentiSvg(null);
    setSelectedCand(item);
    setLayer2Analysis(null); setSelectedL2Peak(null); setSelectedL2SolIdx(0); setL2Svg(null); setMappingOrigin(null);
    setFragSel(null); setFragHover(null);
    // 换候选时立刻清空高亮图与元数据，避免旧候选的碎片高亮短暂残留
    // （否则右侧标题会显示不属于当前候选的碎片键）
    setFragHlSvg(null); setFragHlMeta(null); setFragFocus(null);
    const reqKey = item.candidate_uid || `${item.accession || item.name}|${item.smiles}`;
    candReqRef.current = reqKey;
    const stale = () => candReqRef.current !== reqKey;

    try {
      const imgRes: string = await engineInvoke(JSON.stringify({ command: "get_image", params: { parent_smi: item.parent_smiles || item.smiles, product_smi: item.smiles } }));
      if (stale()) return;
      setSelectedIdentiSvg(JSON.parse(imgRes).svg);
    } catch (e) { console.error(e); }

    // Layer 2：全分子断键多解枚举 + 旁瓣折叠 + 理论特征碎片（Mirror 用）
    try {
      const pk = selectedPeakIdx !== null ? identiResults[selectedPeakIdx] : null;
      const peaks = (pk?.candidates?.[0]?.ms2_peaks) || item.ms2_peaks || [];
      const aRes: string = await engineInvoke(JSON.stringify({
        command: "analyze_candidate_fragments",
        params: {
          smiles: item.smiles,
          formula: item.formula || "",
          evidence_items: item.evidence_items || [],
          peaks,
          precursor_mz: pk?.mz_exp,
          tol: ms2Tol,
          max_solutions: 3
        }
      }));
      const ad = JSON.parse(aRes);
      if (ad.status === "success" && ad.command === "analyze_candidate_fragments" && !stale()) {
        setLayer2Analysis(ad);
      }
      const tRes: string = await engineInvoke(JSON.stringify({ command: "get_theoretical_ms2", params: { smiles: item.smiles } }));
      const td = JSON.parse(tRes);
      if (td.status === "success" && !stale()) setTheoFrags(td.fragments || []);
    } catch (e) { console.error(e); }
  };

  const runIdentification = async () => {
    if (!identiPeakPath) return alert("Select a Peak Table CSV first!");
    setLoading(true);
    setProgress(0); setProgressDetail(""); setProgressLabel("Running Identification..."); setShowProgress(true);
    setStatus("Running Identification & Calibration...");
    setSelectedPeakIdx(null);
    setSelectedCandidateUid(null);
    setSelectedIdentiSvg(null);
    setExpMs2Peaks([]);
    try {
      const res: string = await engineInvoke(JSON.stringify({ 
          command: "run_identification", 
          params: { 
            peak_table: identiPeakPath,
            mgf_path: identiMgfPath,
            db_mode: identiDbMode,
            mode: ionMode,
            ppm_tol: ppmTol,
            ms2_tol: ms2Tol,
            mapping: identiMapping,
            ms2_method: ms2Method,
            project_id: activeProjectId || undefined,
            run_name: nextRunName.trim() || undefined,
            ms2agent_options: { no_scaffold_guard: !scaffoldGuard }
          }
        }));
      const data = JSON.parse(res);
      if (data.status === "success") {
        setIdentiResults(data.data);
        setCurrentCandidates([]);
        setSelectedCandidateUid(null);
        setSelectedCand(null);
        setCandidateSortMode("final");
        setIdentiSessionSavedAt(data.session_saved_at || "");
        if (data.project_id) setActiveProjectId(data.project_id);
        if (data.project_name) setActiveProjectName(data.project_name);
        if (data.run_id) setActiveRunId(data.run_id);
        if (data.run_name) setActiveRunName(data.run_name);
        setNextRunName("");
        await refreshProjects();
        if (data.project_id) {
          setSelectedProjectId(data.project_id);
          await fetchProjectDetail(data.project_id, true);
        }
        if (data.session_save_error) {
          console.error("identification session save:", data.session_save_error);
          setStatus("Annotation Complete, but saving results failed: " + data.session_save_error);
        } else {
          setStatus(`Annotation Complete; saved run '${data.run_name || 'latest'}' in project '${data.project_name || 'saved'}'.`);
        }
      } else { alert(data.message); setStatus("Identification Failed."); }
    } catch (e) { alert(e); }
    setLoading(false);
    setTimeout(() => setShowProgress(false), 3000);
  };

  const exportIdentiResults = async (mode: "full" | "top1" = "full") => {
    if (identiResults.length === 0) return;
    try {
      const defaultName = mode === "top1" ? "identification_top1_summary.csv" : "identification_results.csv";
      const filePath = await save({
        filters: [{ name: 'CSV File', extensions: ['csv'] }],
        defaultPath: defaultName
      });
      if (!filePath || typeof filePath !== 'string') return;
      setStatus(`Exporting ${mode === "top1" ? "Top-1 summary" : "full"} CSV...`);
      const resStr: string = await engineInvoke(JSON.stringify({
          command: "export_identification",
          params: { path: filePath, data: identiResults, mode }
        }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        alert(`Results exported successfully to: ${data.path || filePath}`);
        setStatus("Workspace Ready.");
      } else {
        alert("Export error: " + data.message);
        setStatus("Export Failed.");
      }
    } catch (e) {
      alert("Export error: " + e);
    }
  };

  const exportHtmlReports = async (onlyCurrentPeak = false) => {
    if (identiResults.length === 0) return;
    if (onlyCurrentPeak && selectedPeakIdx === null) return alert("请先选择一个峰。");
    try {
      const selectedDir = await open({
        directory: true,
        multiple: false,
        title: 'Select output folder for HTML Identification Reports'
      });
      if (!selectedDir || typeof selectedDir !== 'string') return;
      setStatus("Exporting HTML identification reports...");
      const peakIndices = onlyCurrentPeak && selectedPeakIdx !== null
        ? [identiResults[selectedPeakIdx]?.peak_idx]
        : undefined;
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "export_html_reports",
        params: {
          output_dir: selectedDir,
          data: identiResults,
          mode: ionMode,
          ppm_tol: ppmTol,
          peak_indices: peakIndices,
          project_name: activeProjectName || undefined
        }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        alert(`Exported ${data.count} HTML report(s) + index.html to:\n${data.output_dir}`);
        setStatus("Workspace Ready.");
      } else {
        alert("HTML export error: " + data.message);
        setStatus("HTML Export Failed.");
      }
    } catch (e) {
      alert("HTML export error: " + e);
    }
  };

  const exportProjectBundle = async (projectId?: string, projectName?: string) => {
    if (!projectId && identiResults.length === 0) return;
    try {
      const safeName = (projectName || activeProjectName || 'metaboderiv_project').replace(/[^A-Za-z0-9._-]+/g, '_');
      const filePath = await save({
        filters: [{ name: 'metaboDeriv Project JSON', extensions: ['json'] }],
        defaultPath: `${safeName}.json`
      });
      if (!filePath || typeof filePath !== 'string') return;
      setStatus("Exporting project bundle...");
      const params: any = { path: filePath };
      if (projectId) {
        params.project_id = projectId;
      } else {
        params.data = identiResults;
        params.name = activeProjectName || 'metaboDeriv Project';
        params.parameters = {
          peak_table: identiPeakPath,
          mgf_path: identiMgfPath,
          db_mode: identiDbMode,
          mode: ionMode,
          ppm_tol: ppmTol,
          ms2_tol: ms2Tol,
          mapping: identiMapping,
          ms2_method: ms2Method,
          database: selectedBuiltinDb,
        };
      }
      const resStr: string = await engineInvoke(JSON.stringify({ command: "export_project_bundle", params }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        alert(`Project bundle exported to:\n${data.path}`);
        setStatus("Workspace Ready.");
      } else {
        alert("Export error: " + data.message);
      }
    } catch (e) { alert("Export error: " + e); }
  };

  const fetchProjectDetail = async (projectId: string, alsoActive = false, runId?: string) => {
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "load_project",
        params: { project_id: projectId, run_id: runId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success" && data.project) {
        setSelectedProjectDetail(data.project);
        if (alsoActive) setActiveProjectDetail(data.project);
        return data.project;
      }
    } catch (e) { console.warn("fetchProjectDetail:", e); }
    return null;
  };

  const applyProjectDefaultsToAnnotation = async (proj: any) => {
    const rawLib = String(proj?.default_library || proj?.database || "").replace(/\.db$/i, "");
    if (rawLib) {
      setDbSource(rawLib === "UserImport" ? "custom" : "builtin");
      setSelectedBuiltinDb(rawLib);
      try { await engineInvoke(JSON.stringify({ command: "select_database", params: { name: rawLib } })); } catch {}
    }
    if (proj?.default_mode === "neg" || proj?.default_mode === "pos") {
      setIonMode(proj.default_mode);
    }
  };

  const applyLoadedProject = async (proj: any, switchToIdenti = true) => {
    const p = proj.parameters || {};
    setIdentiPeakPath(p.peak_table || "");
    setIdentiMgfPath(p.mgf_path || "");
    setIdentiColumns(Array.isArray(p.peak_columns) ? p.peak_columns : []);
    setIdentiMapping({ mz: p.mapping?.mz || "", rt: p.mapping?.rt || "", intensity: p.mapping?.intensity || "" });
    setIdentiDbMode(p.db_mode || "hybrid");
    setIonMode(p.mode === "neg" ? "neg" : (proj.default_mode === "neg" ? "neg" : "pos"));
    setPpmTol(Number(p.ppm_tol) || 15);
    setMs2Tol(Number(p.ms2_tol) || 20);
    setMs2Method(p.ms2_method === "ms1" || p.ms2_method === "matcher" || p.ms2_method === "ms2agent" ? p.ms2_method : "ms2agent");
    setScaffoldGuard(!(p.ms2agent_options?.no_scaffold_guard ?? true));
    setIdentiResults(proj.data || []);
    setIdentiSessionSavedAt(proj.saved_at || proj.updated_at || "");
    setActiveProjectId(proj.id || null);
    setActiveProjectName(proj.name || "");
    setActiveProjectDetail(proj);
    setActiveRunId(proj.active_run_id || null);
    setActiveRunName(proj.active_run_name || "");
    setSelectedPeakIdx(null);
    setSelectedCandidateUid(null);
    setSelectedCand(null);
    setCurrentCandidates([]);
    setLayer2Analysis(null);
    setSelectedL2Peak(null);
    setMappingOrigin(null);
    setExpMs2Peaks([]);
    setSelectedIdentiSvg(null);
    const database = String(p.database || proj.default_library || "").replace(/\.db$/, "");
    if (database) {
      setDbSource(database === "UserImport" ? "custom" : "builtin");
      setSelectedBuiltinDb(database);
      try { await engineInvoke(JSON.stringify({ command: "select_database", params: { name: database } })); } catch {}
    }
    if (switchToIdenti) setActiveTab("identi");
    setStatus(`Loaded project '${proj.name}'${proj.active_run_name ? ` / ${proj.active_run_name}` : ''} (${(proj.data || []).length} peaks).`);
  };

  const handleOpenRun = async (projectId: string, runId?: string) => {
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "load_project",
        params: { project_id: projectId, run_id: runId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success" && data.project) {
        setSelectedProjectId(projectId);
        setSelectedProjectDetail(data.project);
        await applyLoadedProject(data.project, true);
      } else {
        alert(data.message || "Failed to load run");
      }
    } catch (e) { alert("Load run error: " + e); }
  };

  const handleStartNewRunInProject = async (proj: any) => {
    setActiveProjectId(proj.id || null);
    setActiveProjectName(proj.name || "");
    setActiveProjectDetail(proj || null);
    setActiveRunId(null);
    setActiveRunName("");
    setNextRunName("");
    setIdentiResults([]);
    setIdentiSessionSavedAt("");
    setCurrentCandidates([]);
    setSelectedPeakIdx(null);
    setSelectedCandidateUid(null);
    setSelectedCand(null);
    setExpMs2Peaks([]);
    setSelectedIdentiSvg(null);
    setLayer2Analysis(null);
    setSelectedL2Peak(null);
    setMappingOrigin(null);
    await applyProjectDefaultsToAnnotation(proj);
    setActiveTab("identi");
    setStatus(`Ready for a new Annotation Run in project '${proj.name}'.`);
  };

  const handleCreateOrUpdateProject = async (payload: ProjectFormPayload) => {
    if (projectModalMode === "edit" && editingProject?.id) {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "update_project",
        params: { project_id: editingProject.id, ...payload }
      }));
      const data = JSON.parse(resStr);
      if (data.status !== "success") throw new Error(data.message || "Update failed");
      await refreshProjects();
      const updated = await fetchProjectDetail(editingProject.id, activeProjectId === editingProject.id);
      if (activeProjectId === editingProject.id && updated) {
        setActiveProjectName(updated.name);
        setActiveProjectDetail(updated);
      }
      setStatus(`Updated project '${payload.name}'.`);
    } else {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "create_project",
        params: payload
      }));
      const data = JSON.parse(resStr);
      if (data.status !== "success" || !data.project) throw new Error(data.message || "Create failed");
      const created = data.project;
      await refreshProjects();
      setSelectedProjectId(created.id);
      setSelectedProjectDetail(created);
      setActiveProjectId(created.id);
      setActiveProjectName(created.name);
      setActiveProjectDetail(created);
      setActiveRunId(null);
      setActiveRunName("");
      await applyProjectDefaultsToAnnotation(created);
      setStatus(`Created project '${created.name}'.`);
    }
  };

  const handleDeleteProject = async (projectId: string, name: string) => {
    if (!confirm(`Delete experimental project '${name}' and all its runs? This cannot be undone.`)) return;
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "delete_project",
        params: { project_id: projectId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        if (activeProjectId === projectId) {
          setActiveProjectId(null); setActiveProjectName(""); setActiveProjectDetail(null);
          setActiveRunId(null); setActiveRunName("");
        }
        const remaining = await refreshProjects();
        if (selectedProjectId === projectId) {
          if (remaining.length > 0) {
            setSelectedProjectId(remaining[0].id);
            await fetchProjectDetail(remaining[0].id);
          } else {
            setSelectedProjectId(null);
            setSelectedProjectDetail(null);
          }
        }
      }
    } catch (e) { alert(e); }
  };

  const handleRenameRun = async (projectId: string, runId: string, currentName: string) => {
    const newName = prompt("Rename annotation run:", currentName);
    if (!newName || !newName.trim() || newName.trim() === currentName) return;
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "rename_run",
        params: { project_id: projectId, run_id: runId, name: newName.trim() }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        if (activeRunId === runId) setActiveRunName(newName.trim());
        await refreshProjects();
        await fetchProjectDetail(projectId, activeProjectId === projectId);
      } else { alert(data.message); }
    } catch (e) { alert(e); }
  };

  const handleDeleteRun = async (projectId: string, runId: string, runName: string) => {
    if (!confirm(`Delete annotation run '${runName}'? This cannot be undone.`)) return;
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "delete_run",
        params: { project_id: projectId, run_id: runId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        if (activeRunId === runId) { setActiveRunId(null); setActiveRunName(""); }
        await refreshProjects();
        await fetchProjectDetail(projectId, activeProjectId === projectId);
      }
    } catch (e) { alert(e); }
  };

  const exportRunBundle = async (projectId: string, runId: string, runName: string) => {
    try {
      const safeName = (runName || 'run').replace(/[^A-Za-z0-9._-]+/g, '_');
      const filePath = await save({
        filters: [{ name: 'metaboDeriv Project JSON', extensions: ['json'] }],
        defaultPath: `${safeName}.json`
      });
      if (!filePath || typeof filePath !== 'string') return;
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "export_project_bundle",
        params: { path: filePath, project_id: projectId, run_id: runId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        alert(`Run bundle exported to:\n${data.path}`);
      } else { alert("Export error: " + data.message); }
    } catch (e) { alert("Export error: " + e); }
  };

  const handleSwitchActiveProjectInAnnotation = async (projectId: string) => {
    if (!projectId) {
      setActiveProjectId(null); setActiveProjectName(""); setActiveProjectDetail(null);
      setActiveRunId(null); setActiveRunName("");
      return;
    }
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "load_project",
        params: { project_id: projectId }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success" && data.project) {
        if ((data.project.runs || []).length > 0) {
          await applyLoadedProject(data.project, false);
        } else {
          await handleStartNewRunInProject(data.project);
        }
      }
    } catch (e) { alert(e); }
  };

  const handleImportProjectBundle = async () => {
    try {
      const selected = await open({ filters: [{ name: 'metaboDeriv Project JSON', extensions: ['json'] }] });
      if (!selected || typeof selected !== 'string') return;
      setStatus("Importing project bundle...");
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "import_project_bundle",
        params: { path: selected }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success" && data.project) {
        await refreshProjects();
        setSelectedProjectId(data.project.id);
        setSelectedProjectDetail(data.project);
        if ((data.project.runs || []).length > 0) {
          await applyLoadedProject(data.project, true);
        } else {
          setActiveTab("projects");
        }
      } else {
        alert(data.message || "Failed to import project");
      }
    } catch (e) { alert("Import error: " + e); }
  };

  const handleDbChange = async (name: string) => {
    setSelectedBuiltinDb(name);
    try {
      await engineInvoke(JSON.stringify({ command: "select_database", params: { name } }));
      const db = availableDbs.find(d => d.name === name);
      if (db) setBuiltinDbCount(db.count);
    } catch (e) { alert(e); }
  };

  const handleSaveCustomReagent = async (
    name: string,
    targetMap: Record<string, string>,
    description: string,
    ms2Context?: ReagentMs2Context
  ) => {
    try {
      await engineInvoke(JSON.stringify({
          command: "add_custom_reagent",
          params: {
            name,
            targets: Object.keys(targetMap),
            rules: targetMap,
            description,
            ...(ms2Context ? { ms2_context: ms2Context } : {}),
          }
        }));
      refreshConfig();
    } catch (e) { alert(e); }
  };

  const handleDeleteCustomReagent = async (e: React.MouseEvent, name: string) => {
    e.stopPropagation();
    if (!confirm(`Are you sure you want to delete custom reagent '${name}'?`)) return;
    try {
      await engineInvoke(JSON.stringify({ command: "delete_custom_reagent", params: { name } }));
      setSelectedReagents(prev => prev.filter(r => r !== name));
      refreshConfig();
    } catch (err) { alert(err); }
  };

  const toggleReagent = (name: string) => {
    setSelectedReagents(prev => prev.includes(name) ? prev.filter(r => r !== name) : [...prev, name]);
  };

  const toggleSubTarget = (reagentName: string, target: string) => {
    setSelectedSubTargets(prev => {
      const current = prev[reagentName] || [];
      const updated = current.includes(target) ? current.filter(t => t !== target) : [...current, target];
      return { ...prev, [reagentName]: updated };
    });
  };

  const fetchFullResults = async (
    pageArg = resultsPage,
    searchArg = rhSearch,
    levelArg: "all" | number = rhLevel
  ) => {
    try {
      const resStr: string = await engineInvoke(JSON.stringify({
        command: "get_results",
        params: {
          page: pageArg,
          page_size: rowsPerPage,
          search: searchArg,
          level: levelArg === "all" ? null : levelArg,
        }
      }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        setResultsList(data.data || []);
        setRhTotalFiltered(data.total_filtered ?? (data.data || []).length);
        setRhTotalDerivatives(data.total_derivatives ?? (data.data || []).length);
        setRhTotalParents(data.total_parents ?? 0);
        setRhLevelCounts(data.level_counts || {});
        if (data.db) setRhDbName(data.db);
        setRhMeta(data.metadata || {});
      }
    } catch (e) { console.error(e); }
  };

  // 竞态守卫：快速切换行时，旧请求的响应不得覆盖新选中行的图。
  const resultRowReqRef = useRef<number | null>(null);
  const handleRowClick = async (item: any) => {
    setSelectedResultId(item.id);
    resultRowReqRef.current = item.id;
    setSelectedResultSvg(null);
    try {
      const imgRes: string = await engineInvoke(JSON.stringify({ command: "get_image", params: { parent_smi: item.parent_smiles, product_smi: item.smiles } }));
      if (resultRowReqRef.current !== item.id) return; // 已被更新的点击取代，丢弃
      setSelectedResultSvg(JSON.parse(imgRes).svg);
    } catch (e) { console.error(e); }
  };

  const [exportFormat, setExportFormat] = useState("CSV");
  const handleExport = async () => {
    try {
      const selectedDir = await open({ directory: true, title: 'Select folder for Library Export' });
      if (!selectedDir || typeof selectedDir !== 'string') return;
      setStatus(`Exporting ${exportFormat}...`);
      const resStr: string = await engineInvoke(JSON.stringify({ command: "export_library", params: { format: exportFormat, target_dir: selectedDir } }));
      const data = JSON.parse(resStr);
      if (data.status === "success") {
        alert(`Library exported (${exportFormat}) to:\n${data.path}`);
      } else {
        alert("Export error: " + (data.message || "Unknown error"));
      }
      setStatus("Workspace Ready.");
    } catch (e) { alert("Export error: " + e); }
  };

  const runPreview = async () => {
    if (dbSource === 'custom' && !dbPath) return alert("Select a CSV file first!");
    if (selectedReagents.length === 0) return alert("Select at least one Reagent first!");
    setLoading(true); setPreviewImages([]); setPreviewPage(0);
    try {
      if (dbSource === 'custom') {
        setStatus("Importing & Cleaning CSV...");
        await engineInvoke(JSON.stringify({ command: "import_db", params: { path: dbPath } }));
        setHasImportedInSession(true); await refreshConfig(); 
      }
      setStatus("Generating Previews...");
      // 只读预览:不写库、不清空已生成的 Full Generation 结果
      const resStr: string = await engineInvoke(JSON.stringify({ command: "preview_reaction", params: { rules: selectedReagents, selected_targets: selectedSubTargets, max_iters: maxIters, limit: 100, max_items: 10 } }));
      const results = JSON.parse(resStr).data || [];
      const imgs = [];
      for (const item of results.slice(0, 10)) {
        const imgRes: string = await engineInvoke(JSON.stringify({ command: "get_image", params: { parent_smi: item.parent_smiles, product_smi: item.smiles } }));
        imgs.push(JSON.parse(imgRes).svg);
      }
      setPreviewImages(imgs); setStatus("Preview Generated.");
    } catch (e) { setStatus("Error: " + e); }
    setLoading(false);
  };

  const runFullWorkflow = async () => {
    if (dbSource === 'custom' && !dbPath) return alert("Select a CSV file first!");
    if (selectedReagents.length === 0) return alert("Select at least one Reagent first!");
    const targetName = outputLibName.trim() || selectedBuiltinDb;
    const targetClean = targetName.replace(/\.db$/i, '');
    // 覆盖保护:检查目标库是否已存在且含有衍生物
    const existingTarget = availableDbs.find(d => d.name === targetClean);
    if (existingTarget && (existingTarget.derivatives_count || 0) > 0) {
      if (!confirm(`目标库「${targetClean}.db」已存在且含 ${existingTarget.derivatives_count.toLocaleString()} 条衍生物。\n继续将覆盖该目标库的衍生物表（原子替换）。是否继续？`)) return;
    } else if (!confirm(`将在独立衍生化库「${targetClean}.db」中生成完整衍生化产物，是否继续？`)) return;

    setLoading(true); setProgress(0); setProgressDetail(""); setProgressLabel(`Generating ${targetClean}.db...`); setShowProgress(true); setResultsList([]);
    try {
      if (dbSource === 'custom') {
        setStatus("Importing & Cleaning CSV...");
        await engineInvoke(JSON.stringify({ command: "import_db", params: { path: dbPath } }));
        setHasImportedInSession(true); await refreshConfig();
      }
      setStatus(`Generating Virtual Library into ${targetClean}.db...`); setProgress(0.1);
      const res: string = await engineInvoke(JSON.stringify({
        command: "run_reaction",
        params: { rules: selectedReagents, selected_targets: selectedSubTargets, max_iters: maxIters, target_db_name: targetClean }
      }));
      const data = JSON.parse(res);
      if (data.status === "success") {
        const finalDb = String(data.current_db || `${targetClean}.db`).replace(/\.db$/, "");
        setSelectedBuiltinDb(finalDb);
        setDbSource('builtin');
        setFullRunResultCount(data.total); setProgress(100); setStatus(`Generation Complete (${finalDb}.db).`);
        await refreshConfig();
        setResultsPage(0);
        await fetchFullResults(0, rhSearch, rhLevel);
        setActiveTab("results");
      } else { setStatus("Error: " + data.message); }
    } catch (e) { setStatus("Error: " + e); }
    setLoading(false); setTimeout(() => setShowProgress(false), 3000);
  };

  const [previewPage, setPreviewPage] = useState(0);
  const [previewImages, setPreviewImages] = useState<string[]>([]);

  return (
    <div className="layout">
      {/* Top Tab Navigation（设计稿 v2.1：替代左侧边栏，释放横向空间） */}
      <nav className="topnav">
        <div className="topnav-logo">metaboDeriv</div>
        <div onClick={() => setActiveTab("workspace")} className={`nav-item ${activeTab === 'workspace' ? 'active' : ''}`}>🧪 Library Builder</div>
        <div onClick={() => { setActiveTab("results"); fetchFullResults(resultsPage, rhSearch, rhLevel); }} className={`nav-item ${activeTab === 'results' ? 'active' : ''}`}>📚 Virtual Library</div>
        <div className="topnav-divider" aria-hidden="true" />
        <div onClick={async () => {
          setActiveTab("projects");
          const list = await refreshProjects();
          if (selectedProjectId) await fetchProjectDetail(selectedProjectId);
          else if (list.length > 0) { setSelectedProjectId(list[0].id); await fetchProjectDetail(list[0].id); }
        }} className={`nav-item ${activeTab === 'projects' ? 'active' : ''}`}>📁 Experimental Projects ({projectsList.length})</div>
        <div onClick={() => setActiveTab("identi")} className={`nav-item ${activeTab === 'identi' ? 'active' : ''}`}>🔍 Annotation</div>
        <div className="topnav-spacer" />
        <div className="topnav-env">Lib: {selectedBuiltinDb} · Project: {activeProjectName || 'None'}{activeRunName ? ` / ${activeRunName}` : ''} · CPU {navigator.hardwareConcurrency}</div>
      </nav>

      <main className="main-content">
        <header style={{display: 'flex', justifyContent: 'space-between', marginBottom: '20px', alignItems: 'center'}}>
          <h1 style={{margin: 0, fontSize: '1.8em'}}>
            {activeTab === "workspace" ? "Library Builder"
              : activeTab === "results" ? "Virtual Library"
              : activeTab === "projects" ? "Experimental Projects"
              : "Metabolite Annotation"}
          </h1>
          {activeTab === "workspace" && (
            <button className="button-primary" onClick={() => { setEditingReagent(null); setShowModal(true); }}>+ Add Custom Reagent</button>
          )}
          {activeTab === "projects" && (
            <div style={{display: 'flex', gap: 8}}>
              <button className="button-secondary" onClick={handleImportProjectBundle}>📥 Import Project (.json)</button>
              <button className="button-primary" onClick={() => { setProjectModalMode("create"); setEditingProject(null); setShowProjectModal(true); }}>+ New Project</button>
            </div>
          )}
        </header>

        {activeTab === "workspace" && (
          <div style={{animation: 'fadeIn 0.3s'}}>
            <section className="card">
              <h3>1. Database Setup</h3>
              <div style={{display: 'flex', flexDirection: 'column', gap: '15px'}}>
                <label className={`radio-label ${dbSource === 'builtin' ? 'checked' : ''}`}>
                  <input type="radio" name="dbSource" checked={dbSource === 'builtin'} onChange={async () => { setDbSource('builtin'); await handleDbChange(selectedBuiltinDb); }} />
                  <div style={{flex: 1}}><strong>🚀 Built-in Database</strong><br/><span style={{fontSize: '0.85em', color: '#666'}}>Load pre-cleaned HMDB or academic libraries.</span></div>
                </label>
                {dbSource === 'builtin' && (
                  <div style={{display: 'flex', alignItems: 'center', gap: '10px', marginLeft: '35px', marginTop: '-5px', flexWrap: 'wrap'}}>
                      <select value={selectedBuiltinDb} onChange={(e) => { setOutputLibDirty(false); handleDbChange(e.target.value); }} style={{padding: '6px 12px', borderRadius: '4px', border: '1px solid #3498db', backgroundColor: 'white'}}>
                         {availableDbs.map(db => (
                           <option key={db.name} value={db.name}>
                             {db.name} ({Number(db.count || 0).toLocaleString()} 母体 · {Number(db.derivatives_count || 0).toLocaleString()} 衍生物{db.reagents?.length ? ` · ${db.reagents.join('+')}` : ''})
                           </option>
                         ))}
                      </select>
                      <span style={{fontSize: '0.85em', color: builtinDbCount > 0 ? '#27ae60' : '#f39c12', fontWeight: '500'}}>
                        {builtinDbCount > 0 ? `✅ Ready: ${builtinDbCount.toLocaleString()} molecules.` : "⏳ Initializing..."}
                      </span>
                  </div>
                )}
                <label className={`radio-label ${dbSource === 'custom' ? 'checked' : ''}`}>
                  <input type="radio" name="dbSource" checked={dbSource === 'custom'} onChange={async () => { setDbSource('custom'); await engineInvoke(JSON.stringify({ command: "select_database", params: { name: "UserImport" } })); }} />
                  <div style={{flex: 1}}><strong>📁 Custom CSV</strong><br/><span style={{fontSize: '0.85em', color: '#666'}}>Import your own peak table.</span></div>
                </label>
                {dbSource === 'custom' && (
                  <div style={{display: 'flex', flexDirection: 'column', gap: '8px', marginLeft: '35px', marginTop: '-5px'}}>
                    <div style={{display: 'flex', gap: '10px'}}><input type="text" value={dbPath} readOnly style={{flex: 1, padding: '8px', border: '1px solid #ddd', borderRadius: '4px'}} /><button className="button-secondary" onClick={handleBrowse}>Browse</button></div>
                    {hasImportedInSession && customDbCount > 0 && <span style={{fontSize: '0.85em', color: '#27ae60', fontWeight: 'bold'}}>✅ Active: {customDbCount.toLocaleString()} molecules imported.</span>}
                  </div>
                )}
              </div>
            </section>

          <section className="card">
            <h3>2. Reaction Configuration</h3>
            <div style={{display: 'flex', flexWrap: 'wrap', gap: '15px', marginBottom: '20px'}}>
              {reagents.map(r => (
                <div key={r.name} onClick={() => toggleReagent(r.name)} className={`reagent-card ${selectedReagents.includes(r.name) ? 'selected' : ''}`}>
                  {r.is_custom && (
                    <div className="reagent-card-actions" onClick={e => e.stopPropagation()}>
                      <button title="Edit reagent rules (RDKit validation on save)" className="btn-edit" onClick={() => { setEditingReagent(r); setShowModal(true); }}>✏️</button>
                      <button title="Delete custom reagent" className="btn-delete" onClick={(e) => handleDeleteCustomReagent(e, r.name)}>🗑️</button>
                    </div>
                  )}
                  <div className="reagent-header">
                    <strong>
                      {r.name}
                      {r.is_custom && <span className="custom-tag">Custom</span>}
                      {r.is_custom && r.ms2_context && (
                        <span className="custom-tag" style={{ background: '#e8f4fd', color: '#1b6ca8', marginLeft: 4 }}>MS2 Prior</span>
                      )}
                    </strong>
                    <input type="checkbox" checked={selectedReagents.includes(r.name)} readOnly style={{width: '18px', height: '18px'}} />
                  </div>
                  <p style={{fontSize: '0.85em', color: '#666', margin: '0 0 10px 0', minHeight: '3em'}}>{r.description}</p>
                  {selectedReagents.includes(r.name) && r.targets && (
                    <div className="sub-targets" onClick={e => e.stopPropagation()} style={{borderTop: '1px solid #eee', paddingTop: '10px'}}>
                      <div style={{fontSize: '0.7em', fontWeight: 'bold', color: '#999', marginBottom: '5px'}}>SELECT TARGETS:</div>
                      <div style={{display: 'flex', flexWrap: 'wrap', gap: '6px'}}>
                        {r.targets.map((t: string) => (
                          <label key={t} className={`target-chip ${selectedSubTargets[r.name]?.includes(t) ? 'active' : ''}`}>
                            <input type="checkbox" hidden checked={selectedSubTargets[r.name]?.includes(t)} onChange={() => toggleSubTarget(r.name, t)} /> {t}
                          </label>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
            <label style={{display: 'block', marginBottom: '10px', fontWeight: 'bold'}}>Max Iterations: <span style={{color: '#3498db'}}>{maxIters}</span></label>
            <div style={{display: 'flex', gap: '5px', backgroundColor: '#f0f2f1', padding: '5px', borderRadius: '8px', width: 'fit-content'}}>
              {[1, 2, 3, 4, 5].map(num => <button key={num} onClick={() => setMaxIters(num)} style={{padding: '8px 18px', border: 'none', borderRadius: '6px', cursor: 'pointer', backgroundColor: maxIters === num ? '#3498db' : 'transparent', color: maxIters === num ? 'white' : '#666', fontWeight: 'bold'}}>{num}</button>)}
            </div>
          </section>

            <div className="card" style={{padding: '12px 16px', marginBottom: '12px', background: '#f8fafc'}}>
              <div style={{display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap'}}>
                <label style={{fontWeight: 'bold', fontSize: '0.9em', whiteSpace: 'nowrap'}}>目标衍生化库名（方案 A）：</label>
                <input
                  type="text"
                  value={outputLibName}
                  onChange={e => { setOutputLibName(e.target.value); setOutputLibDirty(true); }}
                  style={{flex: 1, minWidth: 220, padding: '7px 10px', border: '1px solid #cfd8e3', borderRadius: 6, fontFamily: 'monospace'}}
                  placeholder="例如：HMDB_3-NPH_L2"
                />
                {outputLibDirty && (
                  <button className="button-secondary" style={{padding: '6px 10px', fontSize: '0.8em'}} onClick={() => setOutputLibDirty(false)}>恢复自动命名</button>
                )}
              </div>
              <div style={{fontSize: '0.78em', color: '#68788f', marginTop: 6}}>
                一试剂一库：Full Generation 会把衍生物写入独立文件 <code>{outputLibName.trim() || selectedBuiltinDb}.db</code>，不覆盖其他试剂的衍生化库；Run Visual Preview 仅在内存计算前 100 个母体，不写库。
              </div>
            </div>
            <div style={{display: 'flex', gap: '15px'}}>
              <button className="button-primary" style={{backgroundColor: '#27ae60', flex: 1, padding: '15px'}} onClick={runPreview} disabled={loading}>🔍 Run Visual Preview</button>
              <button className="button-primary" style={{flex: 1, padding: '15px'}} onClick={runFullWorkflow} disabled={loading}>🚀 Launch Full Generation</button>
            </div>
            {showProgress && (
              <div style={{marginTop: '20px', padding: '20px', backgroundColor: '#f8f9fa', borderRadius: '12px', border: '1px solid #eee'}}>
                <div style={{display: 'flex', justifyContent: 'space-between', marginBottom: '10px'}}><strong>{progressLabel}{progressDetail ? ` (${progressDetail})` : ''}</strong><span>{progress}%</span></div>
                <div style={{width: '100%', height: '12px', backgroundColor: '#eee', borderRadius: '6px', overflow: 'hidden'}}><div style={{width: `${progress}%`, height: '100%', backgroundColor: '#3498db', transition: 'width 0.3s ease'}} /></div>
              </div>
            )}
            {previewImages.length > 0 && (
               <section className="card" style={{marginTop: '30px', border: '2px solid #27ae60'}}>
                  <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px'}}>
                    <h4 style={{margin: 0, color: '#27ae60'}}>Result Preview ({previewPage+1} / {previewImages.length})</h4>
                    <div style={{display: 'flex', gap: '5px'}}><button className="button-secondary" onClick={() => setPreviewPage(p => Math.max(0, p - 1))} disabled={previewPage === 0}>&lt;</button><button className="button-secondary" onClick={() => setPreviewPage(p => Math.min(previewImages.length - 1, p + 1))} disabled={previewPage === previewImages.length - 1}>&gt;</button></div>
                  </div>
                  <div style={{display: 'flex', justifyContent: 'center', backgroundColor: 'white', padding: '20px', borderRadius: '8px'}} dangerouslySetInnerHTML={{__html: previewImages[previewPage]}} />
               </section>
            )}
          </div>
        )}

        {activeTab === "results" && rhTotalDerivatives === 0 && resultsList.length === 0 && (
          <div style={{animation: 'fadeIn 0.3s', padding: '40px 0'}}>
            <div style={{background: '#fff', border: '1px solid #dfe6ee', borderRadius: 10, padding: '12px 16px', marginBottom: 16, display: 'flex', alignItems: 'center', gap: 12}}>
              <strong style={{fontSize: '0.9em'}}>切换查看库：</strong>
              <select value={selectedBuiltinDb} onChange={async (e) => { await handleDbChange(e.target.value); setResultsPage(0); await fetchFullResults(0, rhSearch, rhLevel); }} style={{padding: '6px 10px', borderRadius: 6, border: '1px solid #cfd8e3'}}>
                {availableDbs.map(db => <option key={db.name} value={db.name}>{db.name} ({Number(db.derivatives_count || 0).toLocaleString()} 衍生物)</option>)}
              </select>
            </div>
            <div style={{border: '2px dashed #dfe6ee', borderRadius: 12, padding: '60px 20px', textAlign: 'center', color: '#68788f', background: '#fff'}}>
              <div style={{fontSize: '1.15em', fontWeight: 700, color: '#16233a', marginBottom: 8}}>当前库「{rhDbName}」暂无虚拟衍生化产物</div>
              可切换上方其他衍生化库，或在 Library Builder 选择试剂并生成衍生化库。
              <div style={{marginTop: 18}}><button className="button-primary" onClick={() => setActiveTab("workspace")}>去 Library Builder 生成 →</button></div>
            </div>
          </div>
        )}
        {activeTab === "results" && (rhTotalDerivatives > 0 || resultsList.length > 0) && (
          <div style={{display: 'flex', flexDirection: 'column', gap: 14, height: 'calc(100vh - 180px)', animation: 'fadeIn 0.3s'}}>
            <div style={{display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap'}}>
              <select value={selectedBuiltinDb} onChange={async (e) => { await handleDbChange(e.target.value); setResultsPage(0); await fetchFullResults(0, rhSearch, rhLevel); }} style={{padding: '8px 10px', border: '1px solid #3498db', borderRadius: 8, fontSize: '0.85em', background: '#fff', fontWeight: 600}}>
                {availableDbs.map(db => (
                  <option key={db.name} value={db.name}>
                    📚 {db.name} ({Number(db.derivatives_count || 0).toLocaleString()} 衍生物{db.reagents?.length ? ` · ${db.reagents.join('+')}` : ''})
                  </option>
                ))}
              </select>
              <div style={{flex: 1, background: '#fff', border: '1px solid #dfe6ee', borderRadius: 8, padding: '8px 14px', display: 'flex', gap: 22, alignItems: 'center', flexWrap: 'wrap'}}>
                <span><strong style={{fontFamily: 'monospace', fontSize: '1.15em', color: '#2f6fed'}}>{rhTotalParents.toLocaleString()}</strong> <span style={{fontSize: '0.75em', color: '#68788f'}}>PARENTS</span></span>
                <span><strong style={{fontFamily: 'monospace', fontSize: '1.15em', color: '#2f6fed'}}>{(rhTotalDerivatives || fullRunResultCount || resultsList.length).toLocaleString()}</strong> <span style={{fontSize: '0.75em', color: '#68788f'}}>PRODUCTS</span></span>
                <span style={{fontSize: '0.8em', color: '#68788f', fontFamily: 'monospace'}}>{Object.entries(rhLevelCounts).map(([l, n]) => `L${l}·${Number(n).toLocaleString()}`).join(' / ')}</span>
                {Array.isArray(rhMeta?.reagents) && rhMeta.reagents.length > 0 && (
                  <span style={{background: '#eef6fd', color: '#214ea6', borderRadius: 10, padding: '2px 8px', fontSize: '0.76em', fontWeight: 600}}>
                    试剂：{rhMeta.reagents.join('+')} (L{rhMeta.max_iters ?? '?'})
                  </span>
                )}
              </div>
              <input value={rhSearch} onChange={e => { setRhSearch(e.target.value); setResultsPage(0); }} placeholder="🔎 search parent / HMDB / site…" style={{flex: 1, minWidth: 190, padding: '8px 10px', border: '1px solid #dfe6ee', borderRadius: 8, fontSize: '0.85em'}} />
              <select value={String(rhLevel)} onChange={e => { setRhLevel(e.target.value === 'all' ? 'all' : Number(e.target.value)); setResultsPage(0); }} style={{padding: '8px', border: '1px solid #dfe6ee', borderRadius: 8, fontSize: '0.85em'}}>
                <option value="all">Level: all</option>
                {Object.keys(rhLevelCounts).map(l => <option key={l} value={l}>Level {l}</option>)}
              </select>
            </div>
            <div style={{display: 'flex', gap: '20px', flex: 1, minHeight: 0}}>
              <section className="card" style={{flex: 1.8, display: 'flex', flexDirection: 'column', overflow: 'hidden'}}>
                <div style={{display: 'flex', justifyContent: 'space-between', marginBottom: '12px', alignItems: 'center', gap: 10}}>
                  <h3 style={{margin: 0}}>Virtual Library ({rhTotalFiltered.toLocaleString()} matched)</h3>
                  <div style={{display: 'flex', gap: '8px', alignItems: 'center'}}>
                    <select value={exportFormat} onChange={e => setExportFormat(e.target.value)} style={{padding: '6px 8px', borderRadius: '4px', border: '1px solid #cfd8e3'}}>
                      <option value="CSV">CSV Table (.csv)</option>
                      <option value="SDF">SDF Structures (.sdf)</option>
                      <option value="MSP">NIST MSP (.msp)</option>
                      <option value="MVP">Benchmark Bundle (MGF/JSON/CSV)</option>
                      <option value="DB">SQLite Library (.db)</option>
                    </select>
                    <button className="button-primary" style={{backgroundColor: '#f39c12', padding: '7px 14px'}} onClick={handleExport}>📤 Export Library</button>
                  </div>
                </div>
                <div style={{overflowY: 'auto', flex: 1, border: '1px solid #eee', borderRadius: '4px'}}>
                  <table className="results-table">
                    <thead><tr><th>Derivative Name</th><th>Level</th><th>m/z</th><th>Mass Shift</th><th>Derivatization Site</th><th>Product SMILES</th></tr></thead>
                    <tbody>{resultsList.map(item => (
                      <tr key={item.id} onClick={() => handleRowClick(item)} className={selectedResultId === item.id ? 'selected' : ''}>
                        <td style={{fontWeight: 'bold'}} title={`${item.derivative_id || ''} · ${item.inchikey || ''}`}>{item.derivative_name || item.parent_name}</td><td>{item.level}</td><td>{item.exact_mass.toFixed(4)}</td><td>+{item.mass_shift.toFixed(4)}</td><td style={{fontSize: '0.8em', color: item.site_remark ? '#40536b' : '#8a97a8', minWidth: '220px'}} title={item.site_remark || '旧版建库，未记录位点'}>{item.site_remark || '旧版建库，未记录位点'}</td><td style={{fontSize: '0.8em', color: '#666', maxWidth: '200px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap'}}>{item.smiles}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
                <div style={{display: 'flex', justifyContent: 'center', gap: '15px', padding: '10px', backgroundColor: '#f9f9f9', borderTop: '1px solid #eee'}}>
                  <button className="button-secondary" onClick={() => setResultsPage(p => Math.max(0, p-1))} disabled={resultsPage === 0}>Prev</button>
                  <span style={{alignSelf: 'center'}}>Page {resultsPage+1} / {Math.max(1, Math.ceil(rhTotalFiltered / rowsPerPage))}</span>
                  <button className="button-secondary" onClick={() => setResultsPage(p => p+1)} disabled={(resultsPage+1)*rowsPerPage >= rhTotalFiltered}>Next</button>
                </div>
              </section>
              <section className="card" style={{flex: 1, display: 'flex', flexDirection: 'column'}}>
                <h3 style={{marginTop: 0}}>Structure Comparison</h3>
                <div style={{flex: 1, display: 'flex', justifyContent: 'center', alignItems: 'center', backgroundColor: '#fff', border: '1px solid #eee', borderRadius: '8px', padding: 8}}>
                  {selectedResultSvg ? <div style={{width: '100%'}} dangerouslySetInnerHTML={{__html: selectedResultSvg}} /> : <div style={{color: '#999'}}>Select a row to inspect structure.</div>}
                </div>
              </section>
            </div>
          </div>
        )}
        
        {activeTab === 'projects' && (
          <div style={{animation: 'fadeIn 0.3s'}}>
            {projectsList.length === 0 ? (
              <section className="card" style={{padding: '50px 24px', textAlign: 'center', color: '#68788f'}}>
                <div style={{fontSize: '1.15em', fontWeight: 700, color: '#16233a', marginBottom: 8}}>尚无实验项目 (Experimental Projects)</div>
                <p style={{margin: '0 auto 18px', maxWidth: 520, fontSize: '0.9em'}}>
                  共享衍生化库保存在 Virtual Library，可被多个实验项目共同引用；每个实验项目用于管理同一课题的实验元信息与多次独立的 Annotation Runs。
                </p>
                <div style={{display: 'flex', gap: 10, justifyContent: 'center'}}>
                  <button className="button-primary" onClick={() => { setProjectModalMode("create"); setEditingProject(null); setShowProjectModal(true); }}>+ New Project</button>
                  <button className="button-secondary" onClick={handleImportProjectBundle}>📥 Import Project (.json)</button>
                </div>
              </section>
            ) : (
              <div style={{display: 'grid', gridTemplateColumns: '320px 1fr', gap: 16, alignItems: 'start'}}>
                {/* Left pane: Project List */}
                <section className="card" style={{padding: '12px', margin: 0}}>
                  <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, padding: '0 4px'}}>
                    <strong style={{fontSize: '0.95em', color: '#16233a'}}>Projects ({projectsList.length})</strong>
                    <span style={{fontSize: '0.75em', color: '#7f8c8d'}}>outputs/projects/</span>
                  </div>
                  <div style={{display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 'calc(100vh - 250px)', overflowY: 'auto'}}>
                    {projectsList.map((proj: any) => {
                      const isSelected = (selectedProjectId || projectsList[0]?.id) === proj.id;
                      const isActive = activeProjectId === proj.id;
                      return (
                        <div
                          key={proj.id}
                          onClick={() => { setSelectedProjectId(proj.id); fetchProjectDetail(proj.id); }}
                          style={{
                            padding: '10px 12px',
                            borderRadius: 8,
                            cursor: 'pointer',
                            border: isSelected ? '1.5px solid #2f6fed' : '1px solid #e2e8f0',
                            background: isSelected ? '#f0f6ff' : '#fff',
                            transition: 'all 0.12s',
                          }}
                        >
                          <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6}}>
                            <span style={{fontWeight: 700, fontSize: '0.92em', color: '#16233a', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap'}}>{proj.name}</span>
                            {isActive && <span style={{background: '#e5f6ec', color: '#177a48', borderRadius: 8, padding: '1px 7px', fontSize: '0.72em', fontWeight: 700, flexShrink: 0}}>Active</span>}
                          </div>
                          <div style={{display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6, fontSize: '0.75em'}}>
                            {proj.reagent && <span style={{background: '#eef2ff', color: '#3b4cc0', borderRadius: 4, padding: '1px 6px'}}>{proj.reagent}</span>}
                            {proj.sample_type && <span style={{background: '#f1f5f9', color: '#475569', borderRadius: 4, padding: '1px 6px'}}>{proj.sample_type}</span>}
                            <span style={{background: '#fef3c7', color: '#92400e', borderRadius: 4, padding: '1px 6px'}}>{proj.run_count ?? (proj.peak_count ? 1 : 0)} runs</span>
                          </div>
                          <div style={{fontSize: '0.74em', color: '#64748b', marginTop: 6, display: 'flex', justifyContent: 'space-between'}}>
                            <span style={{overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 165}}>{proj.default_library || proj.database || 'No library set'}</span>
                            <span style={{fontFamily: 'monospace'}}>{(proj.updated_at || '').slice(0, 10)}</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>

                {/* Right pane: Project Metadata + Independent Annotation Runs */}
                {(() => {
                  const detail = selectedProjectDetail || projectsList.find(p => p.id === (selectedProjectId || projectsList[0]?.id)) || projectsList[0];
                  if (!detail) return null;
                  const runs: any[] = Array.isArray(detail.runs) ? detail.runs : [];
                  const libShort = String(detail.default_library || detail.database || '').replace(/\.db$/i, '');
                  return (
                    <div style={{display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0}}>
                      {/* Metadata Card */}
                      <section className="card" style={{margin: 0}}>
                        <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap', marginBottom: 14}}>
                          <div>
                            <div style={{display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap'}}>
                              <h3 style={{margin: 0, fontSize: '1.25em', color: '#16233a'}}>{detail.name}</h3>
                              <span style={{background: '#e8f4fd', color: '#1d6fa5', borderRadius: 10, padding: '2px 9px', fontSize: '0.76em', fontWeight: 700}}>
                                {(detail.default_mode || 'pos').toUpperCase()} Mode
                              </span>
                            </div>
                            <div style={{fontSize: '0.78em', color: '#64748b', marginTop: 4, fontFamily: 'monospace'}}>
                              Created {(detail.created_at || '').replace('T', ' ').slice(0, 19)} · Updated {(detail.updated_at || '').replace('T', ' ').slice(0, 19)}
                            </div>
                          </div>
                          <div style={{display: 'flex', gap: 8, flexWrap: 'wrap'}}>
                            <button className="button-secondary" style={{padding: '6px 11px', fontSize: '0.84em'}} onClick={() => { setProjectModalMode("edit"); setEditingProject(detail); setShowProjectModal(true); }}>✏️ Edit Metadata</button>
                            <button className="button-secondary" style={{padding: '6px 11px', fontSize: '0.84em'}} onClick={() => exportProjectBundle(detail.id, detail.name)}>📦 Export Project (.json)</button>
                            <button className="button-secondary" style={{padding: '6px 11px', fontSize: '0.84em', color: '#c0392b'}} onClick={() => handleDeleteProject(detail.id, detail.name)}>🗑️ Delete Project</button>
                          </div>
                        </div>

                        <div style={{display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 10, background: '#f8fafc', padding: 12, borderRadius: 8, border: '1px solid #e2e8f0', fontSize: '0.86em'}}>
                          <div>
                            <div style={{fontSize: '0.78em', color: '#64748b'}}>Default Shared Library</div>
                            <div style={{fontWeight: 700, marginTop: 2, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap'}}>
                              <span style={{fontFamily: 'monospace'}}>{detail.default_library || '— 未绑定 —'}</span>
                              {libShort && (
                                <button
                                  type="button"
                                  className="button-secondary"
                                  style={{padding: '1px 7px', fontSize: '0.78em'}}
                                  onClick={async () => { await handleDbChange(libShort); setResultsPage(0); await fetchFullResults(0, rhSearch, rhLevel); setActiveTab("results"); }}
                                >
                                  View Library →
                                </button>
                              )}
                            </div>
                          </div>
                          <div>
                            <div style={{fontSize: '0.78em', color: '#64748b'}}>Derivatization Reagent</div>
                            <div style={{fontWeight: 700, marginTop: 2}}>{detail.reagent || '—'}</div>
                          </div>
                          <div>
                            <div style={{fontSize: '0.78em', color: '#64748b'}}>Sample Type</div>
                            <div style={{fontWeight: 700, marginTop: 2}}>{detail.sample_type || '—'}</div>
                          </div>
                          <div>
                            <div style={{fontSize: '0.78em', color: '#64748b'}}>Instrument</div>
                            <div style={{fontWeight: 700, marginTop: 2}}>{detail.instrument || '—'}</div>
                          </div>
                        </div>

                        {detail.notes && (
                          <div style={{marginTop: 12, padding: '10px 12px', background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 8, fontSize: '0.86em', color: '#78350f', whiteSpace: 'pre-wrap'}}>
                            <strong>Notes: </strong>{detail.notes}
                          </div>
                        )}
                      </section>

                      {/* Runs Card */}
                      <section className="card" style={{margin: 0}}>
                        <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8}}>
                          <div>
                            <h3 style={{margin: 0}}>Annotation Runs ({runs.length})</h3>
                            <span style={{fontSize: '0.8em', color: '#64748b'}}>同项目下的多次数据鉴定各自独立保存（互不合并、互不覆盖），可随时打开查看或导出。</span>
                          </div>
                          <button className="button-primary" onClick={() => handleStartNewRunInProject(detail)}>+ New Run</button>
                        </div>

                        {runs.length === 0 ? (
                          <div style={{padding: '32px 16px', textAlign: 'center', color: '#68788f', border: '1px dashed #cbd5e1', borderRadius: 8}}>
                            该项目下暂无鉴定运行记录。点击右上角 <strong>+ New Run</strong> 使用共享库「{detail.default_library || selectedBuiltinDb}」开始一次注释。
                          </div>
                        ) : (
                          <div style={{overflowX: 'auto', border: '1px solid #eee', borderRadius: 6}}>
                            <table className="results-table" style={{fontSize: '0.85em'}}>
                              <thead>
                                <tr>
                                  <th>Run Name</th>
                                  <th>Saved At</th>
                                  <th>Library</th>
                                  <th>Method / Mode</th>
                                  <th>Peaks / Cands</th>
                                  <th>Actions</th>
                                </tr>
                              </thead>
                              <tbody>
                                {runs.map((run: any) => (
                                  <tr key={run.run_id} className={activeRunId === run.run_id ? 'selected' : ''}>
                                    <td style={{fontWeight: 700}}>
                                      {run.name}
                                      {activeRunId === run.run_id && <span style={{marginLeft: 6, background: '#e5f6ec', color: '#177a48', borderRadius: 8, padding: '1px 6px', fontSize: '0.76em'}}>Open</span>}
                                    </td>
                                    <td style={{fontFamily: 'monospace', fontSize: '0.88em'}}>{(run.saved_at || '').replace('T', ' ').slice(0, 19)}</td>
                                    <td style={{fontFamily: 'monospace'}}>{run.database || '—'}</td>
                                    <td style={{fontFamily: 'monospace'}}>{run.ms2_method || 'ms1'} · {(run.mode || 'pos').toUpperCase()} (±{run.ppm_tol ?? 15} ppm)</td>
                                    <td style={{fontFamily: 'monospace'}}>{run.peak_count} peaks · {run.total_candidates} cands</td>
                                    <td>
                                      <div style={{display: 'flex', gap: 6, flexWrap: 'wrap'}}>
                                        <button className="button-primary" style={{padding: '4px 10px', fontSize: '0.82em'}} onClick={() => handleOpenRun(detail.id, run.run_id)}>Open</button>
                                        <button className="button-secondary" style={{padding: '4px 9px', fontSize: '0.82em'}} onClick={() => handleRenameRun(detail.id, run.run_id, run.name)}>Rename</button>
                                        <button className="button-secondary" style={{padding: '4px 9px', fontSize: '0.82em'}} onClick={() => exportRunBundle(detail.id, run.run_id, run.name)}>Export .json</button>
                                        <button className="button-secondary" style={{padding: '4px 9px', fontSize: '0.82em', color: '#c0392b'}} onClick={() => handleDeleteRun(detail.id, run.run_id, run.name)}>Delete</button>
                                      </div>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </section>
                    </div>
                  );
                })()}
              </div>
            )}
          </div>
        )}

        {activeTab === 'identi' && (
          <div className="auditor-rows" style={{animation: 'fadeIn 0.3s'}}>
             {/* 顶部资产上下文（所属 Project / Run / 共享库）+ 统一导出栏 */}
             <section className="card" style={{padding: '10px 14px', marginBottom: 0, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', background: '#f8fafc'}}>
               <div style={{display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap'}}>
                 <label style={{fontSize: '0.82em', fontWeight: 700, color: '#253b60'}}>项目：</label>
                 <select
                   value={activeProjectId || ""}
                   onChange={(e) => handleSwitchActiveProjectInAnnotation(e.target.value)}
                   style={{padding: '5px 8px', borderRadius: 6, border: '1px solid #cbd5e1', background: '#fff', fontSize: '0.82em', fontWeight: 600, maxWidth: 185}}
                 >
                   <option value="">-- 自动新建项目 --</option>
                   {projectsList.map((pr: any) => (
                     <option key={pr.id} value={pr.id}>{pr.name} ({pr.run_count ?? 0} runs)</option>
                   ))}
                 </select>
                 <button
                   type="button"
                   className="button-secondary"
                   style={{padding: '4px 8px', fontSize: '0.8em'}}
                   title="新建 Experimental Project"
                   onClick={() => { setProjectModalMode("create"); setEditingProject(null); setShowProjectModal(true); }}
                 >
                   + 项目
                 </button>

                 {activeProjectId && (
                   <>
                     <label style={{fontSize: '0.82em', fontWeight: 700, color: '#253b60', marginLeft: 4}}>运行：</label>
                     <select
                       value={activeRunId || "__new__"}
                       onChange={(e) => {
                         const val = e.target.value;
                         if (val === "__new__") {
                           handleStartNewRunInProject(activeProjectDetail || { id: activeProjectId, name: activeProjectName, default_library: selectedBuiltinDb, default_mode: ionMode });
                         } else {
                           handleOpenRun(activeProjectId, val);
                         }
                       }}
                       style={{padding: '5px 8px', borderRadius: 6, border: '1px solid #cbd5e1', background: '#fff', fontSize: '0.82em', maxWidth: 190}}
                     >
                       <option value="__new__">+ New Run (追加新运行)</option>
                       {(activeProjectDetail?.runs || []).map((r: any) => (
                         <option key={r.run_id} value={r.run_id}>{r.name} ({r.peak_count} peaks)</option>
                       ))}
                     </select>
                   </>
                 )}

                 <label style={{fontSize: '0.82em', fontWeight: 700, color: '#253b60', marginLeft: 4}}>当前鉴定库：</label>
                 <select value={selectedBuiltinDb} onChange={(e) => handleDbChange(e.target.value)} style={{padding: '5px 9px', borderRadius: 6, border: '1px solid #3498db', background: '#fff', fontSize: '0.82em', fontWeight: 600}}>
                   {availableDbs.map(db => (
                     <option key={db.name} value={db.name}>
                       {db.name} ({Number(db.derivatives_count || 0).toLocaleString()} 衍生物{db.reagents?.length ? ` · ${db.reagents.join('+')}` : ''})
                     </option>
                   ))}
                 </select>

                 <label style={{fontSize: '0.82em', fontWeight: 700, color: '#253b60', marginLeft: 4}}>本次运行名：</label>
                 <input
                   type="text"
                   value={nextRunName}
                   onChange={e => setNextRunName(e.target.value)}
                   placeholder="留空自动命名"
                   style={{padding: '5px 9px', border: '1px solid #cfd8e3', borderRadius: 6, fontSize: '0.82em', width: 155}}
                 />
               </div>
               <div style={{display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center'}}>
                 <button className="button-primary" style={{backgroundColor: '#27ae60', padding: '5px 10px', fontSize: '0.8em'}} disabled={identiResults.length === 0} onClick={() => exportIdentiResults('top1')} title="每个峰只导出排第1的候选，适合下游统计">📥 Top-1 CSV</button>
                 <button className="button-secondary" style={{padding: '5px 10px', fontSize: '0.8em'}} disabled={identiResults.length === 0} onClick={() => exportIdentiResults('full')}>📥 Full CSV</button>
                 <button className="button-secondary" style={{padding: '5px 10px', fontSize: '0.8em'}} disabled={identiResults.length === 0} onClick={() => exportHtmlReports(false)} title="导出全部峰报告 + index.html 总览页">📄 HTML (全部+总览)</button>
                 <button className="button-secondary" style={{padding: '5px 10px', fontSize: '0.8em'}} disabled={identiResults.length === 0 || selectedPeakIdx === null} onClick={() => exportHtmlReports(true)} title="只导出当前选中峰的 HTML 报告">📄 HTML (当前峰)</button>
                 <button className="button-secondary" style={{padding: '5px 10px', fontSize: '0.8em'}} disabled={identiResults.length === 0} onClick={() => exportProjectBundle()} title="导出可分享、可重新打开的完整项目包">📦 导出项目包</button>
               </div>
             </section>

             {/* ROW 1: Data Sources + Parameters */}
             <div className="auditor-row auditor-row1">
               <div className="card">
                <h3 style={{marginTop: 0}}>1. Data Sources</h3>
                {identiSessionSavedAt && (
                  <div style={{fontSize: '0.8em', color: '#27ae60', margin: '-4px 0 10px'}}>
                    Results saved locally · {new Date(identiSessionSavedAt).toLocaleString()}
                  </div>
                )}
                <div style={{display: 'flex', flexDirection: 'column', gap: '12px'}}>
                  <div>
                    <label style={{display: 'block', fontSize: '0.9em', marginBottom: '5px'}}>Peak Table (CSV):</label>
                    <div style={{display: 'flex', gap: '10px'}}>
                      <input type="text" value={identiPeakPath} readOnly style={{flex: 1, padding: '8px', border: '1px solid #ddd', borderRadius: '4px', minWidth: 0}} />
                      {identiPeakPath && <button className="button-secondary" style={{padding: '8px 12px', color: '#e74c3c'}} onClick={() => { setIdentiPeakPath(""); setIdentiColumns([]); setIdentiResults([]); setSelectedPeakIdx(null); setSelectedCandidateUid(null); setCurrentCandidates([]); setSelectedCand(null); }}>✖</button>}
                      <button className="button-secondary" onClick={handleBrowseIdentiPeak}>Browse</button>
                    </div>
                  </div>
                  <div>
                    <label style={{display: 'block', fontSize: '0.9em', marginBottom: '5px'}}>MS/MS Spectra (MGF - Opt):</label>
                    <div style={{display: 'flex', gap: '10px'}}>
                      <input type="text" value={identiMgfPath} readOnly style={{flex: 1, padding: '8px', border: '1px solid #ddd', borderRadius: '4px', minWidth: 0}} />
                      {identiMgfPath && <button className="button-secondary" style={{padding: '8px 12px', color: '#e74c3c'}} onClick={() => setIdentiMgfPath("")}>✖</button>}
                      <button className="button-secondary" onClick={handleBrowseIdentiMgf}>Browse</button>
                    </div>
                  </div>
                  {identiColumns.length > 0 && (
                    <div className="mapping-panel" style={{backgroundColor: '#f8f9fa', padding: '10px', borderRadius: '6px', border: '1px solid #eee'}}>
                      <h4 style={{marginTop: 0, marginBottom: '8px', fontSize: '0.95em'}}>📍 Column Mapping</h4>
                      <div style={{display: 'grid', gridTemplateColumns: '1.2fr 2fr', gap: '8px', fontSize: '0.85em', alignItems: 'center'}}>
                        <label>m/z:</label><select value={identiMapping.mz} onChange={e => setIdentiMapping({...identiMapping, mz: e.target.value})} style={{padding: '4px'}}>{identiColumns.map(c => <option key={c} value={c}>{c}</option>)}</select>
                        <label>RT:</label><select value={identiMapping.rt} onChange={e => setIdentiMapping({...identiMapping, rt: e.target.value})} style={{padding: '4px'}}><option value="">-- None --</option>{identiColumns.map(c => <option key={c} value={c}>{c}</option>)}</select>
                        <label>Intensity:</label><select value={identiMapping.intensity} onChange={e => setIdentiMapping({...identiMapping, intensity: e.target.value})} style={{padding: '4px'}}><option value="">-- Auto --</option>{identiColumns.map(c => <option key={c} value={c}>{c}</option>)}</select>
                      </div>
                    </div>
                  )}
                </div>
               </div>

               <div className="card">
                <h3 style={{marginTop: 0}}>2. Parameters</h3>
                <div className="params-grid">
                  <div style={{display: 'flex', flexDirection: 'column', gap: '12px'}}>
                    <div>
                      <label style={{display: 'block', fontSize: '0.9em', marginBottom: '5px'}}>Target Library Type:</label>
                      <select value={identiDbMode} onChange={e => setIdentiDbMode(e.target.value as any)} style={{width: '100%', padding: '8px', border: '1px solid #ddd', borderRadius: '4px'}}>
                        <option value="original">Original Metabolites Only</option>
                        <option value="deriv">Derivative Products Only</option>
                        <option value="hybrid">Hybrid (Original + Derivatives)</option>
                      </select>
                    </div>
                    <div style={{display: 'flex', gap: '10px'}}>
                      <button className={`button-secondary ${ionMode === 'pos' ? 'active' : ''}`} onClick={() => setIonMode('pos')} style={{flex: 1, backgroundColor: ionMode === 'pos' ? '#3498db' : '', color: ionMode === 'pos' ? 'white' : ''}}>Positive (+)</button>
                      <button className={`button-secondary ${ionMode === 'neg' ? 'active' : ''}`} onClick={() => setIonMode('neg')} style={{flex: 1, backgroundColor: ionMode === 'neg' ? '#3498db' : '', color: ionMode === 'neg' ? 'white' : ''}}>Negative (-)</button>
                    </div>
                    {identiMgfPath && <div>
                      <label style={{display: 'block', fontSize: '0.9em', marginBottom: '5px'}}>MS2 Ranking Method:</label>
                      <select value={ms2Method} onChange={e => setMs2Method(e.target.value as any)} style={{width: '100%', padding: '8px', border: '1px solid #ddd', borderRadius: '4px'}}>
                        <option value="ms2agent">MS2Agent (Matcher + LLM Rerank)</option>
                        <option value="matcher">Matcher Only (Semantic Cosine)</option>
                        <option value="ms1">MS1 Only (No MS2 Ranking)</option>
                      </select>
                    </div>}
                  </div>
                  <div style={{display: 'flex', flexDirection: 'column', gap: '12px'}}>
                    <div><label style={{fontSize: '0.9em'}}>MS1 Tolerance: <strong>± {ppmTol} ppm</strong></label><input type="range" min="1" max="50" value={ppmTol} onChange={e => setPpmTol(parseInt(e.target.value))} style={{width: '100%'}} /></div>
                    {identiMgfPath && <div><label style={{fontSize: '0.9em'}}>MS2 Precursor Match: <strong>± {ms2Tol} ppm</strong></label><input type="range" min="1" max="50" value={ms2Tol} onChange={e => setMs2Tol(parseInt(e.target.value))} style={{width: '100%'}} /></div>}
                    {identiMgfPath && (ms2Method === 'ms2agent' || ms2Method === 'matcher') && <div>
                      <label style={{display: 'flex', alignItems: 'center', gap: '8px', fontSize: '0.9em', cursor: 'pointer'}}>
                        <input type="checkbox" checked={scaffoldGuard} onChange={e => setScaffoldGuard(e.target.checked)} />
                        Scaffold Guard (flavonoid-only vocabulary)
                      </label>
                      <div style={{fontSize: '0.75em', color: '#7f8c8d', marginTop: '4px'}}>Recommended OFF for derivatized libraries: 58-compound eval R@1 62.1% (off) vs 51.7% (on).</div>
                    </div>}
                  </div>
                </div>
                <div className="run-strip">
                  <button className="button-primary" style={{padding: '10px 24px'}} onClick={runIdentification} disabled={loading}>{loading ? "Processing..." : "🚀 Run Auditor"}</button>
                  <div style={{fontFamily: 'monospace', fontSize: '0.8em', color: '#68788f'}}>Status: <strong style={{color: '#1fa860'}}>{status}</strong></div>
                </div>
                {showProgress && (
                  <div style={{marginTop: '12px', padding: '12px', backgroundColor: '#f8f9fa', borderRadius: '8px', border: '1px solid #eee'}}>
                    <div style={{display: 'flex', justifyContent: 'space-between', marginBottom: '8px', fontSize: '0.85em'}}><strong>{progressLabel}{progressDetail ? ` (${progressDetail})` : ''}</strong><span>{progress}%</span></div>
                    <div style={{width: '100%', height: '10px', backgroundColor: '#eee', borderRadius: '5px', overflow: 'hidden'}}><div style={{width: `${progress}%`, height: '100%', backgroundColor: '#3498db', transition: 'width 0.3s ease'}} /></div>
                  </div>
                )}
               </div>
             </div>

             {/* ROW 2: Input Peaks + Experimental MS2 */}
             <div className="auditor-row auditor-row2">
                <div className="card">
                  <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 0, marginBottom: '10px'}}>
                    <h3 style={{margin: 0}}>3. Input Peaks ({identiResults.length})</h3>
                    {activeProjectName && (
                      <span style={{fontSize: '0.76em', color: '#5b6b82', fontFamily: 'monospace'}}>{activeProjectName}</span>
                    )}
                  </div>
                  <div style={{overflowY: 'auto', flex: 1, border: '1px solid #eee', borderRadius: '4px'}}>
                    <table className="results-table compact-table" style={{fontSize: '0.85em'}}>
                       <thead>
                         <tr>
                           <th>Peak ID</th>
                           <th>Exp m/z</th>
                           <th>Data</th>
                           <th>Candidates</th>
                           <th>Best MS1</th>
                         </tr>
                       </thead>
                       <tbody>
                         {identiResults.map((peak, idx) => (
                           <tr key={idx} onClick={() => handlePeakClick(idx)} className={selectedPeakIdx === idx ? 'selected' : ''} style={{cursor: 'pointer'}}>
                             <td style={{fontWeight: 'bold'}}>Peak_{peak.peak_idx}</td>
                             <td style={{fontFamily: 'monospace'}}>{peak.mz_exp ? peak.mz_exp.toFixed(4) : 'N/A'}</td>
                             <td>{peak.has_ms2
                               ? <span style={{background: '#e5f6ec', color: '#177a48', borderRadius: 10, padding: '2px 8px', fontSize: '0.78em', fontWeight: 700, fontFamily: 'monospace'}}>MS1+MS2</span>
                               : <span style={{background: '#e8edf4', color: '#41537a', borderRadius: 10, padding: '2px 8px', fontSize: '0.78em', fontWeight: 700, fontFamily: 'monospace'}}>MS1</span>}</td>
                             <td><span className="adduct-tag" style={{backgroundColor: peak.count > 0 ? '#3498db' : '#95a5a6'}}>{peak.count}</span></td>
                             <td style={{fontWeight: 'bold', color: peak.best_score > 0.8 ? '#2ecc71' : '#f39c12'}}>{(peak.best_score * 100).toFixed(1)}%</td>
                           </tr>
                         ))}
                       </tbody>
                    </table>
                  </div>
                </div>

                {/* 峰级实测二级谱 / 镜像谱切换（选峰即显示，叠加 L1/L2 色彩标注，点击峰联动下方结构） */}
                <div className="card">
                  {selectedPeakIdx !== null ? (<>
                    <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, gap: 8, flexWrap: 'wrap'}}>
                      <h3 style={{margin: 0, fontSize: '1em'}}>
                        {specView === 'mirror' && selectedCand ? `Mirror MS2 · ${selectedCand.name}` : `Experimental MS2 · Peak_${identiResults[selectedPeakIdx]?.peak_idx}`}
                      </h3>
                      <div style={{display: 'flex', alignItems: 'center', gap: 8}}>
                        <span style={{fontFamily: 'monospace', fontSize: '0.76em', color: '#68788f'}}>
                          {identiResults[selectedPeakIdx]?.has_ms2 ? `precursor ${identiResults[selectedPeakIdx]?.mz_exp?.toFixed(4)} · ${identiResults[selectedPeakIdx]?.n_ms2_peaks} peaks` : 'MS1 only'}
                        </span>
                        {identiResults[selectedPeakIdx]?.has_ms2 && (
                          <div style={{display: 'inline-flex', background: '#e8edf4', borderRadius: 6, padding: 2}}>
                            <button onClick={() => setSpecView('exp')} style={{border: 'none', background: specView === 'exp' ? '#fff' : 'none', color: specView === 'exp' ? '#2f6fed' : '#68788f', borderRadius: 5, padding: '3px 9px', fontSize: '0.74em', fontWeight: 600, cursor: 'pointer'}}>实验谱</button>
                            <button onClick={() => setSpecView('mirror')} disabled={!selectedCand} title={selectedCand ? '实测谱 vs 理论碎片镜像图' : '请先在下方选择一个候选'} style={{border: 'none', background: specView === 'mirror' ? '#fff' : 'none', color: !selectedCand ? '#aab4c2' : specView === 'mirror' ? '#2f6fed' : '#68788f', borderRadius: 5, padding: '3px 9px', fontSize: '0.74em', fontWeight: 600, cursor: selectedCand ? 'pointer' : 'not-allowed'}}>镜像谱</button>
                          </div>
                        )}
                      </div>
                    </div>
                    {specView === 'mirror' && selectedCand ? (
                      <SpectrumPlot
                        mode="mirror"
                        peaks={expMs2Peaks}
                        precursorMz={identiResults[selectedPeakIdx]?.mz_exp}
                        theoretical={theoFrags}
                        height={180}
                        title="EXP ↑ vs THEORETICAL ↓ (matched = green link · 点击理论峰高亮)"
                        activeTheoMz={activeFrag?.mz ?? null}
                        onTheoClick={(t) => {
                          const ann = t.annotation || '';
                          const kind = /fmp|3-nph|reporter/i.test(ann) ? 'tag' : 'loss';
                          toggleFrag({ key: `mirror-${t.mz}`, kind, label: ann, mz: t.mz });
                        }}
                      />
                    ) : (
                      <>
                        <SpectrumPlot
                          peaks={identiResults[selectedPeakIdx]?.candidates?.[0]?.ms2_peaks || []}
                          precursorMz={identiResults[selectedPeakIdx]?.mz_exp}
                          citedMzs={layer2Analysis?.cited_mzs || []}
                          matchedMzs={layer2Analysis?.matched_mzs || []}
                          activeExpMz={selectedL2Peak?.mz ?? null}
                          onPeakClick={selectedCand ? (p) => jumpToL2ByMz(p.mz, { source: "spectrum", signal: `m/z ${p.mz.toFixed(4)}` }) : undefined}
                          height={165}
                        />
                        {selectedCand && (
                          <div style={{fontSize: '0.72em', color: '#68788f', display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 4}}>
                            <span><span style={{color: '#e8930c'}}>●</span> 母离子</span>
                            <span><span style={{color: '#7a4fd0'}}>●</span> L1 AI引用</span>
                            <span><span style={{color: '#177a48'}}>●</span> L2 已匹配</span>
                            <span><span style={{color: '#2f6fed'}}>●</span> 其他碎片</span>
                            <span style={{marginLeft: 'auto'}}>点击谱峰联动下方结构</span>
                          </div>
                        )}
                      </>
                    )}
                  </>) : (
                    <div style={{flex: 1, display: 'flex', justifyContent: 'center', alignItems: 'center', color: '#999', fontSize: '0.9em'}}>Select a peak to view its experimental MS2 spectrum.</div>
                  )}
                </div>
             </div>

             {/* ROW 3: Unified candidate table + Verification Structure */}
             <div className="auditor-row auditor-row3">
                {(() => {
                  const noSel = selectedPeakIdx === null || currentCandidates.length === 0;
                  const emptyMsg = selectedPeakIdx === null ? "Select a peak to view candidates." : "No candidates found for this peak.";
                  const sortMark = (mode: CandidateSortMode) => candidateSortMode === mode ? ' ▾' : '';
                  const headerStyle = {cursor: 'pointer', userSelect: 'none' as const, whiteSpace: 'nowrap' as const};
                  return (<>
                      <div className="card">
                        <h3 style={{marginTop: 0, fontSize: '1em'}}>4. Candidate Results <span style={{fontWeight: 400, fontSize: '0.8em', color: '#68788f'}}>点击 Final Rank 或分数表头切换排序</span></h3>
                        {hasRerankFallback && <div style={{marginBottom: 8, padding: '7px 9px', borderRadius: 5, background: '#fff4e5', color: '#9a5700', fontSize: '0.8em'}}>LLM 重排未完成：Final Rank (LLM) 显示 —；默认按 Matcher Score 排序，可点击其他分数表头切换。</div>}
                        {noSel ? <div style={{flex: 1, display: 'flex', justifyContent: 'center', alignItems: 'center', color: '#999', fontSize: '0.85em'}}>{emptyMsg}</div> : (
                        <div style={{overflow: 'auto', flex: 1, border: '1px solid #eee', borderRadius: '4px'}}>
                          <table className="results-table compact-table" style={{fontSize: '0.82em', minWidth: 940}} key={`candidate-table-${selectedPeakIdx}`}>
                            <thead>
                              <tr>
                                <th style={headerStyle} onClick={() => setCandidateSortMode('final')} title="按 LLM 返回的真实 final_rank 升序；重排失败时回退到 Matcher 排序">Final Rank (LLM){sortMark('final')}</th>
                                <th>HMDB ID</th>
                                <th>Candidate</th>
                                <th>Derivatization Site</th>
                                <th style={headerStyle} onClick={() => setCandidateSortMode('ms1')} title="MS1 质量误差与同位素证据分数，降序">MS1 Only Score{sortMark('ms1')}</th>
                                <th style={headerStyle} onClick={() => setCandidateSortMode('matcher')} title="Matcher 语义匹配分数（当前 BERT 关闭时为 Embedding cosine），降序">Matcher Score{sortMark('matcher')}</th>
                                <th style={headerStyle} onClick={() => setCandidateSortMode('combined')} title="候选 Combined Score，降序">Combined Score{sortMark('combined')}</th>
                              </tr>
                            </thead>
                            <tbody>
                              {currentSortedCandidates.map((item: any) => {
                                 const finalRank = getDisplayedFinalRank(item, ms2Method);
                                 const site = item.source === 'derivatives'
                                   ? (item.site_remark || '旧版建库，未记录位点')
                                   : '原始母体（未衍生化）';
                                 return (
                                   <tr key={item.candidate_uid} onClick={() => handleCandidateClick(item)} className={selectedCandidateUid === item.candidate_uid ? 'selected' : ''} style={{cursor: 'pointer'}}>
                                     <td style={{fontWeight: 'bold', color: '#2c3e50', textAlign: 'center'}}>{finalRank ?? '—'}</td>
                                     <td style={{fontFamily: 'monospace', color: '#2980b9', whiteSpace: 'nowrap'}}>{item.accession || 'N/A'}</td>
                                     <td style={{fontWeight: 'bold', minWidth: 180}} title={`${item.derivative_id || ''} · ${item.name} · ${item.formula || ''} · ${item.adduct || ''} · ${item.inchikey || ''}`}>{item.name}</td>
                                     <td style={{minWidth: 210, color: item.site_remark ? '#40536b' : '#8a97a8'}} title={site}>{site}</td>
                                     <td style={{whiteSpace: 'nowrap', fontWeight: 'bold', color: '#1d8b5f'}}>{item.ms1_score !== null && item.ms1_score !== undefined ? `${(Number(item.ms1_score) * 100).toFixed(2)}%` : '—'}</td>
                                     <td style={{whiteSpace: 'nowrap', fontWeight: 'bold', color: '#8e44ad'}}>{item.ms2_score !== null && item.ms2_score !== undefined ? `${(Number(item.ms2_score) * 100).toFixed(2)}%` : '—'}</td>
                                     <td style={{whiteSpace: 'nowrap', fontWeight: 'bold', color: '#2f6fed'}}>{item.total_score !== null && item.total_score !== undefined ? `${(Number(item.total_score) * 100).toFixed(2)}%` : '—'}</td>
                                   </tr>
                                 );
                              })}
                            </tbody>
                          </table>
                        </div>)}
                      </div>

                      <div className="card">
                        <h3 style={{marginTop: 0, fontSize: '1em'}}>🔬 Verification: Structure <span style={{fontWeight: 400, fontSize: '0.8em', color: '#68788f'}}>parent → derivatized</span></h3>
                        <div className="structure-svg-container" style={{flex: 1, minHeight: 0, display: 'flex', justifyContent: 'center', alignItems: 'center', backgroundColor: '#fff', border: '1px solid #eee', borderRadius: '8px', padding: '10px', overflow: 'auto'}}>
                           {selectedIdentiSvg ? (
                              <div style={{width: '100%'}} dangerouslySetInnerHTML={{__html: selectedIdentiSvg}} />
                           ) : (
                              <div style={{color: '#999', fontSize: '0.85em', textAlign: 'center'}}>Select a candidate to view structure comparison.</div>
                           )}
                        </div>
                      </div>
                  </>);
                })()}
             </div>

             {/* ROW 4: Candidate Detail (L1 / L2 Switch View) + Shared Fragment↔Structure */}
             <div className="auditor-row auditor-row4">
                {selectedCand ? (
                <div className="card">
                   <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, flexWrap: 'wrap', marginBottom: 6}}>
                     <h3 style={{margin: 0, fontSize: '1em'}}>💡 Candidate Detail · {selectedCand.name}</h3>
                     <span style={{fontFamily: 'monospace', fontSize: '0.75em', color: '#5b6b82'}}>
                       Rank {selectedCand.initial_rank ?? '—'}→{getDisplayedFinalRank(selectedCand, ms2Method) ?? '—'} · Conf {selectedCand.rerank_confidence ?? '—'} · {selectedCand.err_ppm !== undefined ? `${selectedCand.err_ppm.toFixed(2)} ppm` : '—'} · {selectedCand.adduct || '—'}
                     </span>
                   </div>
                   {(() => {
                     const activeTabView = detailView === 'auto'
                       ? (ms2Method === 'ms1' ? 'l2' : 'l1')
                       : detailView;
                     const evItems: any[] = selectedCand.evidence_items || [];
                     const l1Audits: any[] = layer2Analysis?.l1_audits || [];
                     const l1Conflicts = layer2Analysis?.summary?.l1_conflicts ?? 0;
                     const explained = layer2Analysis?.summary?.explained_direct;
                     const diagTotal = layer2Analysis?.summary?.diagnostic_count;

                     const l2Badge = (status: string) => {
                       if (status === 'single') return <span style={{background: '#e5f6ec', color: '#177a48', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700, whiteSpace: 'nowrap'}}>单一匹配</span>;
                       if (status === 'ambiguous') return <span style={{background: '#fff6df', color: '#b26a05', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700, whiteSpace: 'nowrap'}}>多解待核查</span>;
                       if (status === 'background') return <span style={{background: '#eef2f6', color: '#475569', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700, whiteSpace: 'nowrap'}}>试剂背景</span>;
                       return <span style={{background: '#f3f4f6', color: '#6b7280', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', whiteSpace: 'nowrap'}}>无直接匹配</span>;
                     };
                     const auditBadge = (st?: string) => {
                       if (st === 'consistent') return <span style={{background: '#e5f6ec', color: '#177a48', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700, whiteSpace: 'nowrap'}}>✓ 一致</span>;
                       if (st === 'conflict') return <span style={{background: '#fdecec', color: '#b23434', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700, whiteSpace: 'nowrap'}}>⚠ 冲突</span>;
                       if (st === 'isotope') return <span style={{background: '#fff6df', color: '#b26a05', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700, whiteSpace: 'nowrap'}}>⚠ 同位素</span>;
                       if (st === 'missing') return <span style={{background: '#fdecec', color: '#b23434', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700, whiteSpace: 'nowrap'}}>✗ 未检出</span>;
                       if (st === 'sidelobe') return <span style={{background: '#eef2f6', color: '#475569', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700, whiteSpace: 'nowrap'}}>旁瓣</span>;
                       return <span style={{background: '#eef2f6', color: '#475569', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', whiteSpace: 'nowrap'}}>• 待核</span>;
                     };
                     const polarityBadge = (pol: string) => {
                       if (pol === 'oppose') return <span style={{background: '#fdecec', color: '#b23434', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700}}>oppose</span>;
                       if (pol === 'neutral') return <span style={{background: '#eef2f6', color: '#475569', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700}}>neutral</span>;
                       return <span style={{background: '#f4f0fc', color: '#6a3fc0', borderRadius: 4, padding: '2px 6px', fontSize: '0.71em', fontWeight: 700}}>support</span>;
                     };

                     return (
                       <>
                         <div style={{display: 'inline-flex', background: '#e8edf4', borderRadius: 8, padding: 3, marginBottom: 10, alignSelf: 'flex-start', gap: 2}}>
                           <button onClick={() => setDetailView('l1')} style={{border: 'none', background: activeTabView === 'l1' ? '#fff' : 'none', color: activeTabView === 'l1' ? '#5c34b0' : '#68788f', borderRadius: 6, padding: '5px 11px', fontSize: '0.78em', fontWeight: 600, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 5}}>
                             <span>L1 · AI 重排依据{evItems.length > 0 ? ` (${evItems.length})` : ''}</span>
                             {l1Conflicts > 0 && <span style={{background: '#fdecec', color: '#b23434', borderRadius: 10, padding: '1px 6px', fontSize: '0.88em', fontWeight: 700}}>⚠{l1Conflicts}</span>}
                           </button>
                           <button onClick={() => setDetailView('l2')} style={{border: 'none', background: activeTabView === 'l2' ? '#fff' : 'none', color: activeTabView === 'l2' ? '#2f6fed' : '#68788f', borderRadius: 6, padding: '5px 11px', fontSize: '0.78em', fontWeight: 600, cursor: 'pointer'}}>
                             L2 · 碎片子结构{explained !== undefined && diagTotal !== undefined ? ` (${explained}/${diagTotal})` : ''}
                           </button>
                         </div>

                         <div style={{overflowY: 'auto', flex: 1}}>
                           {activeTabView === 'l2' && (
                             layer2Analysis ? (
                               <div>
                                 <div style={{background: '#eef6fd', borderLeft: '3px solid #2f6fed', borderRadius: '0 6px 6px 0', padding: '6px 10px', fontSize: '0.78em', color: '#244472', marginBottom: 8}}>
                                   <strong>诊断峰覆盖：</strong>直接断键匹配 {layer2Analysis.summary.explained_direct}/{layer2Analysis.summary.diagnostic_count} 个
                                   {layer2Analysis.summary.background_count > 0 ? `（另 ${layer2Analysis.summary.background_count} 个命中 FMP-10 试剂背景/重排参考）` : ''}
                                   <span style={{color: '#5b6b82'}}> · 合并 {layer2Analysis.summary.merged_count} 峰（折叠旁瓣 {layer2Analysis.summary.sidelobe_count} / 同位素 {layer2Analysis.summary.isotope_count}）</span>
                                 </div>
                                 <table className="results-table" style={{fontSize: '0.78em'}}>
                                   <thead><tr><th>Peak</th><th>m/z</th><th>Rel%</th><th>Status</th><th>Candidate Formulas</th></tr></thead>
                                   <tbody>
                                     {(layer2Analysis.diagnostic_peaks || []).map((pk: any) => {
                                       const isActive = selectedL2Peak?.peak_id === pk.peak_id;
                                       const formulas = pk.solutions?.length
                                         ? Array.from(new Set(pk.solutions.map((s: any) => s.fragment_formula))).join(', ')
                                         : pk.background ? `${pk.background.formula} (背景)` : '—';
                                       return (
                                         <tr key={pk.peak_id} className={`frag-row ${isActive ? 'active' : ''}`}
                                             onClick={() => selectL2Peak(pk, { source: "l2" })} style={{cursor: 'pointer'}}>
                                           <td style={{fontFamily: 'monospace', fontWeight: 700}}>{pk.peak_id}</td>
                                           <td style={{fontFamily: 'monospace'}}>{Number(pk.mz).toFixed(4)}</td>
                                           <td style={{fontFamily: 'monospace'}}>{(Number(pk.relative_intensity) * 100).toFixed(1)}%</td>
                                           <td>{l2Badge(pk.status)}</td>
                                           <td style={{fontFamily: 'monospace'}}>{formulas}</td>
                                         </tr>
                                       );
                                     })}
                                   </tbody>
                                 </table>
                                 <div style={{fontFamily: 'monospace', fontSize: '0.75em', color: '#68788f', marginTop: 6}}>
                                   全分子断键枚举（≤2键，含 N-CH3）· 点击峰行 → 右侧查看多解子结构与红色断裂键
                                 </div>
                               </div>
                             ) : (
                               <div style={{color: '#999', fontSize: '0.85em', padding: 20, textAlign: 'center'}}>Computing Layer 2 fragment hypotheses…</div>
                             )
                           )}
                           {activeTabView === 'l1' && (() => {
                             const ev = selectedCand.ms2agent_evidence;
                             const tags: string[] = selectedCand.rerank_tags || [];
                             if (!evItems.length && !ev && !tags.length && !selectedCand.rerank_note) {
                               return <div style={{color: '#999', fontSize: '0.85em', padding: 20, textAlign: 'center'}}>No MS2Agent Layer 1 evidence for this candidate (run MS2Agent to populate).</div>;
                             }
                             const sp = ev?.spectrum || {};
                             const st = ev?.structure || {};
                             return (
                               <div>
                                 {selectedCand.rerank_note && (
                                   <div style={{background: '#f4f0fc', borderLeft: '3px solid #7a4fd0', borderRadius: '0 6px 6px 0', padding: '7px 10px', fontSize: '0.78em', color: '#4a3a75', marginBottom: 8}}>
                                     <strong style={{color: '#6a3fc0'}}>MS2Agent 重排总结：</strong>{selectedCand.rerank_note}
                                   </div>
                                 )}
                                 {tags.length > 0 && (
                                   <div style={{display: 'flex', flexWrap: 'wrap', gap: 5, marginBottom: 8}}>
                                     {tags.map((t, i) => (
                                       <span key={i} style={{background: '#f4f0fc', color: '#5c34b0', borderRadius: 12, padding: '2px 8px', fontSize: '0.73em', fontFamily: 'monospace'}}>{t}</span>
                                     ))}
                                   </div>
                                 )}
                                 {evItems.length > 0 ? (
                                   <>
                                     <table className="results-table" style={{fontSize: '0.78em'}}>
                                       <thead><tr><th>Signal</th><th>Model Claim (L1)</th><th>Polarity</th><th>确定性核查</th></tr></thead>
                                       <tbody>
                                         {evItems.map((it, idx) => {
                                           const audit = l1Audits[idx];
                                           const targetMz = it.observed_mz != null ? Number(it.observed_mz)
                                             : (it.neutral_loss_da != null && selectedPeakIdx !== null && identiResults[selectedPeakIdx]?.mz_exp != null
                                               ? Number(identiResults[selectedPeakIdx].mz_exp) - Number(it.neutral_loss_da) : null);
                                           const isActiveRow = mappingOrigin?.source === 'l1' && mappingOrigin?.signal === it.signal && mappingOrigin?.claim === it.claim;
                                           return (
                                             <tr key={idx} className={`frag-row ${isActiveRow ? 'active' : ''}`}
                                                 style={{cursor: targetMz != null ? 'pointer' : 'default'}}
                                                 title={audit?.message || ''}
                                                 onClick={() => {
                                                   if (targetMz != null || audit) {
                                                     jumpToL2ByMz(targetMz, { source: "l1", signal: it.signal, claim: it.claim, audit });
                                                   }
                                                 }}>
                                               <td style={{fontFamily: 'monospace', whiteSpace: 'nowrap'}}>{it.signal}</td>
                                               <td>{it.claim}</td>
                                               <td>{polarityBadge(it.polarity)}</td>
                                               <td>
                                                 <div>{audit ? auditBadge(audit.status) : <span style={{color: '#94a3b8', fontSize: '0.72em'}}>核查中…</span>}</div>
                                                 {audit?.message && <div style={{fontSize: '0.86em', color: '#526176', marginTop: 2}}>{audit.message}</div>}
                                               </td>
                                             </tr>
                                           );
                                         })}
                                       </tbody>
                                     </table>
                                     <div style={{fontFamily: 'monospace', fontSize: '0.74em', color: '#68788f', marginTop: 6}}>
                                       点击任意证据行 → 右侧联动显示该峰的独立化学核查与断键子结构
                                     </div>
                                   </>
                                 ) : (
                                   <>
                                     <div style={{fontSize: '0.76em', color: '#b26a05', background: '#fff8ec', borderLeft: '3px solid #e8930c', borderRadius: '0 6px 6px 0', padding: '6px 9px', marginBottom: 8}}>
                                       当前候选未保存峰级 evidence_items（旧会话或未输出结构化引用）；仅展示重排签名，请切到「L2 · 碎片子结构」做独立化学核查。
                                     </div>
                                     <table className="results-table" style={{fontSize: '0.78em'}}>
                                       <thead><tr><th>Signal / Hint</th><th>Model Signature</th><th>Layer</th></tr></thead>
                                       <tbody>
                                         {(sp.top_fragments_mz || []).slice(0, 4).map((m: number, i: number) => (
                                           <tr key={`tf${i}`} className="frag-row" style={{cursor: 'pointer'}}
                                               onClick={() => jumpToL2ByMz(Number(m), { source: "l1", signal: `m/z ${Number(m).toFixed(4)}`, claim: "MS2Agent top fragment signature" })}>
                                             <td style={{fontFamily: 'monospace'}}>m/z {m.toFixed ? m.toFixed(4) : m}</td>
                                             <td>MS2Agent top fragment signature</td>
                                             <td><span style={{background: '#f4f0fc', color: '#6a3fc0', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700}}>LLM Sig</span></td>
                                           </tr>
                                         ))}
                                         {(sp.neutral_losses || []).map((l: number, i: number) => (
                                           <tr key={`nl${i}`} className="frag-row" style={{cursor: 'pointer'}}
                                               onClick={() => {
                                                 const pre = selectedPeakIdx !== null ? identiResults[selectedPeakIdx]?.mz_exp : null;
                                                 if (pre != null) jumpToL2ByMz(Number(pre) - Number(l), { source: "l1", signal: `Δ${Number(l).toFixed(3)}`, claim: `likely losses: ${(st.likely_losses || []).join(', ') || '—'}` });
                                               }}>
                                             <td style={{fontFamily: 'monospace'}}>Δ{l.toFixed ? l.toFixed(3) : l}</td>
                                             <td>likely losses: {(st.likely_losses || []).join(', ') || '—'}</td>
                                             <td><span style={{background: '#f4f0fc', color: '#6a3fc0', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700}}>LLM Sig</span></td>
                                           </tr>
                                         ))}
                                         <tr>
                                           <td>{((sp.chemical_hints || []).filter((h: string) => !String(h).includes('实验背景'))).join(', ') || '—'}</td>
                                           <td>scaffold: {st.scaffold || '—'}</td>
                                           <td><span style={{background: '#eef2f6', color: '#475569', borderRadius: 4, padding: '2px 6px', fontSize: '0.72em', fontWeight: 700}}>{st.scaffold_source === 'rdkit_deterministic' ? 'RDKit' : 'LLM'}</span></td>
                                         </tr>
                                       </tbody>
                                     </table>
                                   </>
                                 )}
                                 {selectedCand.rerank_reasoning && (
                                   <details style={{marginTop: 8, fontSize: '0.76em'}}>
                                     <summary style={{cursor: 'pointer', color: '#5c34b0', fontWeight: 700}}>查看 MS2Agent 重排思考过程</summary>
                                     <pre style={{whiteSpace: 'pre-wrap', background: '#f8fafc', border: '1px solid #dfe6ee', borderRadius: 6, padding: 8, maxHeight: 160, overflowY: 'auto', marginTop: 4}}>{selectedCand.rerank_reasoning}</pre>
                                   </details>
                                 )}
                               </div>
                             );
                           })()}
                         </div>
                       </>
                     );
                   })()}
                </div>
                ) : (
                <div className="card">
                  <h3 style={{marginTop: 0, fontSize: '1em'}}>💡 Candidate Detail</h3>
                  <div style={{flex: 1, display: 'flex', justifyContent: 'center', alignItems: 'center', color: '#999', fontSize: '0.85em', textAlign: 'center', padding: 20}}>
                    Select a candidate in the results table to inspect its evidence.
                  </div>
                </div>
                )}

                {/* 共用右侧：Fragment ↔ Structure 高亮联动面板 */}
                <div className="card struct-panel">
                  <div className="struct-panel-cap">
                    <b>🧩 {selectedL2Peak
                      ? `${selectedL2Peak.peak_id} · m/z ${Number(selectedL2Peak.mz).toFixed(4)} · Δ${Number(selectedL2Peak.observed_loss).toFixed(4)}`
                      : mappingOrigin?.source === 'l1'
                        ? `L1 引用核查 · ${mappingOrigin.signal || ''}`
                        : activeFrag
                          ? `${activeFrag.label}${activeFrag.mz
                              ? ` · ${activeFrag.kind === 'delta' ? 'Δ' : 'm/z'} ${Number(activeFrag.mz).toFixed(4)}`
                              : ''}`
                          : 'Fragment ↔ Structure'}</b>
                    <span className="hint">
                      {selectedL2Peak
                        ? `${mappingOrigin?.source === 'l1' ? '来自 L1 核查 · ' : mappingOrigin?.source === 'spectrum' ? '来自谱图点击 · ' : ''}${
                            selectedL2Peak.solutions?.length > 1
                              ? `多解待核查 (${selectedL2Peak.solutions.length} 个候选子结构)`
                              : selectedL2Peak.solutions?.length === 1
                                ? '单一匹配 · 断键子结构高亮'
                                : selectedL2Peak.background
                                  ? 'FMP-10 试剂背景 / 重排参考'
                                  : '无直接断键匹配'
                          }`
                        : mappingOrigin?.source === 'l1'
                          ? 'L1 引用独立核查'
                          : activeFrag && fragHlMeta
                            ? `Mirror 镜像峰 · ${fragHlMeta.n_atoms} 个原子`
                            : '在 L1 / L2 列表或上方谱图点击峰，此处展示子结构映射与红键断位'}
                    </span>
                  </div>

                  {/* L1 来源核查横幅（共用右侧时显式隔离 AI 声称与 L2 化学事实） */}
                  {mappingOrigin?.source === 'l1' && (
                    <div style={{background: '#f4f0fc', borderLeft: '3px solid #7a4fd0', borderRadius: '0 6px 6px 0', padding: '6px 10px', fontSize: '0.78em', color: '#3b2c63', marginBottom: 8}}>
                      <div><strong>正在核查 L1 引用（{mappingOrigin.signal}）：</strong>模型声称「{mappingOrigin.claim}」</div>
                      {mappingOrigin.audit?.message && (
                        <div style={{marginTop: 3, color: ['conflict', 'isotope', 'missing'].includes(mappingOrigin.audit.status) ? '#b23434' : '#177a48', fontWeight: 600}}>
                          → {mappingOrigin.audit.message}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Layer 2 多解切换器 & 元信息条 */}
                  {selectedL2Peak && selectedL2Peak.solutions?.length > 0 && (() => {
                    const sols: any[] = selectedL2Peak.solutions;
                    const sol = sols[selectedL2SolIdx] || sols[0];
                    const tagModeMap: Record<string, string> = {
                      intact_tag: '含完整标签',
                      modified_tag: '含去甲基标签 (断 N-CH3)',
                      partial_tag: '含部分标签骨架',
                      no_tag: '不含标签母体阳离子',
                    };
                    return (
                      <div style={{marginBottom: 8}}>
                        {sols.length > 1 && (
                          <div style={{display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6}}>
                            {sols.map((s, idx) => (
                              <button key={idx} onClick={() => setSelectedL2SolIdx(idx)}
                                style={{
                                  border: '1px solid #cbd5e1', borderRadius: 6, padding: '3px 9px', fontSize: '0.76em', cursor: 'pointer', fontWeight: 600,
                                  background: idx === selectedL2SolIdx ? '#2f6fed' : '#f8fafc',
                                  color: idx === selectedL2SolIdx ? '#fff' : '#334155',
                                }}>
                                解释 {idx + 1} · {s.fragment_formula} ({s.error_ppm >= 0 ? '+' : ''}{s.error_ppm.toFixed(1)} ppm)
                              </button>
                            ))}
                          </div>
                        )}
                        <div className="mass-ledger">
                          <span className="f">{sol.fragment_formula}</span>
                          <span className="op">·</span>
                          <span className="k">{tagModeMap[sol.tag_status] || ''}</span>
                          {sol.neutral_loss_formula && (
                            <><span className="op">·</span><span className="l">-{sol.neutral_loss_formula}</span></>
                          )}
                          <span className="op">·</span>
                          <span className="k">断键 {sol.broken_bonds}</span>
                          <span className="op">·</span>
                          <span className="k">碎片氢转移 {sol.hydrogen_shift >= 0 ? '+' : ''}{sol.hydrogen_shift}H</span>
                          <span className="op">·</span>
                          <span className="k">{sol.error_ppm >= 0 ? '+' : ''}{sol.error_ppm.toFixed(2)} ppm</span>
                        </div>
                      </div>
                    );
                  })()}

                  <div className="structure-svg-container" style={{flex: 1, minHeight: 0, display: 'flex', justifyContent: 'center', alignItems: 'center', overflow: 'auto'}}>
                    {selectedL2Peak ? (
                      selectedL2Peak.solutions?.length > 0 ? (
                        l2Svg
                          ? <div style={{width: '100%'}} dangerouslySetInnerHTML={{__html: l2Svg}} />
                          : <div style={{color: '#999', fontSize: '0.85em'}}>Rendering fragment mapping…</div>
                      ) : selectedL2Peak.background ? (
                        <div style={{background: '#f8fafc', borderLeft: '4px solid #64748b', borderRadius: '0 8px 8px 0', padding: '14px 16px', fontSize: '0.86em', color: '#334155', maxWidth: 460}}>
                          <strong style={{fontSize: '1.05em'}}>{selectedL2Peak.background.formula}</strong> · 理论 m/z {Number(selectedL2Peak.background.theoretical_mz).toFixed(4)} ({selectedL2Peak.background.error_ppm >= 0 ? '+' : ''}{Number(selectedL2Peak.background.error_ppm).toFixed(2)} ppm)
                          <div style={{marginTop: 8}}>{selectedL2Peak.background.description}</div>
                        </div>
                      ) : (
                        <div style={{background: '#fff8ec', borderLeft: '4px solid #e8930c', borderRadius: '0 8px 8px 0', padding: '14px 16px', fontSize: '0.85em', color: '#7a4b04', maxWidth: 460}}>
                          未找到同时满足精确质量（±{ms2Tol} ppm 且 ≤5 mDa）、最多 2 次非环键断裂及连通性约束的子结构。可能涉及环裂解重排或共洗脱干扰；不以整体高亮代替归属。
                        </div>
                      )
                    ) : mappingOrigin?.source === 'l1' && mappingOrigin.audit && selectedCand && selectedIdentiSvg ? (
                      <div style={{width: '100%'}} dangerouslySetInnerHTML={{__html: selectedIdentiSvg}} />
                    ) : fragHlSvg ? (
                      <div style={{width: '100%'}}
                           className={fragFocus ? `hl-focus hl-focus-${fragFocus}` : undefined}
                           dangerouslySetInnerHTML={{__html: fragHlSvg}} />
                    ) : selectedCand && selectedIdentiSvg ? (
                      <div style={{width: '100%'}} dangerouslySetInnerHTML={{__html: selectedIdentiSvg}} />
                    ) : (
                      <div style={{color: '#999', fontSize: '0.85em', textAlign: 'center', padding: 20}}>Select a candidate to view its derivatized structure.</div>
                    )}
                  </div>

                  <div className="hl-legend">
                    {selectedL2Peak && selectedL2Peak.solutions?.length > 0 ? (
                      <>
                        <span><span className="sw" style={{background: '#9ec2ff', border: '1px solid #2f6fed'}} />碎片保留原子</span>
                        <span><span className="sw" style={{background: '#ffc299', border: '1px solid #e0731f'}} />中性丢失原子</span>
                        <span><span className="sw" style={{background: '#e63333', border: '1px solid #b91c1c'}} />断裂化学键</span>
                        <span>再点当前峰 = 返回结构对比图</span>
                      </>
                    ) : (
                      <>
                        <span><span className="sw" style={{background: '#9ec2ff', border: '1px solid #2f6fed'}} />选中碎片对应子结构</span>
                        <span><span className="sw" style={{background: '#fde3e3', border: '1px solid #d64545'}} />衍生化标签（对比图常显）</span>
                      </>
                    )}
                  </div>
                </div>
             </div>
          </div>
        )}
        
        <footer className="footer">
          <div>Status: <span style={{color: '#3498db', fontWeight: 'bold'}}>{status}</span></div>
          <div>CPU Threads: {navigator.hardwareConcurrency} | RDKit Engine: ONLINE</div>
        </footer>
      </main>

      {showModal && <ReagentModal initial={editingReagent} onClose={() => { setShowModal(false); setEditingReagent(null); }} onSave={handleSaveCustomReagent} />}
      <ProjectModal
        isOpen={showProjectModal}
        mode={projectModalMode}
        initialProject={editingProject}
        availableDbs={availableDbs}
        onClose={() => { setShowProjectModal(false); setEditingProject(null); }}
        onSave={handleCreateOrUpdateProject}
      />
    </div>
  );
}

export default App;

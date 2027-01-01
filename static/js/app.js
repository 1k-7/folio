import { apiJson, describeFileMeta, escapeHtml, fmtBytes, toast, uploadFiles } from "./api.js?v=3";
import {
  attachCropBox,
  attachRedactionBoxes,
  renderDiffPanel,
  renderInspectPanel,
  renderPageGrid,
  renderPlacedItems,
  renderReorderFileGrid,
  renderSinglePage,
  renderWatermarkPreview,
} from "./canvas.js?v=3";
import { ICONS } from "./icons.js?v=3";
import { DEFAULT_PIPELINE_PRESETS, PIPELINE_OPS, TOOL_CATEGORIES, TOOL_MAP, TOOLS } from "./tools-registry.js?v=3";

const state = {
  view: "convert", // convert | tools | editor | batch
  caps: null,
  files: [],       // uploaded file records
  queueMap: {},    // fileId -> { target, status: ready|busy|done|err, result?, error? }
  activeFileId: null,
  activeTool: "organize",
  pageIndex: 0,
  busy: false,
  lastResult: null,
  history: [],

  // Organize / Split
  orgFileId: null,
  orgPages: [],
  splitSelected: new Set(),
  splitCuts: new Set(),
  splitMode: "ranges",
  splitRanges: "",
  splitEveryN: 1,

  // Tool params
  compress: { level: "balanced", target_kb: "", grayscale: false, strip_metadata: false },
  color: { mode: "grayscale", threshold: 160, dpi: 180 },
  repair: { linearize: true },
  watermark: {
    text: "CONFIDENTIAL", color: "#dc2626", opacity: 0.22, font_size: 46,
    rotation: 45, tiled: false, position: "center", page_range: "", layer: "over",
    image_data_url: "", image_scale: 0.35,
  },
  nums: { fmt: "{n} / {total}", position: "bottom-center", font_size: 9.5, color: "#37373f", margin: 28, start_num: 1, skip_first: false, bates_prefix: "", bates_digits: 5 },
  hf: { header_left: "{title}", header_center: "", header_right: "{date}", footer_left: "", footer_center: "", footer_right: "{n} / {total}", font_size: 8.5, color: "#4a4a54", skip_first: false, divider_line: true },
  crop: { mode: "box", box: { x: 0.06, y: 0.06, w: 0.88, h: 0.88 }, margin_mm: 4, page_range: "", apply_parity: "all" },
  resize: { size: "a4", orientation: "auto", custom_w_mm: 210, custom_h_mm: 297, fit_mode: "contain" },
  nup: { n: 2, sheet_size: "a4", margin_pt: 18, gap_pt: 10, draw_border: true, booklet: false },
  protect: { password: "", owner_password: "", allow_print: true, allow_copy: false, allow_modify: false, allow_annotate: false, allow_forms: true },
  unlock: { password: "" },
  flatten: { mode: "annotations", dpi: 200 },
  ocr: { lang: "eng", dpi: 220, output_mode: "pdf" },
  p2i: { fmt: "png", dpi: 180, quality: 90, page_range: "" },
  i2p: { page_size: "a4", orientation: "auto", margin_mm: 8, quality: 88, fit_mode: "contain", output_name: "images.pdf" },
  tbl: { fmt: "xlsx" },
  merge: { add_bookmarks: true, normalize_size: "", output_name: "merged.pdf" },
  interleave: { file_a: "", file_b: "", reverse_b: true },
  compare: { file_a: "", file_b: "", lastDiff: null },
  markup: { source_type: "markdown", output_name: "document.pdf", content: `# Document Title\n\nWrite **Markdown** or HTML and save as PDF.\n\n- Clean typography\n- Tables & code blocks\n\n| Item | Status |\n| --- | --- |\n| Draft | Ready |\n` },

  signItems: [],
  signApplyAll: false,
  sigMode: "draw",
  sigTypedText: "Alex Morgan",
  sigColor: "#111113",
  redactBoxes: [],
  redactKeywords: "",
  redactPatterns: ["email", "phone"],
  redactCustomRegex: "",
  redactFill: "#000000",

  inspectCache: null,
  inspectFileId: null,
  metaDraft: null,
  tocDraft: [],
  formValues: {},
  formFlatten: false,

  // Convert options
  convOpts: { quality: 88, dpi: 180, max_width: "", audio_bitrate: "192k", strip_exif: true },

  // Tools dir
  dirCat: "all",
  dirQuery: "",

  // Format explorer (home)
  fmtCat: "all",
  fmtQuery: "",

  // Workflows
  workflows: loadWorkflows(),
  activeWf: 0,
  wfResult: null,
};

function loadWorkflows() {
  try {
    const raw = localStorage.getItem("folio_pipelines_v1");
    if (raw) { const arr = JSON.parse(raw); if (Array.isArray(arr) && arr.length) return arr; }
  } catch {}
  return structuredClone(DEFAULT_PIPELINE_PRESETS);
}
function saveWorkflows() {
  try { localStorage.setItem("folio_pipelines_v1", JSON.stringify(state.workflows)); } catch {}
}
function loadLocalHistory() {
  try {
    const raw = localStorage.getItem("folio_my_history_v1");
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : [];
  } catch { return []; }
}
function saveLocalHistory(items) {
  try { localStorage.setItem("folio_my_history_v1", JSON.stringify(items.slice(0, 30))); } catch {}
}

const currentFile = () => state.files.find((f) => f.id === state.activeFileId) || state.files[0] || null;

// ─── Init ─────────────────────────────────────────────────────────────────────
async function init() {
  document.getElementById("icon-search").innerHTML = ICONS.search;
  document.getElementById("icon-history").innerHTML = ICONS.history;
  initTheme();
  bindEvents();
  renderHomeTools();
  renderToolsView();
  renderConvertView();
  renderWorkflowsView();

  try {
    state.caps = await apiJson("/api/capabilities");
    const engines = Object.values(state.caps.engines || {});
    const ready = engines.filter((e) => e.available).length;
    const rl = state.caps.rate_limits;
    const foot = document.getElementById("footer-status");
    if (foot) {
      foot.textContent = `${state.caps.total_extensions}+ formats · ${Math.round(state.caps.file_ttl_seconds / 60)} min auto-delete${rl?.enabled ? ` · ${rl.jobs_per_min} jobs/min limit` : ""}`;
    }
    const fmtTitle = document.getElementById("fmt-title");
    if (fmtTitle && state.caps.total_extensions) {
      fmtTitle.textContent = `${state.caps.total_extensions} supported formats`;
    }
    const engBtn = document.getElementById("engines-link");
    if (engBtn) engBtn.textContent = `${ready}/${engines.length} engines`;
    renderFormatBrowser();
    await refreshHistory();
  } catch (err) {
    toast("Backend unavailable: " + err.message, "error");
  }
}

function initTheme() {
  const saved = localStorage.getItem("folio_theme") || "light";
  setTheme(saved);
}
function setTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("folio_theme", t);
  document.getElementById("icon-theme").innerHTML = t === "dark" ? ICONS.sun : ICONS.moon;
}

function bindEvents() {
  const fi = document.getElementById("file-input");
  const pickFiles = () => { fi.value = ""; fi.click(); };

  document.getElementById("brand-btn").onclick = () => switchView("convert");
  document.querySelectorAll(".nav-link").forEach((b) => b.onclick = () => switchView(b.dataset.view));
  document.getElementById("theme-btn").onclick = () => setTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");

  document.getElementById("choose-files-btn").onclick = (e) => { e.stopPropagation(); pickFiles(); };
  document.getElementById("main-dropzone").onclick = pickFiles;
  document.getElementById("queue-add-btn").onclick = pickFiles;
  document.getElementById("editor-add-file-btn").onclick = pickFiles;
  fi.onchange = () => { if (fi.files?.length) uploadBatch(fi.files); };

  document.getElementById("see-all-tools-btn").onclick = () => switchView("tools");
  document.getElementById("editor-back-btn").onclick = () => switchView("tools");
  document.getElementById("editor-run-btn").onclick = runActiveTool;

  document.getElementById("sample-btn").onclick = async () => {
    try {
      const r = await apiJson("/api/sample?variant=report", { method: "POST" });
      addFiles([r.file]);
      toast("Loaded sample PDF", "ok", 2200);
    } catch (e) { toast(e.message, "error"); }
  };
  document.getElementById("sample-compare-btn").onclick = async () => {
    try {
      const [a, b] = await Promise.all([
        apiJson("/api/sample?variant=report", { method: "POST" }),
        apiJson("/api/sample?variant=alt", { method: "POST" }),
      ]);
      addFiles([a.file, b.file], true);
      state.compare.file_a = a.file.id;
      state.compare.file_b = b.file.id;
      state.compare.lastDiff = null;
      openTool("compare");
    } catch (e) { toast(e.message, "error"); }
  };
  document.getElementById("markup-link-btn").onclick = () => openTool("markup_to_pdf");

  document.getElementById("queue-clear-btn").onclick = () => {
    state.files = []; state.queueMap = {}; state.activeFileId = null;
    state.orgFileId = null; state.orgPages = []; state.lastResult = null;
    state.signItems = []; state.redactBoxes = []; state.inspectCache = null;
    renderConvertView();
  };
  document.getElementById("toggle-conv-settings").onclick = () => {
    document.getElementById("conv-settings-bar").classList.toggle("hidden");
  };
  document.getElementById("convert-all-btn").onclick = runConvertQueue;
  document.getElementById("pack-zip-btn").onclick = async () => {
    if (!state.files.length) return;
    try {
      const r = await apiJson("/api/archive/pack", { method: "POST", body: { file_ids: state.files.map((f) => f.id), format: "zip" } });
      await recordOutput(r);
      triggerDl(r.download_url, r.name);
    } catch (e) { toast(e.message, "error"); }
  };
  document.getElementById("merge-all-btn").onclick = () => openTool("merge");

  document.getElementById("opt-quality").oninput = (e) => { state.convOpts.quality = Number(e.target.value) || 88; };
  document.getElementById("opt-dpi").oninput = (e) => { state.convOpts.dpi = Number(e.target.value) || 180; };
  document.getElementById("opt-width").oninput = (e) => { state.convOpts.max_width = e.target.value; };
  document.getElementById("opt-bitrate").oninput = (e) => { state.convOpts.audio_bitrate = e.target.value; };
  document.getElementById("opt-exif").onchange = (e) => { state.convOpts.strip_exif = e.target.checked; };

  // Global drag & drop
  let depth = 0;
  const ov = document.getElementById("drop-overlay");
  window.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault(); depth++; ov.classList.add("show");
  });
  window.addEventListener("dragover", (e) => { if (e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
  window.addEventListener("dragleave", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    depth = Math.max(0, depth - 1); if (!depth) ov.classList.remove("show");
  });
  window.addEventListener("drop", (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault(); depth = 0; ov.classList.remove("show");
    uploadBatch(e.dataTransfer.files);
  });

  // Search / History / Engines / Preview
  document.getElementById("tools-search").oninput = (e) => { state.dirQuery = e.target.value; renderToolsView(); };
  const fmtSearch = document.getElementById("fmt-search");
  if (fmtSearch) fmtSearch.oninput = (e) => { state.fmtQuery = e.target.value; renderFormatBrowser(); };
  document.getElementById("history-btn").onclick = () => toggleHistory(true);
  document.getElementById("close-history").onclick = () => toggleHistory(false);
  document.getElementById("backdrop").onclick = () => toggleHistory(false);
  document.getElementById("engines-link").onclick = openEnginesModal;
  document.getElementById("close-engines").onclick = () => closeModal("engines-modal");
  document.getElementById("close-preview").onclick = () => closeModal("preview-modal");
  document.getElementById("cmd-btn").onclick = openCmd;
  document.getElementById("cmd-input").oninput = (e) => renderCmd(e.target.value);

  document.querySelectorAll(".modal").forEach((m) => {
    m.onclick = (e) => { if (e.target === m) m.classList.add("hidden"); };
  });
  window.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openCmd(); }
    else if (e.key === "Escape") {
      closeModal("cmd-modal"); closeModal("engines-modal"); closeModal("preview-modal"); toggleHistory(false);
    }
  });

  // Workflows
  document.getElementById("wf-new-btn").onclick = () => {
    state.workflows.push({ id: "wf-" + Date.now(), name: `Workflow ${state.workflows.length + 1}`, desc: "Custom", steps: [{ op: "compress", params: { level: "balanced", target_kb: "" } }] });
    state.activeWf = state.workflows.length - 1;
    saveWorkflows(); renderWorkflowsView();
  };
  document.getElementById("wf-run-btn").onclick = runWorkflow;

  // Signature / watermark image pickers
  document.getElementById("sig-upload-input").onchange = (e) => {
    const f = e.target.files?.[0]; if (!f) return;
    const r = new FileReader();
    r.onload = () => {
      state.signItems.push({ type: "image", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.14, y: 0.65, w: 0.28, h: 0.12, data_url: r.result });
      renderEditorCanvas();
    };
    r.readAsDataURL(f); e.target.value = "";
  };
  document.getElementById("wm-image-input").onchange = (e) => {
    const f = e.target.files?.[0]; if (!f) return;
    const r = new FileReader();
    r.onload = () => { state.watermark.image_data_url = r.result; renderEditor(); };
    r.readAsDataURL(f); e.target.value = "";
  };

  document.getElementById("editor-file-select").onchange = (e) => {
    state.activeFileId = e.target.value; state.pageIndex = 0; state.orgFileId = null; state.inspectCache = null;
    renderEditor();
  };
}

// ─── Navigation ───────────────────────────────────────────────────────────────
function switchView(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.getElementById(`view-${view}`)?.classList.add("active");
  document.querySelectorAll(".nav-link").forEach((l) => l.classList.toggle("active", l.dataset.view === view || (view === "editor" && l.dataset.view === "tools")));
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "convert") renderConvertView();
  if (view === "tools") renderToolsView();
  if (view === "editor") renderEditor();
  if (view === "batch") renderWorkflowsView();
}

function openTool(toolId) {
  if (toolId === "convert") { switchView("convert"); return; }
  state.activeTool = toolId;
  state.lastResult = null;
  if (toolId === "compare") state.compare.lastDiff = null;
  switchView("editor");
}

// ─── Upload ───────────────────────────────────────────────────────────────────
async function uploadBatch(fileList) {
  const arr = Array.from(fileList);
  const totalBytes = arr.reduce((s, f) => s + (f.size || 0), 0);
  const t = toast(`Uploading ${arr.length} file${arr.length > 1 ? "s" : ""} (${fmtBytes(totalBytes)})…`, "info", 0);
  try {
    const recs = await uploadFiles(arr, ({ file, loaded, total, chunk, totalChunks }) => {
      const pct = Math.round((loaded / Math.max(1, total)) * 100);
      t?.update(`Uploading ${file.name} — ${pct}% (${chunk}/${totalChunks})`);
    });
    t?.close();
    addFiles(recs);
    toast(`Added ${recs.length} file${recs.length > 1 ? "s" : ""}`, "ok", 2200);
  } catch (err) {
    t?.close();
    toast(err.message, "error", 5200);
  }
}

function addFiles(recs, silentStay = false) {
  for (const r of recs) {
    state.files.push(r);
    const defaultTarget = (r.targets || [])[0]?.ext || (r.category === "pdf" ? "docx" : "pdf");
    state.queueMap[r.id] = { target: defaultTarget, status: "ready", result: null, error: "" };
  }
  if (!state.activeFileId && state.files[0]) state.activeFileId = state.files[0].id;
  if (!state.compare.file_a && state.files[0]) state.compare.file_a = state.files[0].id;
  if (!state.compare.file_b && state.files[1]) state.compare.file_b = state.files[1].id;
  if (!state.interleave.file_a && state.files[0]) state.interleave.file_a = state.files[0].id;
  if (!state.interleave.file_b && state.files[1]) state.interleave.file_b = state.files[1].id;

  if (silentStay) return;
  if (state.view === "editor") renderEditor();
  else if (state.view === "batch") renderWorkflowsView();
  else renderConvertView();
}

function triggerDl(url, name) {
  const a = document.createElement("a"); a.href = url; if (name) a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}

// ─── 1. CONVERTIO-STYLE HOME QUEUE & FORMAT EXPLORER ──────────────────────────
const FMT_GROUPS = [
  { id: "all", label: "All" },
  { id: "documents", label: "Documents", cats: ["pdf", "document", "text"] },
  { id: "ebooks", label: "Ebooks & Comics", cats: ["ebook"] },
  { id: "images", label: "Images & Icons", cats: ["image"] },
  { id: "audio", label: "Audio", cats: ["audio"] },
  { id: "video", label: "Video", cats: ["video"] },
  { id: "data", label: "Data & Slides", cats: ["spreadsheet", "data", "presentation"] },
  { id: "fonts", label: "Fonts & Subs", cats: ["font", "subtitle"] },
  { id: "archive", label: "Archives", cats: ["archive"] },
];

const FMT_CARDS = [
  { id: "documents", label: "PDF & Documents", cats: ["pdf", "document"] },
  { id: "text", label: "Code & Plain Text", cats: ["text"] },
  { id: "ebook", label: "Ebooks & Comics", cats: ["ebook"] },
  { id: "image", label: "Images & Icons", cats: ["image"] },
  { id: "audio", label: "Audio", cats: ["audio"] },
  { id: "video", label: "Video", cats: ["video"] },
  { id: "spreadsheet", label: "Spreadsheets", cats: ["spreadsheet"] },
  { id: "data", label: "Structured Data", cats: ["data"] },
  { id: "presentation", label: "Presentations", cats: ["presentation"] },
  { id: "subtitle", label: "Subtitles", cats: ["subtitle"] },
  { id: "font", label: "Fonts", cats: ["font"] },
  { id: "archive", label: "Archives", cats: ["archive"] },
];

function renderFormatBrowser() {
  const tabsEl = document.getElementById("fmt-tabs");
  const gridEl = document.getElementById("fmt-grid");
  if (!tabsEl || !gridEl || !state.caps?.supported_input_formats) return;

  tabsEl.innerHTML = FMT_GROUPS.map((g) =>
    `<button type="button" class="tab ${state.fmtCat === g.id ? "active" : ""}" data-fg="${g.id}">${escapeHtml(g.label)}</button>`
  ).join("");
  tabsEl.querySelectorAll("[data-fg]").forEach((b) => {
    b.onclick = () => { state.fmtCat = b.dataset.fg; renderFormatBrowser(); };
  });

  const q = state.fmtQuery.trim().toLowerCase().replace(/^\./, "");
  const grp = FMT_GROUPS.find((g) => g.id === state.fmtCat);
  const allowedCats = grp?.cats || null;
  const srcMap = state.caps.supported_input_formats;

  const cards = [];
  FMT_CARDS.forEach((card) => {
    if (allowedCats && !card.cats.some((c) => allowedCats.includes(c))) return;
    const exts = [...new Set(card.cats.flatMap((c) => srcMap[c] || []))].sort();
    if (!exts.length) return;
    const titleMatch = q && card.label.toLowerCase().includes(q);
    const matching = q ? exts.filter((e) => e.toLowerCase().includes(q) || titleMatch) : exts;
    if (q && !matching.length) return;
    cards.push(`
      <div class="fmt-card">
        <div class="fmt-card-head">
          <strong>${escapeHtml(card.label)}</strong>
          <span class="fmt-count">${matching.length}</span>
        </div>
        <div class="fmt-chips">
          ${matching.map((ext) => `<span class="fmt-chip ${q && ext.toLowerCase().includes(q) ? "hit" : ""}">${escapeHtml(ext)}</span>`).join("")}
        </div>
      </div>`);
  });

  gridEl.innerHTML = cards.join("") || `<div class="hint">No formats match “${escapeHtml(state.fmtQuery)}”.</div>`;
}

function renderGroupedTargetOptions(targets, selectedExt) {
  const groups = new Map();
  targets.forEach((t) => {
    const g = t.group || "Other";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(t);
  });
  if (groups.size <= 1) {
    return targets.map((t) => {
      const txt = t.label ? `${t.ext.toUpperCase()} — ${t.label.replace(new RegExp(`^${t.ext}\\s*`, "i"), "").replace(/^[()—–-]+|[()—–-]+$/g, "").trim()}` : t.ext.toUpperCase();
      return `<option value="${escapeHtml(t.ext)}" ${selectedExt === t.ext ? "selected" : ""}>${escapeHtml(txt || t.ext.toUpperCase())}</option>`;
    }).join("");
  }
  return [...groups.entries()].map(([gName, items]) =>
    `<optgroup label="${escapeHtml(gName)}">` +
    items.map((t) => {
      const clean = (t.label || "").replace(new RegExp(`^${t.ext}\\s*`, "i"), "").replace(/^\((.*)\)$/, "$1").trim();
      const disp = clean ? `${t.ext.toUpperCase()} (${clean})` : t.ext.toUpperCase();
      return `<option value="${escapeHtml(t.ext)}" ${selectedExt === t.ext ? "selected" : ""}>${escapeHtml(disp)}</option>`;
    }).join("") +
    `</optgroup>`
  ).join("");
}

function renderHomeTools() {
  const el = document.getElementById("home-tools-list");
  if (!el) return;
  const picks = ["merge", "split", "compress", "organize", "redact", "sign", "ocr", "compare"];
  el.innerHTML = picks.map((id) => {
    const t = TOOL_MAP[id];
    return `<button type="button" class="flat-tool" data-t="${id}"><span class="ic">${ICONS[t.icon] || ""}</span><span>${escapeHtml(t.name)}</span></button>`;
  }).join("");
  el.querySelectorAll("[data-t]").forEach((b) => b.onclick = () => openTool(b.dataset.t));
}

function renderConvertView() {
  const hero = document.getElementById("conv-hero");
  const wrap = document.getElementById("conv-queue-wrap");
  const hasFiles = state.files.length > 0;
  hero.classList.toggle("compact", hasFiles);
  hero.querySelector(".upload-bar").classList.toggle("hidden", hasFiles);
  wrap.classList.toggle("hidden", !hasFiles);
  if (!hasFiles) return;

  document.getElementById("queue-summary").textContent = `${state.files.length} file${state.files.length === 1 ? "" : "s"}`;
  document.getElementById("merge-all-btn").classList.toggle("hidden", state.files.length < 2);

  // Common targets for "Convert all to"
  const sets = state.files.map((f) => new Set((f.targets || []).map((t) => t.ext)));
  const common = [...sets[0]].filter((ext) => sets.every((s) => s.has(ext)));
  const bulkWrap = document.getElementById("bulk-target-wrap");
  const bulkSel = document.getElementById("bulk-target-select");
  if (state.files.length > 1 && common.length) {
    bulkWrap.classList.remove("hidden");
    bulkSel.innerHTML = `<option value="">Choose…</option>` + common.map((ext) => `<option value="${ext}">${ext.toUpperCase()}</option>`).join("");
    bulkSel.onchange = () => {
      if (!bulkSel.value) return;
      state.files.forEach((f) => {
        if (!state.queueMap[f.id]) state.queueMap[f.id] = {};
        state.queueMap[f.id].target = bulkSel.value;
        state.queueMap[f.id].status = "ready";
      });
      renderConvertView();
    };
  } else {
    bulkWrap.classList.add("hidden");
  }

  const list = document.getElementById("conv-rows");
  list.innerHTML = state.files.map((f) => {
    const q = state.queueMap[f.id] || { target: (f.targets || [])[0]?.ext || "pdf", status: "ready" };
    const targets = f.targets || [{ ext: "zip", label: "ZIP", group: "Archives" }];
    let statusHtml = `<span class="q-status ready">READY</span>`;
    if (q.status === "busy") statusHtml = `<span class="q-status busy">CONVERTING…</span>`;
    else if (q.status === "done" && q.result) {
      const pct = q.result.delta_pct;
      statusHtml = `<span class="q-status done">DONE${pct > 0 ? ` −${pct}%` : ""}</span>`;
    } else if (q.status === "err") statusHtml = `<span class="q-status err" title="${escapeHtml(q.error)}">FAILED</span>`;

    return `<div class="q-row" data-id="${f.id}">
      <div class="q-file">
        <span class="ext ${f.category === "pdf" ? "pdf" : ""}">${escapeHtml(f.ext || "file")}</span>
        <div style="min-width:0">
          <div class="q-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</div>
          <div class="q-meta">${escapeHtml(describeFileMeta(f))}${q.status === "done" && q.result ? ` → ${fmtBytes(q.result.size)}` : ""}</div>
          ${q.status === "err" && q.error ? `<div class="q-meta text-red" style="margin-top:2px;white-space:normal">${escapeHtml(q.error)}</div>` : ""}
        </div>
      </div>
      <div class="q-to">
        <span>to</span>
        <select class="select select-sm" data-tgt="${f.id}" ${q.status === "busy" ? "disabled" : ""}>
          ${renderGroupedTargetOptions(targets, q.target)}
        </select>
      </div>
      <div>${statusHtml}</div>
      <div class="q-actions">
        ${q.status === "done" && q.result
          ? `<a class="btn btn-red btn-sm" href="${q.result.download_url}" download="${escapeHtml(q.result.name)}">Download</a>`
          : (f.category === "pdf" ? `<button type="button" class="btn btn-outline btn-sm" data-edit="${f.id}">Edit</button>` : "")}
        <button type="button" class="icon-x" data-rm="${f.id}" title="Remove">×</button>
      </div>
    </div>`;
  }).join("");

  list.querySelectorAll("[data-tgt]").forEach((sel) => {
    sel.onchange = () => {
      const id = sel.dataset.tgt;
      state.queueMap[id].target = sel.value;
      state.queueMap[id].status = "ready";
      state.queueMap[id].result = null;
      renderConvertView();
    };
  });
  list.querySelectorAll("[data-edit]").forEach((b) => {
    b.onclick = () => { state.activeFileId = b.dataset.edit; state.orgFileId = null; openTool("organize"); };
  });
  list.querySelectorAll("[data-rm]").forEach((b) => {
    b.onclick = () => {
      const id = b.dataset.rm;
      state.files = state.files.filter((f) => f.id !== id);
      delete state.queueMap[id];
      if (state.activeFileId === id) state.activeFileId = state.files[0]?.id || null;
      renderConvertView();
    };
  });
}

async function runConvertQueue() {
  const btn = document.getElementById("convert-all-btn");
  if (!state.files.length) return;
  btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Converting…`;
  try {
    for (const f of state.files) {
      const q = state.queueMap[f.id] || (state.queueMap[f.id] = { target: (f.targets || [])[0]?.ext || "pdf", status: "ready" });
      if (q.status === "done" && q.result) continue;
      q.status = "busy"; q.error = "";
      renderConvertView();
      try {
        const res = await apiJson("/api/convert", {
          method: "POST",
          body: { file_id: f.id, target_ext: q.target, options: state.convOpts },
        });
        q.status = "done"; q.result = res;
        await recordOutput(res);
      } catch (err) {
        q.status = "err"; q.error = err.message;
        toast(`${f.name}: ${err.message}`, "error", 4800);
      }
      renderConvertView();
    }
  } finally {
    btn.disabled = false; btn.textContent = "Convert →";
  }
}

// ─── 2. ALL TOOLS VIEW ────────────────────────────────────────────────────────
function renderToolsView() {
  const tabs = document.getElementById("tools-tabs");
  const grid = document.getElementById("tools-grid");
  tabs.innerHTML = TOOL_CATEGORIES.map((c) => `<button type="button" class="tab ${state.dirCat === c.id ? "active" : ""}" data-cat="${c.id}">${c.label}</button>`).join("");
  tabs.querySelectorAll(".tab").forEach((b) => b.onclick = () => { state.dirCat = b.dataset.cat; renderToolsView(); });

  const q = state.dirQuery.trim().toLowerCase();
  const items = TOOLS.filter((t) => (state.dirCat === "all" || t.category === state.dirCat) && (!q || `${t.name} ${t.desc} ${t.keywords}`.toLowerCase().includes(q)));
  grid.innerHTML = items.map((t) => `
    <button type="button" class="dir-item" data-t="${t.id}">
      <span class="dir-ic">${ICONS[t.icon] || ""}</span>
      <div><strong>${escapeHtml(t.name)}</strong><span>${escapeHtml(t.desc)}</span></div>
    </button>`).join("") || `<span class="hint">No matching tools.</span>`;
  grid.querySelectorAll("[data-t]").forEach((b) => b.onclick = () => openTool(b.dataset.t));
}

// ─── 3. FOCUSED TOOL EDITOR ───────────────────────────────────────────────────
function syncOrgPages(file) {
  if (!file) return;
  if (state.orgFileId === file.id && state.orgPages.length) return;
  const n = file.meta?.page_count || 1;
  state.orgFileId = file.id;
  state.orgPages = Array.from({ length: n }, (_, i) => ({ type: "page", index: i, rotate: 0, uid: `${file.id}_${i}` }));
}

async function ensureInspect(file) {
  if (!file || file.category !== "pdf") return null;
  if (state.inspectFileId === file.id && state.inspectCache) return state.inspectCache;
  try {
    const info = await apiJson(`/api/pdf/inspect/${file.id}`, { method: "POST", body: {} });
    state.inspectFileId = file.id; state.inspectCache = info;
    state.metaDraft = { title: info.metadata?.title || "", author: info.metadata?.author || "", subject: info.metadata?.subject || "", keywords: info.metadata?.keywords || "" };
    state.tocDraft = (info.toc || []).map((t) => ({ ...t }));
    state.formValues = {};
    (info.form_fields || []).forEach((w) => { state.formValues[w.name] = w.value; });
    return info;
  } catch (e) { toast(e.message, "error"); return null; }
}

function renderEditor() {
  const tool = TOOL_MAP[state.activeTool] || TOOLS[0];
  document.getElementById("editor-title").textContent = tool.name;

  const sel = document.getElementById("editor-file-select");
  if (state.files.length > 0 && !["merge", "images_to_pdf", "compare", "interleave", "markup_to_pdf"].includes(tool.id)) {
    sel.classList.remove("hidden");
    sel.innerHTML = state.files.map((f) => `<option value="${f.id}" ${f.id === state.activeFileId ? "selected" : ""}>${escapeHtml(f.name)}</option>`).join("");
  } else {
    sel.classList.add("hidden");
  }

  const runBtn = document.getElementById("editor-run-btn");
  runBtn.classList.toggle("hidden", tool.id === "inspect");
  runBtn.disabled = state.busy;
  runBtn.innerHTML = state.busy ? `<span class="spinner"></span> Working…` : actionLabel(tool.id);

  renderResultBar(document.getElementById("editor-result"), state.lastResult, true);
  renderEditorCanvas();
  renderEditorSide();
}

function actionLabel(id) {
  const map = {
    organize: "Save PDF", split: "Split PDF", merge: "Merge PDF", interleave: "Interleave",
    compress: "Compress", repair: "Repair PDF", color: "Apply", watermark: "Apply watermark",
    page_numbers: "Add numbers", header_footer: "Apply", sign: "Save signed PDF",
    redact: "Redact & Save", crop: "Crop PDF", resize: "Resize PDF", nup: "Create layout",
    protect: "Encrypt PDF", unlock: "Unlock PDF", sanitize: "Sanitize PDF", flatten: "Flatten PDF",
    metadata: "Save metadata", forms: "Save form", ocr: "Run OCR", extract_tables: "Extract tables",
    pdf_to_markdown: "Export Markdown", extract_images: "Extract images", pdf_to_images: "Export images",
    compare: "Compare", images_to_pdf: "Create PDF", markup_to_pdf: "Generate PDF",
  };
  return map[id] || "Run";
}

function renderResultBar(el, res, showChain) {
  if (!res) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const pct = res.delta_pct;
  const delta = pct > 0 ? ` (−${pct}%)` : "";
  el.innerHTML = `
    <div class="result-bar-info">
      <strong>Ready:</strong>
      <span class="truncate" style="max-width:260px">${escapeHtml(res.name)}</span>
      <span class="mono muted" style="font-size:12px">${fmtBytes(res.source_bytes)} → ${fmtBytes(res.size)}${delta} · ${res.elapsed_ms || 0} ms</span>
    </div>
    <div class="result-bar-actions">
      <button type="button" class="btn btn-outline btn-sm" id="rb-prev">Preview</button>
      ${showChain ? `<button type="button" class="btn btn-outline btn-sm" id="rb-chain">Edit next</button>` : ""}
      <a class="btn btn-red btn-sm" href="${res.download_url}" download="${escapeHtml(res.name)}">Download</a>
    </div>`;
  el.querySelector("#rb-prev").onclick = () => openPreview(res);
  el.querySelector("#rb-chain")?.addEventListener("click", async () => {
    try {
      const p = await apiJson(`/api/promote/${res.id}`, { method: "POST" });
      addFiles([p.file], true);
      state.activeFileId = p.file.id;
      state.orgFileId = null; state.inspectCache = null; state.lastResult = null;
      renderEditor();
      toast(`Loaded ${p.file.name}`, "ok", 2000);
    } catch (e) { toast(e.message, "error"); }
  });
}

function renderEditorCanvas() {
  const stage = document.getElementById("editor-stage");
  const tb = document.getElementById("editor-toolbar");
  const tool = TOOL_MAP[state.activeTool] || TOOLS[0];
  const file = currentFile();

  if (tool.id === "markup_to_pdf") {
    tb.innerHTML = `<span class="hint">${state.markup.source_type === "markdown" ? "Markdown" : "HTML"} editor</span>`;
    stage.innerHTML = `<div class="panel"><textarea id="mk-ta" class="textarea" style="min-height:460px">${escapeHtml(state.markup.content)}</textarea></div>`;
    stage.querySelector("#mk-ta").oninput = (e) => { state.markup.content = e.target.value; };
    return;
  }

  if (!file) {
    tb.innerHTML = "";
    stage.innerHTML = `<div class="panel" style="text-align:center;padding:48px 20px">
      <p style="margin:0 0 14px" class="muted">Select a file to use <strong>${escapeHtml(tool.name)}</strong>.</p>
      <button type="button" class="btn btn-red" id="ed-pick">Choose Files</button>
    </div>`;
    stage.querySelector("#ed-pick").onclick = () => document.getElementById("file-input").click();
    return;
  }

  if (tool.id === "merge" || tool.id === "images_to_pdf") {
    const list = tool.id === "images_to_pdf" ? state.files.filter((f) => f.category === "image") : state.files;
    renderReorderFileGrid({
      stage, toolbar: tb, files: list,
      onReorder: (action, idA, idB) => {
        if (action === "remove") {
          state.files = state.files.filter((f) => f.id !== idA);
          delete state.queueMap[idA];
          if (state.activeFileId === idA) state.activeFileId = state.files[0]?.id || null;
        } else if (action === "swap") {
          const ia = state.files.findIndex((f) => f.id === idA);
          const ib = state.files.findIndex((f) => f.id === idB);
          if (ia >= 0 && ib >= 0) [state.files[ia], state.files[ib]] = [state.files[ib], state.files[ia]];
        } else if (action === "moveTo") {
          const ia = state.files.findIndex((f) => f.id === idA);
          const ib = state.files.findIndex((f) => f.id === idB);
          if (ia >= 0 && ib >= 0) {
            const [moved] = state.files.splice(ia, 1);
            state.files.splice(ib, 0, moved);
          }
        }
        renderEditor();
      },
    });
    return;
  }

  if (tool.id === "compare") {
    tb.innerHTML = `<span class="hint">Visual pixel + text comparison</span>`;
    if (state.compare.lastDiff) { renderDiffPanel(stage, state.compare.lastDiff); return; }
    const fa = state.files.find((f) => f.id === state.compare.file_a);
    const fb = state.files.find((f) => f.id === state.compare.file_b);
    stage.innerHTML = `<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;width:100%;max-width:900px">
      <div class="panel" style="text-align:center;padding:14px"><div class="hint mono" style="margin-bottom:8px">A: ${escapeHtml(fa?.name || "—")}</div>${fa ? `<img src="/api/render/${fa.id}/page/0?width=400" style="max-width:100%;border:1px solid var(--border)" />` : `<div class="hint" style="padding:48px">Choose Doc A</div>`}</div>
      <div class="panel" style="text-align:center;padding:14px"><div class="hint mono" style="margin-bottom:8px">B: ${escapeHtml(fb?.name || "—")}</div>${fb ? `<img src="/api/render/${fb.id}/page/0?width=400" style="max-width:100%;border:1px solid var(--border)" />` : `<div class="hint" style="padding:48px">Add a 2nd PDF</div>`}</div>
    </div>`;
    return;
  }

  if (["inspect", "sanitize", "metadata", "forms"].includes(tool.id)) {
    tb.innerHTML = `<span class="hint">${escapeHtml(file.name)}</span>`;
    stage.innerHTML = `<div class="panel"><span class="spinner dark"></span></div>`;
    ensureInspect(file).then((info) => {
      if (!info) return;
      if (tool.id === "metadata") renderMetadataPanel(stage, info);
      else if (tool.id === "forms") renderFormPanel(stage, info);
      else renderInspectPanel(stage, info);
    });
    return;
  }

  if (file.category !== "pdf" && !(tool.id === "ocr" && file.category === "image")) {
    tb.innerHTML = "";
    stage.innerHTML = `<div class="panel" style="text-align:center;padding:40px">
      <p style="margin:0 0 12px"><strong>${escapeHtml(file.name)}</strong> is not a PDF.</p>
      <button type="button" class="btn btn-red" id="ed-to-pdf">Convert to PDF first</button>
    </div>`;
    stage.querySelector("#ed-to-pdf").onclick = async () => {
      try {
        const res = await apiJson("/api/convert", { method: "POST", body: { file_id: file.id, target_ext: "pdf" } });
        const p = await apiJson(`/api/promote/${res.id}`, { method: "POST" });
        addFiles([p.file], true); state.activeFileId = p.file.id; renderEditor();
      } catch (e) { toast(e.message, "error"); }
    };
    return;
  }

  syncOrgPages(file);

  if (tool.id === "organize" || tool.id === "split") {
    renderPageGrid({
      stage, toolbar: tb, file, pages: state.orgPages, mode: tool.id,
      selectedSet: state.splitSelected, splitCuts: state.splitCuts,
      onUpdate: (kind) => {
        if (kind === "reset") { state.orgFileId = null; syncOrgPages(file); }
        else if (kind === "cuts" && state.splitCuts.size > 0) {
          const cuts = [...state.splitCuts].sort((a, b) => a - b);
          const g = []; let s = 1;
          cuts.forEach((c) => { g.push(`${s}-${c + 1}`); s = c + 2; });
          g.push(`${s}-${state.orgPages.length}`);
          state.splitRanges = g.join(", "); state.splitMode = "ranges";
        } else if (kind === "selection" && state.splitSelected.size > 0) {
          state.splitRanges = [...state.splitSelected].sort((a, b) => a - b).map((i) => i + 1).join(", ");
          state.splitMode = "single";
        }
        renderEditorCanvas(); renderEditorSide();
      },
    });
    return;
  }

  renderSinglePage({
    stage, toolbar: tb, file, pageIndex: state.pageIndex, totalPages: file.meta?.page_count || 1,
    onPageChange: (p) => { state.pageIndex = p; renderEditorCanvas(); },
    setup: (overlay, extra) => {
      if (tool.id === "sign") {
        extra.innerHTML = `<span class="hint">${state.signItems.length} placed · drag to move</span>`;
        renderPlacedItems(overlay, state.signItems, state.pageIndex, renderEditorCanvas);
      } else if (tool.id === "redact") {
        extra.innerHTML = `<span class="hint">Drag box to redact (${state.redactBoxes.length})</span>${state.redactBoxes.length ? `<button type="button" class="btn btn-ghost btn-sm text-red" id="clr-red">Clear</button>` : ""}`;
        extra.querySelector("#clr-red")?.addEventListener("click", () => { state.redactBoxes = []; renderEditorCanvas(); });
        attachRedactionBoxes(overlay, state.redactBoxes, state.pageIndex, state.redactFill, renderEditorCanvas);
      } else if (tool.id === "crop") {
        extra.innerHTML = `<span class="hint mono">${Math.round(state.crop.box.w * 100)}% × ${Math.round(state.crop.box.h * 100)}%</span>`;
        attachCropBox(overlay, state.crop.box, renderEditorCanvas);
      } else if (tool.id === "watermark") {
        extra.innerHTML = `<span class="hint">Live preview</span>`;
        renderWatermarkPreview(overlay, state.watermark);
      }
    },
  });
}

function renderMetadataPanel(stage, info) {
  const m = state.metaDraft || {};
  stage.innerHTML = `<div class="panel">
    <div class="field-row">
      <div class="field"><label class="field-label">Title</label><input class="input" id="m-title" value="${escapeHtml(m.title)}" /></div>
      <div class="field"><label class="field-label">Author</label><input class="input" id="m-author" value="${escapeHtml(m.author)}" /></div>
    </div>
    <div class="field-row">
      <div class="field"><label class="field-label">Subject</label><input class="input" id="m-subj" value="${escapeHtml(m.subject)}" /></div>
      <div class="field"><label class="field-label">Keywords</label><input class="input" id="m-kw" value="${escapeHtml(m.keywords)}" /></div>
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin:14px 0 8px">
      <strong style="font-size:13px">Bookmarks</strong>
      <button type="button" class="btn btn-outline btn-sm" id="add-bm">+ Add</button>
    </div>
    <div id="bm-rows"></div>
  </div>`;
  [["#m-title", "title"], ["#m-author", "author"], ["#m-subj", "subject"], ["#m-kw", "keywords"]].forEach(([s, k]) => {
    stage.querySelector(s).oninput = (e) => { state.metaDraft[k] = e.target.value; };
  });
  const draw = () => {
    const c = stage.querySelector("#bm-rows");
    c.innerHTML = state.tocDraft.map((t, i) => `
      <div style="display:grid;grid-template-columns:60px 1fr 68px 28px;gap:6px;margin-bottom:6px">
        <select class="select" data-i="${i}" data-k="level">${[1, 2, 3].map((l) => `<option value="${l}" ${Number(t.level) === l ? "selected" : ""}>L${l}</option>`).join("")}</select>
        <input class="input" data-i="${i}" data-k="title" value="${escapeHtml(t.title)}" />
        <input class="input mono" type="number" min="1" max="${info.page_count}" data-i="${i}" data-k="page" value="${t.page}" />
        <button type="button" class="icon-x" data-del="${i}">×</button>
      </div>`).join("") || `<span class="hint">None</span>`;
    c.querySelectorAll("input,select").forEach((el) => el.oninput = () => { state.tocDraft[Number(el.dataset.i)][el.dataset.k] = el.dataset.k === "title" ? el.value : Number(el.value); });
    c.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { state.tocDraft.splice(Number(b.dataset.del), 1); draw(); });
  };
  draw();
  stage.querySelector("#add-bm").onclick = () => { state.tocDraft.push({ level: 1, title: `Section ${state.tocDraft.length + 1}`, page: 1 }); draw(); };
}

function renderFormPanel(stage, info) {
  const fields = info.form_fields || [];
  if (!fields.length) { stage.innerHTML = `<div class="panel" style="text-align:center;padding:36px"><span class="muted">No interactive form fields in this PDF. Use <strong>Sign &amp; Stamp</strong> to add text.</span></div>`; return; }
  stage.innerHTML = `<div class="panel">${fields.map((f) => f.type === "CheckBox"
    ? `<label class="check"><input type="checkbox" data-fn="${escapeHtml(f.name)}" ${state.formValues[f.name] ? "checked" : ""} /> ${escapeHtml(f.name)}</label>`
    : `<div class="field"><label class="field-label"><span>${escapeHtml(f.name)}</span><span class="hint">p.${f.page}</span></label><input class="input" data-fn="${escapeHtml(f.name)}" value="${escapeHtml(state.formValues[f.name] ?? "")}" /></div>`).join("")}</div>`;
  stage.querySelectorAll("[data-fn]").forEach((el) => el.oninput = () => { state.formValues[el.dataset.fn] = el.type === "checkbox" ? el.checked : el.value; });
}

// ─── Minimal Tool Inspector Sidebar ───────────────────────────────────────────
function renderEditorSide() {
  const side = document.getElementById("editor-side");
  const id = state.activeTool;
  side.innerHTML = `<h4>Options</h4><div id="side-fields"></div>`;
  const box = side.querySelector("#side-fields");

  if (id === "compress") {
    box.innerHTML = `
      <div class="preset-grid">
        ${[["lossless", "Lossless", "Full DPI"], ["quality", "High", "220 DPI"], ["balanced", "Balanced", "144 DPI"], ["extreme", "Max", "72 DPI"]]
          .map(([k, a, b]) => `<button type="button" class="preset ${state.compress.level === k && !state.compress.target_kb ? "active" : ""}" data-l="${k}"><strong>${a}</strong><span>${b}</span></button>`).join("")}
      </div>
      <div class="field"><label class="field-label">Target max size (KB)</label><input class="input mono" type="number" id="c-kb" placeholder="Optional, e.g. 200" value="${escapeHtml(state.compress.target_kb)}" /></div>
      <label class="check"><input type="checkbox" id="c-gray" ${state.compress.grayscale ? "checked" : ""} /> Grayscale</label>
      <label class="check"><input type="checkbox" id="c-strip" ${state.compress.strip_metadata ? "checked" : ""} /> Strip metadata</label>`;
    box.querySelectorAll("[data-l]").forEach((b) => b.onclick = () => { state.compress.level = b.dataset.l; state.compress.target_kb = ""; renderEditorSide(); });
    box.querySelector("#c-kb").oninput = (e) => { state.compress.target_kb = e.target.value; };
    box.querySelector("#c-gray").onchange = (e) => { state.compress.grayscale = e.target.checked; };
    box.querySelector("#c-strip").onchange = (e) => { state.compress.strip_metadata = e.target.checked; };
  } else if (id === "organize") {
    box.innerHTML = `<p class="hint" style="margin:0 0 10px">Drag cards or click <strong>←</strong> / <strong>→</strong> to reorder pages. Rotate, duplicate, or delete individually.</p><div class="stat"><span>Total pages</span><strong>${state.orgPages.length}</strong></div>`;
  } else if (id === "split") {
    box.innerHTML = `
      <div class="field"><label class="field-label">Mode</label>
        <select class="select" id="s-mode">
          <option value="ranges" ${state.splitMode === "ranges" ? "selected" : ""}>By ranges (→ ZIP)</option>
          <option value="single" ${state.splitMode === "single" ? "selected" : ""}>Extract selected (1 PDF)</option>
          <option value="every" ${state.splitMode === "every" ? "selected" : ""}>Every N pages (→ ZIP)</option>
          <option value="each" ${state.splitMode === "each" ? "selected" : ""}>Each page separate (→ ZIP)</option>
          <option value="bookmarks" ${state.splitMode === "bookmarks" ? "selected" : ""}>By bookmarks</option>
        </select>
      </div>
      ${["ranges", "single"].includes(state.splitMode) ? `<div class="field"><label class="field-label">Pages / ranges</label><input class="input mono" id="s-rng" placeholder="1-3, 4-5, 6-end" value="${escapeHtml(state.splitRanges)}" /></div>` : ""}
      ${state.splitMode === "every" ? `<div class="field"><label class="field-label">Pages per file</label><input class="input mono" type="number" min="1" id="s-n" value="${state.splitEveryN}" /></div>` : ""}`;
    box.querySelector("#s-mode").onchange = (e) => { state.splitMode = e.target.value; renderEditorSide(); };
    box.querySelector("#s-rng")?.addEventListener("input", (e) => { state.splitRanges = e.target.value; });
    box.querySelector("#s-n")?.addEventListener("input", (e) => { state.splitEveryN = Number(e.target.value) || 1; });
  } else if (id === "merge") {
    box.innerHTML = `
      <div class="field"><label class="field-label">Output filename</label><input class="input" id="mg-name" value="${escapeHtml(state.merge.output_name)}" /></div>
      <div class="field"><label class="field-label">Page size</label><select class="select" id="mg-sz"><option value="">Keep original</option><option value="a4">A4</option><option value="letter">Letter</option></select></div>
      <label class="check"><input type="checkbox" id="mg-bm" ${state.merge.add_bookmarks ? "checked" : ""} /> Add bookmarks per file</label>`;
    box.querySelector("#mg-name").oninput = (e) => { state.merge.output_name = e.target.value; };
    box.querySelector("#mg-sz").value = state.merge.normalize_size;
    box.querySelector("#mg-sz").onchange = (e) => { state.merge.normalize_size = e.target.value; };
    box.querySelector("#mg-bm").onchange = (e) => { state.merge.add_bookmarks = e.target.checked; };
  } else if (id === "watermark") {
    const w = state.watermark;
    box.innerHTML = `
      <div class="field"><label class="field-label">Text</label><input class="input" id="w-txt" value="${escapeHtml(w.text)}" /></div>
      <div class="field-row">
        <div class="field"><label class="field-label">Color</label><input type="color" id="w-clr" value="${escapeHtml(w.color)}" /></div>
        <div class="field"><label class="field-label">Layer</label><select class="select" id="w-lay"><option value="over" ${w.layer === "over" ? "selected" : ""}>Over</option><option value="under" ${w.layer === "under" ? "selected" : ""}>Behind</option></select></div>
      </div>
      <div class="field"><label class="field-label"><span>Opacity</span><span class="mono" id="w-op-v">${Math.round(w.opacity * 100)}%</span></label><input type="range" min="0.05" max="0.95" step="0.01" id="w-op" value="${w.opacity}" /></div>
      <div class="field"><label class="field-label"><span>Size</span><span class="mono" id="w-fs-v">${w.font_size}pt</span></label><input type="range" min="16" max="110" id="w-fs" value="${w.font_size}" /></div>
      <div class="field"><label class="field-label"><span>Angle</span><span class="mono" id="w-rot-v">${w.rotation}°</span></label><input type="range" min="-90" max="90" id="w-rot" value="${w.rotation}" /></div>
      <label class="check"><input type="checkbox" id="w-tile" ${w.tiled ? "checked" : ""} /> Tiled grid</label>
      <div class="field"><label class="field-label">Page range</label><input class="input mono" id="w-rng" placeholder="All pages" value="${escapeHtml(w.page_range)}" /></div>
      <button type="button" class="btn btn-outline btn-sm" style="width:100%" id="w-img">${w.image_data_url ? "Replace logo" : "Use image logo"}</button>
      ${w.image_data_url ? `<button type="button" class="btn btn-ghost btn-sm text-red" style="width:100%;margin-top:4px" id="w-img-clr">Remove logo</button>` : ""}`;
    box.querySelector("#w-txt").oninput = (e) => { w.text = e.target.value; renderEditorCanvas(); };
    box.querySelector("#w-clr").oninput = (e) => { w.color = e.target.value; renderEditorCanvas(); };
    box.querySelector("#w-lay").onchange = (e) => { w.layer = e.target.value; };
    box.querySelector("#w-op").oninput = (e) => { w.opacity = Number(e.target.value); box.querySelector("#w-op-v").textContent = `${Math.round(w.opacity * 100)}%`; renderEditorCanvas(); };
    box.querySelector("#w-fs").oninput = (e) => { w.font_size = Number(e.target.value); box.querySelector("#w-fs-v").textContent = `${w.font_size}pt`; renderEditorCanvas(); };
    box.querySelector("#w-rot").oninput = (e) => { w.rotation = Number(e.target.value); box.querySelector("#w-rot-v").textContent = `${w.rotation}°`; renderEditorCanvas(); };
    box.querySelector("#w-tile").onchange = (e) => { w.tiled = e.target.checked; renderEditorCanvas(); };
    box.querySelector("#w-rng").oninput = (e) => { w.page_range = e.target.value; };
    box.querySelector("#w-img").onclick = () => document.getElementById("wm-image-input").click();
    box.querySelector("#w-img-clr")?.addEventListener("click", () => { w.image_data_url = ""; renderEditor(); });
  } else if (id === "sign") {
    box.innerHTML = `
      <div class="segmented">
        <button type="button" class="${state.sigMode === "draw" ? "active" : ""}" data-m="draw">Draw</button>
        <button type="button" class="${state.sigMode === "type" ? "active" : ""}" data-m="type">Type</button>
        <button type="button" class="${state.sigMode === "upload" ? "active" : ""}" data-m="upload">Image</button>
      </div>
      ${state.sigMode === "draw" ? `<div class="sig-box"><canvas id="sig-canvas" width="260" height="120"></canvas></div><div style="display:flex;gap:6px;margin-bottom:10px"><button type="button" class="btn btn-dark btn-sm" style="flex:1" id="sig-add">Place</button><button type="button" class="btn btn-outline btn-sm" id="sig-clr">Clear</button></div>` : ""}
      ${state.sigMode === "type" ? `<input class="input" id="sig-t" value="${escapeHtml(state.sigTypedText)}" style="margin-bottom:6px" /><button type="button" class="btn btn-dark btn-sm" style="width:100%;margin-bottom:10px" id="sig-t-add">Place</button>` : ""}
      ${state.sigMode === "upload" ? `<button type="button" class="btn btn-outline btn-sm" style="width:100%;margin-bottom:10px" id="sig-up">Choose image</button>` : ""}
      <div class="field-row">
        <div class="field"><label class="field-label">Color</label><input type="color" id="sig-c" value="${escapeHtml(state.sigColor)}" /></div>
        <label class="check" style="padding-top:16px"><input type="checkbox" id="sig-all" ${state.signApplyAll ? "checked" : ""} /> All pages</label>
      </div>
      <div class="field-label" style="margin:6px 0">Stamps</div>
      <div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:10px">
        ${["APPROVED", "CONFIDENTIAL", "DRAFT", "PAID", "FINAL", "VOID"].map((s) => `<button type="button" class="btn btn-outline btn-sm" data-st="${s}">${s}</button>`).join("")}
      </div>
      <div style="display:flex;gap:6px">
        <button type="button" class="btn btn-outline btn-sm" style="flex:1" id="add-note">+ Text</button>
        <button type="button" class="btn btn-outline btn-sm" style="flex:1" id="add-hl">+ Highlight</button>
      </div>`;
    box.querySelectorAll("[data-m]").forEach((b) => b.onclick = () => { state.sigMode = b.dataset.m; renderEditorSide(); });
    box.querySelector("#sig-c").oninput = (e) => { state.sigColor = e.target.value; };
    box.querySelector("#sig-all").onchange = (e) => { state.signApplyAll = e.target.checked; };
    box.querySelector("#sig-up")?.addEventListener("click", () => document.getElementById("sig-upload-input").click());
    box.querySelectorAll("[data-st]").forEach((b) => b.onclick = () => {
      state.signItems.push({ type: "stamp", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.56, y: 0.1, w: 0.28, h: 0.07, label: b.dataset.st, color: ["APPROVED", "PAID"].includes(b.dataset.st) ? "#15803d" : "#dc2626" });
      renderEditorCanvas();
    });
    box.querySelector("#add-note").onclick = () => {
      const txt = prompt("Text to place:", "Verified"); if (!txt) return;
      state.signItems.push({ type: "text", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.12, y: 0.2, w: 0.36, h: 0.06, text: txt, font_size: 13, color: state.sigColor });
      renderEditorCanvas();
    };
    box.querySelector("#add-hl").onclick = () => {
      state.signItems.push({ type: "highlight", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.12, y: 0.3, w: 0.45, h: 0.04, color: "#facc15", opacity: 0.32 });
      renderEditorCanvas();
    };
    box.querySelector("#sig-t")?.addEventListener("input", (e) => { state.sigTypedText = e.target.value; });
    box.querySelector("#sig-t-add")?.addEventListener("click", () => {
      const c = document.createElement("canvas"); c.width = 480; c.height = 140;
      const ctx = c.getContext("2d"); ctx.font = "600 72px Caveat, cursive, serif"; ctx.fillStyle = state.sigColor; ctx.textBaseline = "middle";
      ctx.fillText(state.sigTypedText || "Signature", 18, 72);
      state.signItems.push({ type: "image", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.1, y: 0.72, w: 0.32, h: 0.1, data_url: c.toDataURL("image/png") });
      renderEditorCanvas();
    });
    if (state.sigMode === "draw") setupSigPad(box);
  } else if (id === "redact") {
    const pats = state.caps?.redaction_patterns || ["email", "phone", "ssn", "credit_card", "url", "ipv4", "date"];
    box.innerHTML = `
      <p class="hint" style="margin:0 0 10px">Permanently removes underlying text &amp; pixels.</p>
      <div class="field"><label class="field-label">Keywords (comma-separated)</label><input class="input" id="r-kw" value="${escapeHtml(state.redactKeywords)}" /></div>
      <div class="field-label" style="margin-bottom:4px">Auto-detect</div>
      <div style="display:grid;grid-template-columns:1fr 1fr;margin-bottom:10px">
        ${pats.map((p) => `<label class="check" style="font-size:12px"><input type="checkbox" data-p="${p}" ${state.redactPatterns.includes(p) ? "checked" : ""} /> ${p}</label>`).join("")}
      </div>
      <div class="field"><label class="field-label">Custom regex</label><input class="input mono" id="r-rx" value="${escapeHtml(state.redactCustomRegex)}" /></div>
      <div class="field"><label class="field-label">Box color</label><input type="color" id="r-c" value="${escapeHtml(state.redactFill)}" /></div>`;
    box.querySelector("#r-kw").oninput = (e) => { state.redactKeywords = e.target.value; };
    box.querySelector("#r-rx").oninput = (e) => { state.redactCustomRegex = e.target.value; };
    box.querySelector("#r-c").oninput = (e) => { state.redactFill = e.target.value; renderEditorCanvas(); };
    box.querySelectorAll("[data-p]").forEach((cb) => cb.onchange = () => {
      const p = cb.dataset.p;
      state.redactPatterns = cb.checked ? [...new Set([...state.redactPatterns, p])] : state.redactPatterns.filter((x) => x !== p);
    });
  } else if (id === "crop") {
    box.innerHTML = `
      <div class="segmented">
        <button type="button" class="${state.crop.mode === "box" ? "active" : ""}" data-c="box">Box</button>
        <button type="button" class="${state.crop.mode === "auto" ? "active" : ""}" data-c="auto">Auto-trim</button>
        <button type="button" class="${state.crop.mode === "margins" ? "active" : ""}" data-c="margins">Margins</button>
      </div>
      ${state.crop.mode !== "box" ? `<div class="field"><label class="field-label">Margin (mm)</label><input class="input mono" type="number" id="cr-mm" value="${state.crop.margin_mm}" /></div>` : `<p class="hint">Drag across the page preview.</p>`}
      <div class="field"><label class="field-label">Apply to</label><select class="select" id="cr-par"><option value="all">All pages</option><option value="odd">Odd</option><option value="even">Even</option></select></div>`;
    box.querySelectorAll("[data-c]").forEach((b) => b.onclick = () => { state.crop.mode = b.dataset.c; renderEditorSide(); });
    box.querySelector("#cr-mm")?.addEventListener("input", (e) => { state.crop.margin_mm = Number(e.target.value) || 0; });
    box.querySelector("#cr-par").value = state.crop.apply_parity;
    box.querySelector("#cr-par").onchange = (e) => { state.crop.apply_parity = e.target.value; };
  } else if (id === "page_numbers") {
    const n = state.nums;
    box.innerHTML = `
      <div class="field"><label class="field-label">Format ({n}, {total})</label><input class="input mono" id="n-f" value="${escapeHtml(n.fmt)}" /></div>
      <div class="field"><label class="field-label">Bates prefix</label><input class="input mono" id="n-b" placeholder="e.g. EXH-" value="${escapeHtml(n.bates_prefix)}" /></div>
      <div class="field"><label class="field-label">Position</label><select class="select" id="n-p">${["bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left"].map((p) => `<option value="${p}" ${n.position === p ? "selected" : ""}>${p}</option>`).join("")}</select></div>
      <label class="check"><input type="checkbox" id="n-s" ${n.skip_first ? "checked" : ""} /> Skip cover page</label>`;
    box.querySelector("#n-f").oninput = (e) => { n.fmt = e.target.value; };
    box.querySelector("#n-b").oninput = (e) => { n.bates_prefix = e.target.value; };
    box.querySelector("#n-p").onchange = (e) => { n.position = e.target.value; };
    box.querySelector("#n-s").onchange = (e) => { n.skip_first = e.target.checked; };
  } else if (id === "header_footer") {
    const h = state.hf;
    box.innerHTML = `
      <div class="field"><label class="field-label">Header L / R</label><div class="field-row"><input class="input" id="h-l" value="${escapeHtml(h.header_left)}" /><input class="input" id="h-r" value="${escapeHtml(h.header_right)}" /></div></div>
      <div class="field"><label class="field-label">Footer L / R</label><div class="field-row"><input class="input" id="f-l" value="${escapeHtml(h.footer_left)}" /><input class="input" id="f-r" value="${escapeHtml(h.footer_right)}" /></div></div>
      <label class="check"><input type="checkbox" id="hf-d" ${h.divider_line ? "checked" : ""} /> Divider lines</label>
      <label class="check"><input type="checkbox" id="hf-s" ${h.skip_first ? "checked" : ""} /> Skip first page</label>`;
    [["#h-l", "header_left"], ["#h-r", "header_right"], ["#f-l", "footer_left"], ["#f-r", "footer_right"]].forEach(([s, k]) => box.querySelector(s).oninput = (e) => { h[k] = e.target.value; });
    box.querySelector("#hf-d").onchange = (e) => { h.divider_line = e.target.checked; };
    box.querySelector("#hf-s").onchange = (e) => { h.skip_first = e.target.checked; };
  } else if (id === "protect") {
    const p = state.protect;
    box.innerHTML = `
      <div class="field"><label class="field-label">Password</label><input class="input" type="password" id="p-pw" value="${escapeHtml(p.password)}" /></div>
      <label class="check"><input type="checkbox" id="p-pr" ${p.allow_print ? "checked" : ""} /> Allow printing</label>
      <label class="check"><input type="checkbox" id="p-cp" ${p.allow_copy ? "checked" : ""} /> Allow copying</label>
      <label class="check"><input type="checkbox" id="p-md" ${p.allow_modify ? "checked" : ""} /> Allow editing</label>`;
    box.querySelector("#p-pw").oninput = (e) => { p.password = e.target.value; };
    box.querySelector("#p-pr").onchange = (e) => { p.allow_print = e.target.checked; };
    box.querySelector("#p-cp").onchange = (e) => { p.allow_copy = e.target.checked; };
    box.querySelector("#p-md").onchange = (e) => { p.allow_modify = e.target.checked; };
  } else if (id === "unlock") {
    box.innerHTML = `<div class="field"><label class="field-label">Current password</label><input class="input" type="password" id="u-pw" value="${escapeHtml(state.unlock.password)}" /></div>`;
    box.querySelector("#u-pw").oninput = (e) => { state.unlock.password = e.target.value; };
  } else if (id === "ocr") {
    const langs = state.caps?.ocr_languages?.length ? state.caps.ocr_languages : ["eng"];
    box.innerHTML = `
      <div class="field"><label class="field-label">Output</label><select class="select" id="o-m"><option value="pdf" ${state.ocr.output_mode === "pdf" ? "selected" : ""}>Searchable PDF</option><option value="txt" ${state.ocr.output_mode === "txt" ? "selected" : ""}>Plain text (.txt)</option></select></div>
      <div class="field-row">
        <div class="field"><label class="field-label">Language</label><select class="select" id="o-l">${langs.map((l) => `<option value="${l}">${l}</option>`).join("")}</select></div>
        <div class="field"><label class="field-label">DPI</label><input class="input mono" type="number" id="o-d" value="${state.ocr.dpi}" /></div>
      </div>`;
    box.querySelector("#o-m").onchange = (e) => { state.ocr.output_mode = e.target.value; };
    box.querySelector("#o-l").onchange = (e) => { state.ocr.lang = e.target.value; };
    box.querySelector("#o-d").oninput = (e) => { state.ocr.dpi = Number(e.target.value) || 220; };
  } else if (id === "nup") {
    const n = state.nup;
    box.innerHTML = `
      <label class="check"><input type="checkbox" id="nu-bk" ${n.booklet ? "checked" : ""} /> Booklet imposition</label>
      ${!n.booklet ? `<div class="field"><label class="field-label">Pages per sheet</label><select class="select" id="nu-n">${[2, 4, 6, 9, 16].map((v) => `<option value="${v}" ${n.n === v ? "selected" : ""}>${v}-up</option>`).join("")}</select></div>` : ""}
      <div class="field"><label class="field-label">Sheet</label><select class="select" id="nu-s">${["a4", "letter", "a3", "legal"].map((s) => `<option value="${s}" ${n.sheet_size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>`;
    box.querySelector("#nu-bk").onchange = (e) => { n.booklet = e.target.checked; renderEditorSide(); };
    box.querySelector("#nu-n")?.addEventListener("change", (e) => { n.n = Number(e.target.value); });
    box.querySelector("#nu-s").onchange = (e) => { n.sheet_size = e.target.value; };
  } else if (id === "resize") {
    const r = state.resize;
    box.innerHTML = `<div class="field"><label class="field-label">Size</label><select class="select" id="rz-s">${["a4", "a3", "a5", "letter", "legal", "tabloid"].map((s) => `<option value="${s}" ${r.size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>
      <div class="field"><label class="field-label">Orientation</label><select class="select" id="rz-o"><option value="auto">Auto</option><option value="portrait">Portrait</option><option value="landscape">Landscape</option></select></div>`;
    box.querySelector("#rz-s").onchange = (e) => { r.size = e.target.value; };
    box.querySelector("#rz-o").value = r.orientation;
    box.querySelector("#rz-o").onchange = (e) => { r.orientation = e.target.value; };
  } else if (id === "color") {
    box.innerHTML = `
      <div class="segmented"><button type="button" class="${state.color.mode === "grayscale" ? "active" : ""}" data-cm="grayscale">Grayscale</button><button type="button" class="${state.color.mode === "bw" ? "active" : ""}" data-cm="bw">B&amp;W</button></div>
      ${state.color.mode === "bw" ? `<div class="field"><label class="field-label"><span>Threshold</span><span class="mono" id="cl-th-v">${state.color.threshold}</span></label><input type="range" min="60" max="240" id="cl-th" value="${state.color.threshold}" /></div>` : ""}`;
    box.querySelectorAll("[data-cm]").forEach((b) => b.onclick = () => { state.color.mode = b.dataset.cm; renderEditorSide(); });
    box.querySelector("#cl-th")?.addEventListener("input", (e) => { state.color.threshold = Number(e.target.value); box.querySelector("#cl-th-v").textContent = String(state.color.threshold); });
  } else if (id === "flatten") {
    box.innerHTML = `<div class="field"><label class="field-label">Mode</label><select class="select" id="fl-m"><option value="annotations" ${state.flatten.mode === "annotations" ? "selected" : ""}>Bake annotations &amp; forms</option><option value="rasterize" ${state.flatten.mode === "rasterize" ? "selected" : ""}>Rasterize pages</option></select></div>`;
    box.querySelector("#fl-m").onchange = (e) => { state.flatten.mode = e.target.value; };
  } else if (id === "repair") {
    box.innerHTML = `<label class="check"><input type="checkbox" id="rp-l" ${state.repair.linearize ? "checked" : ""} /> Fast Web View (linearize)</label>`;
    box.querySelector("#rp-l").onchange = (e) => { state.repair.linearize = e.target.checked; };
  } else if (id === "pdf_to_images") {
    const p = state.p2i;
    box.innerHTML = `<div class="field"><label class="field-label">Format</label><select class="select" id="pi-f">${["png", "jpg", "webp", "tiff", "svg"].map((f) => `<option value="${f}" ${p.fmt === f ? "selected" : ""}>${f.toUpperCase()}</option>`).join("")}</select></div>
      <div class="field-row"><div class="field"><label class="field-label">DPI</label><input class="input mono" type="number" id="pi-d" value="${p.dpi}" /></div><div class="field"><label class="field-label">Quality</label><input class="input mono" type="number" id="pi-q" value="${p.quality}" /></div></div>`;
    box.querySelector("#pi-f").onchange = (e) => { p.fmt = e.target.value; };
    box.querySelector("#pi-d").oninput = (e) => { p.dpi = Number(e.target.value) || 180; };
    box.querySelector("#pi-q").oninput = (e) => { p.quality = Number(e.target.value) || 90; };
  } else if (id === "images_to_pdf") {
    const i = state.i2p;
    box.innerHTML = `<div class="field"><label class="field-label">Filename</label><input class="input" id="ip-n" value="${escapeHtml(i.output_name)}" /></div>
      <div class="field-row"><div class="field"><label class="field-label">Size</label><select class="select" id="ip-s">${["a4", "letter", "fit", "a3"].map((s) => `<option value="${s}" ${i.page_size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div><div class="field"><label class="field-label">Margin mm</label><input class="input mono" type="number" id="ip-m" value="${i.margin_mm}" /></div></div>`;
    box.querySelector("#ip-n").oninput = (e) => { i.output_name = e.target.value; };
    box.querySelector("#ip-s").onchange = (e) => { i.page_size = e.target.value; };
    box.querySelector("#ip-m").oninput = (e) => { i.margin_mm = Number(e.target.value) || 0; };
  } else if (id === "extract_tables") {
    box.innerHTML = `<div class="field"><label class="field-label">Format</label><select class="select" id="tb-f"><option value="xlsx">Excel (.xlsx)</option><option value="csv">CSV</option><option value="json">JSON</option></select></div>`;
    box.querySelector("#tb-f").value = state.tbl.fmt;
    box.querySelector("#tb-f").onchange = (e) => { state.tbl.fmt = e.target.value; };
  } else if (id === "compare" || id === "interleave") {
    const tgt = id === "compare" ? state.compare : state.interleave;
    const opts = state.files.map((f) => `<option value="${f.id}">${escapeHtml(f.name)}</option>`).join("");
    box.innerHTML = `<div class="field"><label class="field-label">Document A</label><select class="select" id="d-a">${opts}</select></div>
      <div class="field"><label class="field-label">Document B</label><select class="select" id="d-b">${opts}</select></div>
      ${id === "interleave" ? `<label class="check"><input type="checkbox" id="d-rev" ${state.interleave.reverse_b ? "checked" : ""} /> Reverse B order</label>` : ""}`;
    const sa = box.querySelector("#d-a"), sb = box.querySelector("#d-b");
    sa.value = tgt.file_a || state.files[0]?.id || ""; sb.value = tgt.file_b || state.files[1]?.id || state.files[0]?.id || "";
    tgt.file_a = sa.value; tgt.file_b = sb.value;
    sa.onchange = () => { tgt.file_a = sa.value; renderEditorCanvas(); };
    sb.onchange = () => { tgt.file_b = sb.value; renderEditorCanvas(); };
    box.querySelector("#d-rev")?.addEventListener("change", (e) => { state.interleave.reverse_b = e.target.checked; });
  } else if (id === "markup_to_pdf") {
    box.innerHTML = `<div class="field"><label class="field-label">Input</label><select class="select" id="mk-t"><option value="markdown" ${state.markup.source_type === "markdown" ? "selected" : ""}>Markdown</option><option value="html" ${state.markup.source_type === "html" ? "selected" : ""}>HTML</option></select></div>
      <div class="field"><label class="field-label">Filename</label><input class="input" id="mk-n" value="${escapeHtml(state.markup.output_name)}" /></div>`;
    box.querySelector("#mk-t").onchange = (e) => { state.markup.source_type = e.target.value; renderEditorCanvas(); };
    box.querySelector("#mk-n").oninput = (e) => { state.markup.output_name = e.target.value; };
  } else if (id === "forms") {
    box.innerHTML = `<label class="check"><input type="checkbox" id="f-fl" ${state.formFlatten ? "checked" : ""} /> Flatten after saving</label>`;
    box.querySelector("#f-fl").onchange = (e) => { state.formFlatten = e.target.checked; };
  } else if (id === "sanitize") {
    box.innerHTML = `<p class="hint">Strips metadata, XMP, embedded files, comments, annotations, and JavaScript.</p>`;
  } else {
    box.innerHTML = `<p class="hint">Click <strong>${actionLabel(id)}</strong> in the top bar.</p>`;
  }
}

function setupSigPad(box) {
  const c = box.querySelector("#sig-canvas"); if (!c) return;
  const ctx = c.getContext("2d"); ctx.lineWidth = 2.4; ctx.lineCap = "round"; ctx.lineJoin = "round";
  let drawing = false, has = false;
  const pos = (e) => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) * (c.width / r.width), (e.clientY - r.top) * (c.height / r.height)]; };
  c.onpointerdown = (e) => { drawing = true; has = true; ctx.strokeStyle = state.sigColor; const [x, y] = pos(e); ctx.beginPath(); ctx.moveTo(x, y); };
  c.onpointermove = (e) => { if (!drawing) return; const [x, y] = pos(e); ctx.lineTo(x, y); ctx.stroke(); };
  window.addEventListener("pointerup", () => { drawing = false; });
  box.querySelector("#sig-clr").onclick = () => { ctx.clearRect(0, 0, c.width, c.height); has = false; };
  box.querySelector("#sig-add").onclick = () => {
    if (!has) return toast("Draw signature first", "error");
    state.signItems.push({ type: "image", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.1, y: 0.72, w: 0.3, h: 0.1, data_url: c.toDataURL("image/png") });
    renderEditorCanvas();
  };
}

async function runActiveTool() {
  const id = state.activeTool;
  const f = currentFile();
  if (id !== "markup_to_pdf" && !f) return toast("Choose a file first", "error");
  state.busy = true; renderEditor();
  try {
    let res;
    if (id === "organize") res = await apiJson("/api/pdf/organize", { method: "POST", body: { file_id: f.id, operations: state.orgPages } });
    else if (id === "split") res = await apiJson("/api/pdf/split", { method: "POST", body: { file_id: f.id, mode: state.splitMode, ranges: state.splitRanges, every_n: state.splitEveryN } });
    else if (id === "merge") res = await apiJson("/api/pdf/merge", { method: "POST", body: { files: state.files.map((x) => ({ id: x.id })), ...state.merge } });
    else if (id === "interleave") res = await apiJson("/api/pdf/interleave", { method: "POST", body: state.interleave });
    else if (id === "compress") res = await apiJson("/api/pdf/compress", { method: "POST", body: { file_id: f.id, ...state.compress } });
    else if (id === "repair") res = await apiJson("/api/pdf/repair", { method: "POST", body: { file_id: f.id, linearize: state.repair.linearize } });
    else if (id === "color") res = await apiJson("/api/pdf/color", { method: "POST", body: { file_id: f.id, ...state.color } });
    else if (id === "watermark") res = await apiJson("/api/pdf/watermark", { method: "POST", body: { file_id: f.id, ...state.watermark } });
    else if (id === "page_numbers") res = await apiJson("/api/pdf/page-numbers", { method: "POST", body: { file_id: f.id, ...state.nums } });
    else if (id === "header_footer") res = await apiJson("/api/pdf/header-footer", { method: "POST", body: { file_id: f.id, ...state.hf } });
    else if (id === "sign") { if (!state.signItems.length) throw new Error("Place a signature, stamp, or note first."); res = await apiJson("/api/pdf/sign-annotate", { method: "POST", body: { file_id: f.id, items: state.signItems } }); }
    else if (id === "redact") res = await apiJson("/api/pdf/redact", { method: "POST", body: { file_id: f.id, boxes: state.redactBoxes, keywords: state.redactKeywords, patterns: state.redactPatterns, custom_regex: state.redactCustomRegex, fill_color: state.redactFill } });
    else if (id === "crop") res = await apiJson("/api/pdf/crop", { method: "POST", body: { file_id: f.id, ...state.crop } });
    else if (id === "resize") res = await apiJson("/api/pdf/resize", { method: "POST", body: { file_id: f.id, ...state.resize } });
    else if (id === "nup") res = await apiJson("/api/pdf/nup", { method: "POST", body: { file_id: f.id, ...state.nup } });
    else if (id === "protect") res = await apiJson("/api/pdf/protect", { method: "POST", body: { file_id: f.id, ...state.protect } });
    else if (id === "unlock") res = await apiJson("/api/pdf/unlock", { method: "POST", body: { file_id: f.id, password: state.unlock.password } });
    else if (id === "sanitize") res = await apiJson("/api/pdf/sanitize", { method: "POST", body: { file_id: f.id } });
    else if (id === "flatten") res = await apiJson("/api/pdf/flatten", { method: "POST", body: { file_id: f.id, ...state.flatten } });
    else if (id === "metadata") res = await apiJson("/api/pdf/metadata", { method: "POST", body: { file_id: f.id, metadata: state.metaDraft, toc: state.tocDraft } });
    else if (id === "forms") res = await apiJson("/api/pdf/form-fill", { method: "POST", body: { file_id: f.id, values: state.formValues, flatten: state.formFlatten } });
    else if (id === "ocr") res = await apiJson("/api/pdf/ocr", { method: "POST", body: { file_id: f.id, ...state.ocr } });
    else if (id === "extract_images") res = await apiJson("/api/pdf/extract-images", { method: "POST", body: { file_id: f.id } });
    else if (id === "pdf_to_images") res = await apiJson("/api/pdf/to-images", { method: "POST", body: { file_id: f.id, ...state.p2i } });
    else if (id === "extract_tables") res = await apiJson("/api/pdf/extract-tables", { method: "POST", body: { file_id: f.id, fmt: state.tbl.fmt } });
    else if (id === "pdf_to_markdown") res = await apiJson("/api/pdf/to-markdown", { method: "POST", body: { file_id: f.id } });
    else if (id === "compare") { res = await apiJson("/api/pdf/compare", { method: "POST", body: { file_a: state.compare.file_a, file_b: state.compare.file_b } }); state.compare.lastDiff = res; }
    else if (id === "images_to_pdf") res = await apiJson("/api/images/to-pdf", { method: "POST", body: { file_ids: state.files.filter((x) => x.category === "image").map((x) => x.id), ...state.i2p } });
    else if (id === "markup_to_pdf") res = await apiJson("/api/markup/to-pdf", { method: "POST", body: state.markup });
    if (res) { state.lastResult = res; await recordOutput(res); }
  } catch (e) {
    toast(e.message, "error", 5000);
  } finally {
    state.busy = false; renderEditor();
  }
}

// ─── 4. WORKFLOWS ─────────────────────────────────────────────────────────────
function renderWorkflowsView() {
  const list = document.getElementById("wf-list");
  const ed = document.getElementById("wf-editor");
  list.innerHTML = state.workflows.map((w, i) => `<button type="button" class="wf-item ${i === state.activeWf ? "active" : ""}" data-i="${i}"><strong>${escapeHtml(w.name)}</strong><span>${w.steps.length} steps</span></button>`).join("");
  list.querySelectorAll("[data-i]").forEach((b) => b.onclick = () => { state.activeWf = Number(b.dataset.i); renderWorkflowsView(); });

  const wf = state.workflows[state.activeWf] || state.workflows[0];
  ed.innerHTML = `
    <div class="field-row" style="margin-bottom:12px">
      <input class="input" id="wf-name" value="${escapeHtml(wf.name)}" />
      <div class="input mono" style="background:var(--bg-soft)">${state.files.length} file${state.files.length === 1 ? "" : "s"} queued</div>
    </div>
    ${wf.steps.map((s, i) => {
      const def = PIPELINE_OPS.find((o) => o.op === s.op);
      return `<div class="wf-step">
        <div class="wf-num">${i + 1}</div>
        <div style="flex:1"><strong>${escapeHtml(def?.label || s.op)}</strong></div>
        <button type="button" class="icon-x" data-del="${i}">×</button>
      </div>`;
    }).join("")}
    <div style="display:flex;gap:8px;margin-top:10px">
      <select class="select" id="wf-add-sel" style="max-width:240px">${PIPELINE_OPS.map((o) => `<option value="${o.op}">${escapeHtml(o.label)}</option>`).join("")}</select>
      <button type="button" class="btn btn-outline btn-sm" id="wf-add-btn">+ Step</button>
    </div>`;
  ed.querySelector("#wf-name").oninput = (e) => { wf.name = e.target.value; saveWorkflows(); };
  ed.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { wf.steps.splice(Number(b.dataset.del), 1); saveWorkflows(); renderWorkflowsView(); });
  ed.querySelector("#wf-add-btn").onclick = () => {
    const op = ed.querySelector("#wf-add-sel").value;
    const def = PIPELINE_OPS.find((o) => o.op === op);
    wf.steps.push({ op, params: structuredClone(def?.params || {}) });
    saveWorkflows(); renderWorkflowsView();
  };
  renderResultBar(document.getElementById("wf-result"), state.wfResult, false);
}

async function runWorkflow() {
  if (!state.files.length) return toast("Add files on the Convert tab first", "error");
  const wf = state.workflows[state.activeWf];
  if (!wf?.steps?.length) return toast("Add at least one step", "error");
  const btn = document.getElementById("wf-run-btn");
  btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Running…`;
  try {
    const res = await apiJson("/api/pipeline/run", { method: "POST", body: { file_ids: state.files.map((f) => f.id), steps: wf.steps } });
    state.wfResult = res; await recordOutput(res); renderWorkflowsView();
  } catch (e) { toast(e.message, "error", 5000); }
  finally { btn.disabled = false; btn.textContent = "Run workflow"; }
}

// ─── History / Command / Engines / Preview ────────────────────────────────────
async function recordOutput(res) {
  const mine = loadLocalHistory().filter((x) => x.id !== res.id);
  mine.unshift({ id: res.id, name: res.name, ext: res.ext, size: res.size, operation: res.operation, elapsed_ms: res.elapsed_ms, created_at: res.created_at || Date.now() / 1000, download_url: res.download_url });
  saveLocalHistory(mine);
  await refreshHistory();
}

async function refreshHistory() {
  try {
    if (state.caps?.public_history) {
      state.history = (await apiJson("/api/files?kind=output&limit=30")).files || [];
    } else {
      const ttl = state.caps?.file_ttl_seconds || 7200;
      const now = Date.now() / 1000;
      state.history = loadLocalHistory().filter((x) => !x.created_at || now - x.created_at < ttl);
      saveLocalHistory(state.history);
    }
    const badge = document.getElementById("history-count");
    badge.textContent = String(state.history.length);
    badge.classList.toggle("hidden", !state.history.length);
    const list = document.getElementById("history-list");
    list.innerHTML = state.history.map((f) => `
      <div class="hist-item">
        <div style="display:flex;justify-content:space-between;gap:8px;margin-bottom:4px">
          <strong class="truncate" style="font-size:13px">${escapeHtml(f.name)}</strong>
          <span class="hint mono">${fmtBytes(f.size)}</span>
        </div>
        <div style="display:flex;gap:6px">
          <a class="btn btn-red btn-sm" style="flex:1" href="/api/download/${f.id}" download="${escapeHtml(f.name)}">Download</a>
          <button type="button" class="btn btn-outline btn-sm" data-p="${f.id}">Preview</button>
          <button type="button" class="icon-x" data-d="${f.id}">×</button>
        </div>
      </div>`).join("") || `<div class="hint" style="text-align:center;padding:24px 0">No recent files.</div>`;
    list.querySelectorAll("[data-p]").forEach((b) => b.onclick = () => openPreview(state.history.find((x) => x.id === b.dataset.p)));
    list.querySelectorAll("[data-d]").forEach((b) => b.onclick = async () => {
      await apiJson(`/api/files/${b.dataset.d}`, { method: "DELETE" }).catch(() => {});
      saveLocalHistory(loadLocalHistory().filter((x) => x.id !== b.dataset.d));
      refreshHistory();
    });
  } catch {}
}

function toggleHistory(open) {
  document.getElementById("history-drawer").classList.toggle("open", open);
  document.getElementById("backdrop").classList.toggle("hidden", !open);
  if (open) refreshHistory();
}

function openCmd() {
  document.getElementById("cmd-modal").classList.remove("hidden");
  const i = document.getElementById("cmd-input"); i.value = ""; renderCmd(""); setTimeout(() => i.focus(), 10);
}
function renderCmd(q) {
  const s = q.trim().toLowerCase();
  const hits = TOOLS.filter((t) => !s || `${t.name} ${t.desc} ${t.keywords}`.toLowerCase().includes(s));
  const el = document.getElementById("cmd-list");
  el.innerHTML = hits.map((t) => `<button type="button" class="cmd-row" data-t="${t.id}"><span><strong>${escapeHtml(t.name)}</strong> <span class="hint">— ${escapeHtml(t.desc)}</span></span><span class="hint mono">${t.category}</span></button>`).join("");
  el.querySelectorAll("[data-t]").forEach((b) => b.onclick = () => { closeModal("cmd-modal"); openTool(b.dataset.t); });
}

async function openEnginesModal() {
  document.getElementById("engines-modal").classList.remove("hidden");
  if (!state.caps) state.caps = await apiJson("/api/capabilities");
  const list = Object.values(state.caps.engines || {});
  const rl = state.caps.rate_limits;
  document.getElementById("engines-sub").textContent = `${list.filter((e) => e.available).length}/${list.length} ready · ${state.caps.total_extensions}+ formats${rl?.enabled ? ` · ${rl.jobs_per_min} jobs/min` : ""}`;
  document.getElementById("engines-body").innerHTML = list.map((e) => `<div class="eng-row"><div><strong>${escapeHtml(e.name)}</strong><div class="hint">${escapeHtml(e.role)}</div></div><span class="${e.available ? "eng-ok" : "eng-no"}">${e.available ? "READY" : "MISSING"}</span></div>`).join("");
}

async function openPreview(rec) {
  if (!rec) return;
  document.getElementById("preview-modal").classList.remove("hidden");
  document.getElementById("preview-title").textContent = rec.name;
  const dl = document.getElementById("preview-dl");
  dl.href = `/api/download/${rec.id}`; dl.download = rec.name;
  const body = document.getElementById("preview-body");
  const ext = (rec.ext || "").toLowerCase();
  if (ext === "pdf") body.innerHTML = `<iframe src="/api/download/${rec.id}?inline=1"></iframe>`;
  else if (["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"].includes(ext)) body.innerHTML = `<img src="/api/download/${rec.id}?inline=1" />`;
  else if (["txt", "md", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml", "sql", "html"].includes(ext)) {
    const txt = rec.preview_text || await (await fetch(`/api/download/${rec.id}?inline=1`)).text();
    body.innerHTML = `<pre>${escapeHtml(txt.slice(0, 60000))}</pre>`;
  } else body.innerHTML = `<div style="padding:32px;text-align:center"><a class="btn btn-red" href="/api/download/${rec.id}" download="${escapeHtml(rec.name)}">Download ${escapeHtml(rec.name)}</a></div>`;
}

function closeModal(id) { document.getElementById(id).classList.add("hidden"); }

init();

import { apiJson, describeFileMeta, escapeHtml, fmtBytes, toast, triggerDownload, uploadFiles } from "./api.js";
import {
  attachCropDrawing,
  attachDraggableOverlayItems,
  attachRedactionDrawing,
  renderCompareOutput,
  renderInspectReport,
  renderInteractiveSinglePage,
  renderPageGrid,
  renderWatermarkLivePreview,
} from "./canvas.js";
import { ICONS } from "./icons.js";
import { DEFAULT_PIPELINE_PRESETS, PIPELINE_OPS, TOOL_CATEGORIES, TOOL_MAP, TOOLS } from "./tools-registry.js";

// ─── Application State ────────────────────────────────────────────────────────
const state = {
  view: "studio",
  caps: null,
  files: [],            // uploaded file records
  activeFileId: null,
  activeTool: "organize",
  pageIndex: 0,
  password: "",
  busy: false,
  lastResult: null,
  history: [],

  // Per-tool interactive state
  orgPages: [],
  orgFileId: null,
  splitSelected: new Set(),
  splitCuts: new Set(),
  splitMode: "ranges",
  splitRanges: "",
  splitEveryN: 1,

  compress: { level: "balanced", target_kb: "", grayscale: false, strip_metadata: false },
  color: { mode: "grayscale", threshold: 160, dpi: 180 },
  repair: { linearize: true },
  watermark: {
    text: "CONFIDENTIAL", color: "#D63B25", opacity: 0.22, font_size: 46,
    rotation: 45, tiled: false, position: "center", page_range: "", layer: "over",
    image_data_url: "", image_scale: 0.35,
  },
  nums: { fmt: "{n} / {total}", position: "bottom-center", font_size: 9.5, color: "#37373F", margin: 28, start_num: 1, skip_first: false, bates_prefix: "", bates_digits: 5 },
  hf: { header_left: "{title}", header_center: "", header_right: "{date}", footer_left: "", footer_center: "", footer_right: "{n} / {total}", font_size: 8.5, color: "#4A4A54", skip_first: false, divider_line: true },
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
  markup: { source_type: "markdown", output_name: "notes.pdf", content: `# Folio Document\n\nWrite crisp **Markdown** or raw HTML and typeset a clean PDF instantly.\n\n## Highlights\n- Zero cloud uploads\n- Tables, code blocks & headings\n- Crisp typography & print margins\n\n| Engine | Role |\n| --- | --- |\n| PyMuPDF | PDF internals & redaction |\n| LibreOffice | Office suite conversion |\n| FFmpeg | Audio & video transcoding |\n` },

  signItems: [],        // {type: 'image'|'stamp'|'text'|'highlight', page, x, y, w, h, ...}
  signApplyAll: false,
  sigMode: "draw",      // draw | type | upload
  sigTypedText: "Alex Morgan",
  sigColor: "#141418",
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

  // Convert view
  convertTarget: "",
  convertOpts: { quality: 88, dpi: 180, max_width: "", audio_bitrate: "192k", fps: 12, crf: 24, strip_exif: true },

  // Directory view
  dirCategory: "all",
  dirSearch: "",

  // Pipelines
  pipelines: loadSavedPipelines(),
  activePipeIdx: 0,
};

function loadSavedPipelines() {
  try {
    const raw = localStorage.getItem("folio_pipelines_v1");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length) return parsed;
    }
  } catch {}
  return structuredClone(DEFAULT_PIPELINE_PRESETS);
}
function savePipelines() {
  try { localStorage.setItem("folio_pipelines_v1", JSON.stringify(state.pipelines)); } catch {}
}

function activeFile() {
  if (!state.files.length) return null;
  return state.files.find((f) => f.id === state.activeFileId) || state.files[0];
}

// ─── Initialization ───────────────────────────────────────────────────────────
async function init() {
  mountStaticIcons();
  initTheme();
  bindGlobalEvents();
  renderQuickTools();
  renderToolsDirectory();
  renderPipelinesView();

  try {
    state.caps = await apiJson("/api/capabilities");
    updateEngineStatusUI();
    await refreshHistory();
  } catch (err) {
    toast("Could not connect to Folio backend: " + err.message, "error");
  }
}

function mountStaticIcons() {
  const slot = (id, key) => { const el = document.getElementById(id); if (el) el.innerHTML = ICONS[key] || ""; };
  slot("search-icon-slot", "search");
  slot("history-icon-slot", "history");
  slot("curtain-icon", "upload");
  slot("dropzone-plus-slot", "plus");
  slot("cmd-search-icon", "search");
}

function initTheme() {
  const saved = localStorage.getItem("folio_theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  setTheme(saved);
}
function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("folio_theme", theme);
  const slot = document.getElementById("theme-icon-slot");
  if (slot) slot.innerHTML = theme === "dark" ? ICONS.sun : ICONS.moon;
}

function updateEngineStatusUI() {
  if (!state.caps) return;
  const engines = Object.values(state.caps.engines || {});
  const ready = engines.filter((e) => e.available).length;
  const dot = document.getElementById("engine-status-dot");
  if (dot) dot.classList.toggle("ok", ready >= 8);
  const bar = document.getElementById("format-summary-bar");
  if (bar) {
    bar.innerHTML = `
      <span><strong>${state.caps.total_extensions}+</strong> file extensions supported</span>
      <span><strong>${ready}/${engines.length}</strong> local engines ready</span>
      <span><strong>${state.caps.max_upload_mb} MB</strong> max upload</span>
      <span><strong>${Math.round(state.caps.file_ttl_seconds / 60)} min</strong> auto-purge TTL</span>
    `;
  }
}

// ─── Global Event Bindings ────────────────────────────────────────────────────
function bindGlobalEvents() {
  document.getElementById("brand-btn")?.addEventListener("click", () => switchView("studio"));
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.getElementById("theme-toggle")?.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    setTheme(cur === "dark" ? "light" : "dark");
  });

  // File picker triggers
  const fi = document.getElementById("file-input");
  const openPicker = () => { fi.value = ""; fi.click(); };
  document.getElementById("hero-dropzone")?.addEventListener("click", openPicker);
  document.getElementById("hero-dropzone")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openPicker(); }
  });
  document.getElementById("add-more-files-btn")?.addEventListener("click", openPicker);
  document.getElementById("convert-add-btn")?.addEventListener("click", openPicker);
  fi?.addEventListener("change", async () => {
    if (fi.files?.length) await handleUploadedFileList(fi.files);
  });

  // Sample loaders & markup shortcut
  document.getElementById("try-sample-btn")?.addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/sample?variant=report", { method: "POST" });
      addFilesToWorkspace([res.file]);
      toast("Loaded sample Q4 Architecture Review PDF", "ok");
    } catch (e) { toast(e.message, "error"); }
  });
  document.getElementById("try-compare-btn")?.addEventListener("click", async () => {
    try {
      const [a, b] = await Promise.all([
        apiJson("/api/sample?variant=report", { method: "POST" }),
        apiJson("/api/sample?variant=alt", { method: "POST" }),
      ]);
      addFilesToWorkspace([a.file, b.file], "compare");
      state.compare.file_a = a.file.id;
      state.compare.file_b = b.file.id;
      renderStudio();
      toast("Loaded two revision samples ready to compare", "ok");
    } catch (e) { toast(e.message, "error"); }
  });
  document.getElementById("open-markup-btn")?.addEventListener("click", () => {
    state.activeTool = "markup_to_pdf";
    switchView("studio");
    renderStudio(true);
  });

  // File rail buttons
  document.getElementById("clear-files-btn")?.addEventListener("click", () => {
    state.files = [];
    state.activeFileId = null;
    state.lastResult = null;
    state.orgPages = [];
    state.orgFileId = null;
    state.inspectCache = null;
    state.signItems = [];
    state.redactBoxes = [];
    renderStudio();
    renderConvertView();
  });
  document.getElementById("pack-zip-btn")?.addEventListener("click", async () => {
    if (!state.files.length) return;
    try {
      const res = await apiJson("/api/archive/pack", {
        method: "POST",
        body: { file_ids: state.files.map((f) => f.id), format: "zip" },
      });
      await handleJobSuccess(res);
    } catch (e) { toast(e.message, "error"); }
  });

  // Drag & drop across entire window
  let dragDepth = 0;
  const curtain = document.getElementById("global-drop-curtain");
  window.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    dragDepth++;
    curtain?.classList.add("visible");
  });
  window.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
  });
  window.addEventListener("dragleave", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) curtain?.classList.remove("visible");
  });
  window.addEventListener("drop", async (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    dragDepth = 0;
    curtain?.classList.remove("visible");
    await handleUploadedFileList(e.dataTransfer.files);
  });

  // History Drawer
  document.getElementById("history-btn")?.addEventListener("click", () => openHistory(true));
  document.getElementById("close-history-btn")?.addEventListener("click", () => openHistory(false));
  document.getElementById("drawer-backdrop")?.addEventListener("click", () => openHistory(false));

  // Engines Modal
  document.getElementById("engines-btn")?.addEventListener("click", openEnginesModal);
  document.getElementById("close-engines-btn")?.addEventListener("click", () => closeModal("engines-modal"));

  // Preview Modal
  document.getElementById("close-preview-btn")?.addEventListener("click", () => closeModal("preview-modal"));

  // Command Palette
  document.getElementById("cmd-palette-trigger")?.addEventListener("click", openCmdPalette);
  const cmdInput = document.getElementById("cmd-input");
  cmdInput?.addEventListener("input", () => renderCmdResults(cmdInput.value));
  document.querySelectorAll(".modal").forEach((m) => {
    m.addEventListener("click", (e) => { if (e.target === m) m.classList.add("hidden"); });
  });
  window.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openCmdPalette();
    } else if (e.key === "Escape") {
      closeModal("cmd-modal");
      closeModal("engines-modal");
      closeModal("preview-modal");
      openHistory(false);
    }
  });

  // All Tools Search
  document.getElementById("tools-search-input")?.addEventListener("input", (e) => {
    state.dirSearch = e.target.value;
    renderToolsDirectory();
  });

  // Pipelines
  document.getElementById("pipe-new-btn")?.addEventListener("click", () => {
    state.pipelines.push({
      id: "pipe-" + Date.now(),
      name: `Custom Recipe ${state.pipelines.length + 1}`,
      desc: "Custom multi-step sequence",
      steps: [{ op: "compress", params: { level: "balanced", target_kb: "", grayscale: false, strip_metadata: true } }],
    });
    state.activePipeIdx = state.pipelines.length - 1;
    savePipelines();
    renderPipelinesView();
  });
  document.getElementById("pipe-run-btn")?.addEventListener("click", runActivePipeline);

  // Signature image upload & watermark image upload
  document.getElementById("sig-upload-input")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.signItems.push({
        type: "image", page: state.signApplyAll ? "all" : state.pageIndex,
        x: 0.14, y: 0.65, w: 0.28, h: 0.12, data_url: reader.result,
      });
      renderStudio();
    };
    reader.readAsDataURL(f);
    e.target.value = "";
  });
  document.getElementById("wm-image-input")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.watermark.image_data_url = reader.result;
      renderStudio();
    };
    reader.readAsDataURL(f);
    e.target.value = "";
  });
}

// ─── View Switching ───────────────────────────────────────────────────────────
function switchView(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.getElementById(`view-${view}`)?.classList.add("active");
  document.querySelectorAll(".nav-tab").forEach((t) => t.classList.toggle("active", t.dataset.view === view));
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "studio") renderStudio();
  if (view === "convert") renderConvertView();
  if (view === "pipelines") renderPipelinesView();
}

// ─── Upload & Smart Tool Routing ──────────────────────────────────────────────
async function handleUploadedFileList(fileList) {
  const arr = Array.from(fileList);
  const totalBytes = arr.reduce((s, f) => s + (f.size || 0), 0);
  const progressToast = toast(
    `Uploading ${arr.length} file${arr.length > 1 ? "s" : ""} (${fmtBytes(totalBytes)})…`,
    "info",
    0,
  );
  try {
    const recs = await uploadFiles(arr, ({ file, loaded, total, chunk, totalChunks }) => {
      const pct = Math.round((loaded / Math.max(1, total)) * 100);
      progressToast?.update(`Uploading ${file.name} — ${pct}% (${chunk}/${totalChunks} chunks)`);
    });
    progressToast?.close();
    addFilesToWorkspace(recs);
    toast(`Loaded ${recs.length} file${recs.length > 1 ? "s" : ""}`, "ok");
  } catch (err) {
    progressToast?.close();
    toast(err.message, "error", 5200);
  }
}

function addFilesToWorkspace(recs, preferredTool = null) {
  state.files.push(...recs);
  if (!state.activeFileId || recs.length === 1) state.activeFileId = recs[0].id;
  if (!state.compare.file_a && state.files[0]) state.compare.file_a = state.files[0].id;
  if (!state.compare.file_b && state.files[1]) state.compare.file_b = state.files[1].id;
  if (!state.interleave.file_a && state.files[0]) state.interleave.file_a = state.files[0].id;
  if (!state.interleave.file_b && state.files[1]) state.interleave.file_b = state.files[1].id;

  // Smart auto-tool selection based on uploaded file category
  if (preferredTool) {
    state.activeTool = preferredTool;
  } else if (state.view === "convert") {
    renderConvertView();
    return;
  } else if (state.view !== "pipelines") {
    const f = activeFile();
    const allImages = state.files.every((x) => x.category === "image");
    if (allImages && state.files.length >= 1) {
      state.activeTool = state.files.length > 1 ? "images_to_pdf" : "convert";
    } else if (f?.category !== "pdf") {
      state.activeTool = "convert";
    } else if (!TOOL_MAP[state.activeTool]) {
      state.activeTool = "organize";
    } else if (state.files.length > 1 && state.files.every((x) => x.category === "pdf") && state.activeTool === "convert") {
      state.activeTool = "merge";
    }
  }
  state.pageIndex = 0;
  state.inspectCache = null;
  if (state.view === "convert") renderConvertView();
  else if (state.view === "pipelines") renderPipelinesView();
  else {
    switchView("studio");
    renderStudio();
  }
}

function selectTool(toolId) {
  if (toolId === "convert") {
    if (state.files.length) {
      state.activeTool = "convert";
      switchView("convert");
    } else {
      switchView("convert");
    }
    return;
  }
  state.activeTool = toolId;
  state.lastResult = null;
  switchView("studio");
  renderStudio(toolId === "markup_to_pdf");
}

// ─── Empty Screen Quick Strip ─────────────────────────────────────────────────
function renderQuickTools() {
  const grid = document.getElementById("quick-tools-grid");
  if (!grid) return;
  const quicks = TOOLS.filter((t) => t.quick);
  grid.innerHTML = quicks.map((t) => `
    <button type="button" class="quick-tool" data-tool="${t.id}">
      <div class="quick-tool-top">
        <span class="quick-tool-icon">${ICONS[t.icon] || ICONS.grid}</span>
      </div>
      <div class="quick-tool-name">${escapeHtml(t.name)}</div>
      <div class="quick-tool-desc">${escapeHtml(t.desc)}</div>
    </button>
  `).join("");
  grid.querySelectorAll(".quick-tool").forEach((btn) => {
    btn.addEventListener("click", () => selectTool(btn.dataset.tool));
  });
}

// ─── Studio Workbench Rendering ───────────────────────────────────────────────
function renderStudio(forceWorkbench = false) {
  const emptyEl = document.getElementById("studio-empty");
  const wbEl = document.getElementById("studio-workbench");
  const showWb = forceWorkbench || state.files.length > 0 || state.activeTool === "markup_to_pdf";
  emptyEl.classList.toggle("hidden", showWb);
  wbEl.classList.toggle("hidden", !showWb);
  if (!showWb) return;

  renderFileRail();
  renderToolRibbon();
  renderCanvasArea();
  renderInspector();
}

function renderFileRail() {
  const list = document.getElementById("loaded-files-list");
  if (!list) return;
  if (!state.files.length) {
    list.innerHTML = `<span class="field-hint">No files loaded yet — drop files anywhere or use the editor below.</span>`;
    return;
  }
  list.innerHTML = state.files.map((f) => `
    <div class="file-chip ${f.id === state.activeFileId ? "active" : ""}" data-id="${f.id}" title="${escapeHtml(f.name)}">
      <span class="ext-badge ${f.category === "pdf" ? "pdf" : ""}">${escapeHtml(f.ext || "file")}</span>
      <div class="file-chip-info">
        <div class="file-chip-name">${escapeHtml(f.name)}</div>
        <div class="file-chip-meta">${escapeHtml(describeFileMeta(f))}</div>
      </div>
      <button type="button" class="chip-x" data-del="${f.id}" title="Remove">×</button>
    </div>
  `).join("");
  list.querySelectorAll(".file-chip").forEach((chip) => {
    chip.addEventListener("click", (e) => {
      if (e.target.dataset.del) {
        const id = e.target.dataset.del;
        state.files = state.files.filter((x) => x.id !== id);
        if (state.activeFileId === id) state.activeFileId = state.files[0]?.id || null;
        state.inspectCache = null;
        renderStudio();
        return;
      }
      state.activeFileId = chip.dataset.id;
      state.pageIndex = 0;
      state.inspectCache = null;
      state.orgFileId = null;
      renderStudio();
    });
  });
}

function renderToolRibbon() {
  const rib = document.getElementById("tool-ribbon");
  if (!rib) return;
  const pinned = [
    "organize", "merge", "split", "compress", "sign", "redact", "watermark",
    "crop", "ocr", "extract_tables", "page_numbers", "header_footer",
    "protect", "unlock", "sanitize", "flatten", "nup", "resize",
    "color", "repair", "compare", "pdf_to_images", "pdf_to_markdown",
    "extract_images", "metadata", "forms", "inspect", "interleave",
    "images_to_pdf", "markup_to_pdf", "convert",
  ];
  rib.innerHTML = pinned.map((id) => {
    const t = TOOL_MAP[id];
    if (!t) return "";
    return `<button type="button" class="ribbon-btn ${state.activeTool === id ? "active" : ""}" data-tool="${id}">${ICONS[t.icon] || ""}<span>${escapeHtml(t.name)}</span></button>`;
  }).join("");
  rib.querySelectorAll(".ribbon-btn").forEach((b) => {
    b.addEventListener("click", () => selectTool(b.dataset.tool));
  });
}

function syncOrgPagesForFile(file) {
  if (!file) return;
  if (state.orgFileId === file.id && state.orgPages.length) return;
  const count = file.meta?.page_count || 1;
  state.orgFileId = file.id;
  state.orgPages = Array.from({ length: count }, (_, i) => ({
    type: "page", index: i, rotate: 0, uid: `${file.id}_${i}`,
  }));
}

async function ensureInspectLoaded(file) {
  if (!file || file.category !== "pdf") return null;
  if (state.inspectFileId === file.id && state.inspectCache) return state.inspectCache;
  try {
    const info = await apiJson(`/api/pdf/inspect/${file.id}`, {
      method: "POST",
      body: { password: state.password || undefined },
    });
    state.inspectFileId = file.id;
    state.inspectCache = info;
    state.metaDraft = {
      title: info.metadata?.title || "",
      author: info.metadata?.author || "",
      subject: info.metadata?.subject || "",
      keywords: info.metadata?.keywords || "",
    };
    state.tocDraft = (info.toc || []).map((t) => ({ ...t }));
    state.formValues = {};
    (info.form_fields || []).forEach((w) => { state.formValues[w.name] = w.value; });
    return info;
  } catch (e) {
    toast(e.message, "error");
    return null;
  }
}

function renderCanvasArea() {
  const stage = document.getElementById("canvas-stage");
  const toolbar = document.getElementById("canvas-toolbar");
  const tool = TOOL_MAP[state.activeTool] || TOOLS[0];
  const file = activeFile();

  // Markup Editor (doesn't require an uploaded file!)
  if (tool.id === "markup_to_pdf") {
    toolbar.innerHTML = `<div class="toolbar-group"><span class="field-hint">Type or paste ${state.markup.source_type === "markdown" ? "Markdown" : "HTML"} to typeset into a styled PDF</span></div>`;
    stage.innerHTML = `
      <div class="report-surface" style="display:flex;flex-direction:column;gap:10px;padding:18px">
        <textarea id="markup-editor-ta" class="textarea" style="min-height:460px;font-size:13px;line-height:1.55">${escapeHtml(state.markup.content)}</textarea>
      </div>`;
    stage.querySelector("#markup-editor-ta")?.addEventListener("input", (e) => { state.markup.content = e.target.value; });
    return;
  }

  if (!file) {
    toolbar.innerHTML = "";
    stage.innerHTML = `<div class="report-surface" style="text-align:center;padding:48px">
      <p style="margin:0 0 14px;color:var(--ink-secondary)">Upload a file to use <strong>${escapeHtml(tool.name)}</strong>.</p>
      <button type="button" class="btn btn-primary" id="stage-upload-btn">Browse files</button>
    </div>`;
    stage.querySelector("#stage-upload-btn")?.addEventListener("click", () => document.getElementById("file-input")?.click());
    return;
  }

  // Merge / Images to PDF ordered card list
  if (tool.id === "merge" || tool.id === "images_to_pdf") {
    const listFiles = tool.id === "images_to_pdf" ? state.files.filter((f) => f.category === "image") : state.files;
    toolbar.innerHTML = `<div class="toolbar-group"><span class="field-hint mono">${listFiles.length} files · drag cards to reorder</span></div>`;
    stage.innerHTML = `<div class="page-grid" id="merge-order-grid"></div>`;
    const grid = stage.querySelector("#merge-order-grid");
    let dragIdx = null;
    listFiles.forEach((f, idx) => {
      const tile = document.createElement("div");
      tile.className = "page-tile";
      tile.draggable = true;
      const canPreview = f.category === "pdf" || f.category === "image";
      tile.innerHTML = `
        <div class="page-thumb-wrap">
          ${canPreview
            ? `<img src="/api/render/${f.id}/page/0?width=280" loading="lazy" alt="${escapeHtml(f.name)}" />`
            : `<div class="page-blank-box" style="flex-direction:column;gap:4px"><span class="ext-badge">${escapeHtml(f.ext)}</span><span style="font-size:10px">${fmtBytes(f.size)}</span></div>`}
        </div>
        <div class="page-foot"><span>#${idx + 1}</span><span style="max-width:110px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(f.name)}</span></div>
      `;
      tile.addEventListener("dragstart", () => { dragIdx = idx; tile.classList.add("dragging"); });
      tile.addEventListener("dragend", () => { dragIdx = null; tile.classList.remove("dragging"); });
      tile.addEventListener("dragover", (e) => e.preventDefault());
      tile.addEventListener("drop", (e) => {
        e.preventDefault();
        if (dragIdx === null || dragIdx === idx) return;
        const [moved] = state.files.splice(dragIdx, 1);
        state.files.splice(idx, 0, moved);
        renderStudio();
      });
      grid.appendChild(tile);
    });
    return;
  }

  // Compare view
  if (tool.id === "compare") {
    toolbar.innerHTML = `<div class="toolbar-group"><span class="field-hint">Side-by-side visual &amp; text diff</span></div>`;
    if (state.compare.lastDiff) {
      renderCompareOutput(stage, state.compare.lastDiff);
      return;
    }
    const fa = state.files.find((f) => f.id === state.compare.file_a);
    const fb = state.files.find((f) => f.id === state.compare.file_b);
    stage.innerHTML = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:18px;width:100%;max-width:980px">
        <div class="report-surface" style="padding:14px;text-align:center">
          <div class="field-hint mono" style="margin-bottom:8px">DOC A · ${escapeHtml(fa?.name || "Select a file")}</div>
          ${fa ? `<img src="/api/render/${fa.id}/page/0?width=420" style="max-width:100%;border:1px solid var(--border);border-radius:4px" />` : `<div style="padding:60px 10px" class="field-hint">Pick Document A →</div>`}
        </div>
        <div class="report-surface" style="padding:14px;text-align:center">
          <div class="field-hint mono" style="margin-bottom:8px">DOC B · ${escapeHtml(fb?.name || "Select a second file")}</div>
          ${fb ? `<img src="/api/render/${fb.id}/page/0?width=420" style="max-width:100%;border:1px solid var(--border);border-radius:4px" />` : `<div style="padding:60px 10px" class="field-hint">Upload or load a second PDF →</div>`}
        </div>
      </div>`;
    return;
  }

  // Inspect / Sanitize / Metadata / Forms
  if (["inspect", "sanitize", "metadata", "forms"].includes(tool.id)) {
    toolbar.innerHTML = `<div class="toolbar-group"><span class="field-hint">${escapeHtml(file.name)}</span></div>`;
    stage.innerHTML = `<div class="report-surface"><div class="spinner dark"></div></div>`;
    ensureInspectLoaded(file).then((info) => {
      if (!info) return;
      if (tool.id === "metadata") renderMetadataCanvas(stage, info);
      else if (tool.id === "forms") renderFormFillerCanvas(stage, info);
      else renderInspectReport(stage, info);
    });
    return;
  }

  // Non-PDF guard for PDF-only tools
  if (file.category !== "pdf" && !(tool.id === "ocr" && file.category === "image")) {
    toolbar.innerHTML = "";
    stage.innerHTML = `<div class="report-surface" style="text-align:center;padding:44px">
      <p style="margin:0 0 12px"><strong>${escapeHtml(file.name)}</strong> is a <span class="mono">.${escapeHtml(file.ext)}</span> file.</p>
      <p class="field-hint" style="margin:0 0 18px">Convert it to PDF first or switch to the Universal Converter.</p>
      <button type="button" class="btn btn-primary" id="quick-to-pdf-btn">Convert to PDF now</button>
    </div>`;
    stage.querySelector("#quick-to-pdf-btn")?.addEventListener("click", () => quickConvertToPdf(file));
    return;
  }

  const totalPages = file.meta?.page_count || 1;
  syncOrgPagesForFile(file);

  // Page Grid (Organize / Split)
  if (tool.id === "organize" || tool.id === "split") {
    renderPageGrid({
      stage, toolbar, file, pages: state.orgPages, mode: tool.id,
      selectedSet: state.splitSelected, splitCuts: state.splitCuts, password: state.password,
      onUpdate: (kind) => {
        if (kind === "reset") {
          state.orgFileId = null;
          syncOrgPagesForFile(file);
        } else if (kind === "cuts" && state.splitCuts.size > 0) {
          // Automatically build range string from visual cuts!
          const cuts = [...state.splitCuts].sort((a, b) => a - b);
          const groups = [];
          let start = 1;
          cuts.forEach((c) => { groups.push(`${start}-${c + 1}`); start = c + 2; });
          groups.push(`${start}-${state.orgPages.length}`);
          state.splitRanges = groups.join(", ");
          state.splitMode = "ranges";
        } else if (kind === "selection" && state.splitSelected.size > 0) {
          const idxs = [...state.splitSelected].sort((a, b) => a - b).map((i) => i + 1);
          state.splitRanges = idxs.join(", ");
          state.splitMode = "single";
        }
        renderCanvasArea();
        renderInspector();
      },
    });
    return;
  }

  // Interactive single-page canvases
  renderInteractiveSinglePage({
    stage, toolbar, file, pageIndex: state.pageIndex, totalPages, password: state.password,
    onPageChange: (p) => { state.pageIndex = p; renderCanvasArea(); },
    overlaySetup: (overlay, extraTools) => {
      if (tool.id === "sign") {
        extraTools.innerHTML = `<span class="field-hint">${state.signItems.length} placed · drag to move, corner to resize</span>`;
        attachDraggableOverlayItems(overlay, state.signItems, state.pageIndex, () => renderCanvasArea());
      } else if (tool.id === "redact") {
        extraTools.innerHTML = `
          <span class="field-hint">Drag on page to add redaction box (${state.redactBoxes.length})</span>
          ${state.redactBoxes.length ? `<button type="button" class="btn btn-ghost btn-sm danger-text" id="clr-redact">Clear boxes</button>` : ""}`;
        extraTools.querySelector("#clr-redact")?.addEventListener("click", () => {
          state.redactBoxes = []; renderCanvasArea();
        });
        attachRedactionDrawing(overlay, state.redactBoxes, state.pageIndex, state.redactFill, () => renderCanvasArea());
      } else if (tool.id === "crop") {
        extraTools.innerHTML = `<span class="field-hint mono">X ${(state.crop.box.x * 100).toFixed(0)}% · Y ${(state.crop.box.y * 100).toFixed(0)}% · W ${(state.crop.box.w * 100).toFixed(0)}% · H ${(state.crop.box.h * 100).toFixed(0)}%</span>`;
        attachCropDrawing(overlay, state.crop.box, () => renderCanvasArea());
      } else if (tool.id === "watermark") {
        extraTools.innerHTML = `<span class="field-hint">Live preview</span>`;
        renderWatermarkLivePreview(overlay, state.watermark);
      }
    },
  });
}

function renderMetadataCanvas(stage, info) {
  const m = state.metaDraft || {};
  stage.innerHTML = `
    <div class="report-surface">
      <h4 style="margin:0 0 12px">Document properties</h4>
      <div class="field-row">
        <div class="field"><label class="field-label">Title</label><input class="input" id="meta-title" value="${escapeHtml(m.title)}" /></div>
        <div class="field"><label class="field-label">Author</label><input class="input" id="meta-author" value="${escapeHtml(m.author)}" /></div>
      </div>
      <div class="field-row">
        <div class="field"><label class="field-label">Subject</label><input class="input" id="meta-subject" value="${escapeHtml(m.subject)}" /></div>
        <div class="field"><label class="field-label">Keywords</label><input class="input" id="meta-keywords" value="${escapeHtml(m.keywords)}" /></div>
      </div>
      <div style="display:flex;align-items:center;justify-content:space-between;margin:18px 0 10px">
        <h4 style="margin:0">Outline bookmarks (TOC)</h4>
        <button type="button" class="btn btn-subtle btn-sm" id="add-toc-btn">+ Add bookmark</button>
      </div>
      <div id="toc-rows"></div>
    </div>`;
  const bind = (id, key) => stage.querySelector(id)?.addEventListener("input", (e) => { state.metaDraft[key] = e.target.value; });
  bind("#meta-title", "title"); bind("#meta-author", "author"); bind("#meta-subject", "subject"); bind("#meta-keywords", "keywords");
  const drawToc = () => {
    const c = stage.querySelector("#toc-rows");
    if (!state.tocDraft.length) { c.innerHTML = `<div class="field-hint">No bookmarks yet.</div>`; return; }
    c.innerHTML = state.tocDraft.map((t, i) => `
      <div style="display:grid;grid-template-columns:64px 1fr 72px 32px;gap:8px;margin-bottom:8px;align-items:center">
        <select class="select" data-i="${i}" data-k="level">
          ${[1, 2, 3].map((l) => `<option value="${l}" ${Number(t.level) === l ? "selected" : ""}>L${l}</option>`).join("")}
        </select>
        <input class="input" data-i="${i}" data-k="title" value="${escapeHtml(t.title)}" placeholder="Bookmark title" />
        <input class="input mono" type="number" min="1" max="${info.page_count}" data-i="${i}" data-k="page" value="${t.page}" />
        <button type="button" class="btn btn-ghost btn-sm danger-text" data-del="${i}">×</button>
      </div>`).join("");
    c.querySelectorAll("input,select").forEach((el) => {
      el.addEventListener("input", () => {
        const idx = Number(el.dataset.i);
        const k = el.dataset.k;
        state.tocDraft[idx][k] = k === "title" ? el.value : Number(el.value);
      });
    });
    c.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", () => { state.tocDraft.splice(Number(btn.dataset.del), 1); drawToc(); });
    });
  };
  drawToc();
  stage.querySelector("#add-toc-btn")?.addEventListener("click", () => {
    state.tocDraft.push({ level: 1, title: `Section ${state.tocDraft.length + 1}`, page: 1 });
    drawToc();
  });
}

function renderFormFillerCanvas(stage, info) {
  const fields = info.form_fields || [];
  if (!fields.length) {
    stage.innerHTML = `<div class="report-surface" style="text-align:center;padding:42px">
      <p style="margin:0 0 8px"><strong>No interactive AcroForm fields detected.</strong></p>
      <p class="field-hint" style="margin:0">Try the Sample PDF (page 3 has a live interactive field) or use <em>Sign &amp; Stamp</em> to overlay text on flat forms.</p>
    </div>`;
    return;
  }
  stage.innerHTML = `<div class="report-surface"><h4 style="margin:0 0 14px">Interactive form fields (${fields.length})</h4>` +
    fields.map((f) => {
      const val = state.formValues[f.name] ?? f.value ?? "";
      if (f.type === "CheckBox") {
        return `<label class="check-row"><span>${escapeHtml(f.name)} <span class="field-hint">p.${f.page}</span></span><input type="checkbox" data-fn="${escapeHtml(f.name)}" ${val ? "checked" : ""} /></label>`;
      }
      return `<div class="field"><label class="field-label"><span>${escapeHtml(f.name)}</span><span class="field-hint">Page ${f.page} · ${escapeHtml(f.type)}</span></label><input class="input" data-fn="${escapeHtml(f.name)}" value="${escapeHtml(val)}" /></div>`;
    }).join("") + `</div>`;
  stage.querySelectorAll("[data-fn]").forEach((el) => {
    el.addEventListener("input", () => {
      state.formValues[el.dataset.fn] = el.type === "checkbox" ? el.checked : el.value;
    });
  });
}

// ─── Right Inspector Controls ─────────────────────────────────────────────────
function renderInspector() {
  const head = document.getElementById("inspector-head");
  const body = document.getElementById("inspector-body");
  const foot = document.getElementById("inspector-foot");
  const tool = TOOL_MAP[state.activeTool] || TOOLS[0];
  head.innerHTML = `<h3>${escapeHtml(tool.name)}</h3><p>${escapeHtml(tool.desc)}</p>`;
  body.innerHTML = "";

  // Populate tool-specific inspector HTML + bindings
  const id = tool.id;
  if (id === "compress") {
    body.innerHTML = `
      <div class="preset-grid">
        ${[
          ["lossless", "Lossless", "Keep full DPI"],
          ["quality", "High Quality", "220 DPI print"],
          ["balanced", "Balanced", "144 DPI web"],
          ["extreme", "Extreme", "72 DPI smallest"],
        ].map(([k, t, s]) => `<button type="button" class="preset-btn ${state.compress.level === k && !state.compress.target_kb ? "active" : ""}" data-lvl="${k}"><strong>${t}</strong><span>${s}</span></button>`).join("")}
      </div>
      <div class="field">
        <label class="field-label"><span>Target max size (KB)</span><span class="field-hint">Optional</span></label>
        <input class="input mono" type="number" min="20" id="cmp-target-kb" placeholder="e.g. 200" value="${escapeHtml(state.compress.target_kb)}" />
        <span class="field-hint">Iteratively tunes DPI &amp; JPEG quality to fit under your exact KB limit.</span>
      </div>
      <label class="check-row"><span>Convert to grayscale</span><input type="checkbox" id="cmp-gray" ${state.compress.grayscale ? "checked" : ""} /></label>
      <label class="check-row"><span>Strip metadata &amp; XMP</span><input type="checkbox" id="cmp-strip" ${state.compress.strip_metadata ? "checked" : ""} /></label>
    `;
    body.querySelectorAll("[data-lvl]").forEach((b) => b.addEventListener("click", () => {
      state.compress.level = b.dataset.lvl; state.compress.target_kb = ""; renderInspector();
    }));
    body.querySelector("#cmp-target-kb")?.addEventListener("input", (e) => { state.compress.target_kb = e.target.value; });
    body.querySelector("#cmp-gray")?.addEventListener("change", (e) => { state.compress.grayscale = e.target.checked; });
    body.querySelector("#cmp-strip")?.addEventListener("change", (e) => { state.compress.strip_metadata = e.target.checked; });
  } else if (id === "split") {
    body.innerHTML = `
      <div class="field"><label class="field-label">Split mode</label>
        <select class="select" id="spl-mode">
          <option value="ranges" ${state.splitMode === "ranges" ? "selected" : ""}>By page ranges (→ ZIP)</option>
          <option value="single" ${state.splitMode === "single" ? "selected" : ""}>Extract selected into 1 PDF</option>
          <option value="every" ${state.splitMode === "every" ? "selected" : ""}>Every N pages (→ ZIP)</option>
          <option value="each" ${state.splitMode === "each" ? "selected" : ""}>Every single page (→ ZIP)</option>
          <option value="bookmarks" ${state.splitMode === "bookmarks" ? "selected" : ""}>By top-level bookmarks</option>
        </select>
      </div>
      ${["ranges", "single"].includes(state.splitMode) ? `<div class="field"><label class="field-label">Pages / ranges</label><input class="input mono" id="spl-ranges" placeholder="1-3, 4-5, 6-end" value="${escapeHtml(state.splitRanges)}" /><span class="field-hint">Tip: click pages to extract, or ✂ dividers between pages to split.</span></div>` : ""}
      ${state.splitMode === "every" ? `<div class="field"><label class="field-label">Pages per file</label><input class="input mono" type="number" min="1" id="spl-every" value="${state.splitEveryN}" /></div>` : ""}
    `;
    body.querySelector("#spl-mode")?.addEventListener("change", (e) => { state.splitMode = e.target.value; renderInspector(); });
    body.querySelector("#spl-ranges")?.addEventListener("input", (e) => { state.splitRanges = e.target.value; });
    body.querySelector("#spl-every")?.addEventListener("input", (e) => { state.splitEveryN = Number(e.target.value) || 1; });
  } else if (id === "organize") {
    body.innerHTML = `<p class="field-hint" style="margin:0 0 12px">Drag tiles on the canvas to reorder pages. Hover any page to rotate, duplicate, or delete. Output keeps crisp vector fidelity.</p>
      <div class="kv-box"><span>Final page count</span><strong>${state.orgPages.length}</strong></div>`;
  } else if (id === "merge") {
    body.innerHTML = `
      <div class="field"><label class="field-label">Output filename</label><input class="input" id="mrg-name" value="${escapeHtml(state.merge.output_name)}" /></div>
      <div class="field"><label class="field-label">Normalize page size</label>
        <select class="select" id="mrg-size">
          <option value="" ${!state.merge.normalize_size ? "selected" : ""}>Keep original sizes</option>
          <option value="a4" ${state.merge.normalize_size === "a4" ? "selected" : ""}>A4</option>
          <option value="letter" ${state.merge.normalize_size === "letter" ? "selected" : ""}>Letter</option>
          <option value="legal" ${state.merge.normalize_size === "legal" ? "selected" : ""}>Legal</option>
        </select>
      </div>
      <label class="check-row"><span>Add bookmark per source file</span><input type="checkbox" id="mrg-bm" ${state.merge.add_bookmarks ? "checked" : ""} /></label>
      <p class="field-hint">Tip: You can merge mixed PDFs, DOCX, XLSX, PPTX, Markdown, and images directly.</p>`;
    body.querySelector("#mrg-name")?.addEventListener("input", (e) => { state.merge.output_name = e.target.value; });
    body.querySelector("#mrg-size")?.addEventListener("change", (e) => { state.merge.normalize_size = e.target.value; });
    body.querySelector("#mrg-bm")?.addEventListener("change", (e) => { state.merge.add_bookmarks = e.target.checked; });
  } else if (id === "watermark") {
    const wm = state.watermark;
    body.innerHTML = `
      <div class="field"><label class="field-label">Watermark text</label><input class="input" id="wm-text" value="${escapeHtml(wm.text)}" /></div>
      <div class="field-row">
        <div class="field"><label class="field-label">Color</label><input type="color" id="wm-color" value="${escapeHtml(wm.color)}" /></div>
        <div class="field"><label class="field-label">Layer</label>
          <select class="select" id="wm-layer"><option value="over" ${wm.layer === "over" ? "selected" : ""}>Over content</option><option value="under" ${wm.layer === "under" ? "selected" : ""}>Behind text</option></select>
        </div>
      </div>
      <div class="field"><label class="field-label"><span>Opacity</span><span class="mono">${Math.round(wm.opacity * 100)}%</span></label><input type="range" min="0.05" max="0.95" step="0.01" id="wm-op" value="${wm.opacity}" /></div>
      <div class="field"><label class="field-label"><span>Font size</span><span class="mono">${wm.font_size}pt</span></label><input type="range" min="16" max="110" step="1" id="wm-fs" value="${wm.font_size}" /></div>
      <div class="field"><label class="field-label"><span>Rotation</span><span class="mono">${wm.rotation}°</span></label><input type="range" min="-90" max="90" step="1" id="wm-rot" value="${wm.rotation}" /></div>
      <label class="check-row"><span>Tiled diagonal grid</span><input type="checkbox" id="wm-tiled" ${wm.tiled ? "checked" : ""} /></label>
      <div class="field"><label class="field-label">Page range (optional)</label><input class="input mono" id="wm-range" placeholder="All pages" value="${escapeHtml(wm.page_range)}" /></div>
      <div class="field">
        <button type="button" class="btn btn-subtle btn-sm" id="wm-logo-btn">${wm.image_data_url ? "Replace image logo" : "Use image / logo instead"}</button>
        ${wm.image_data_url ? `<button type="button" class="btn btn-ghost btn-sm danger-text" id="wm-logo-clr">Clear logo</button>` : ""}
      </div>`;
    const refresh = () => { renderCanvasArea(); };
    body.querySelector("#wm-text")?.addEventListener("input", (e) => { wm.text = e.target.value; refresh(); });
    body.querySelector("#wm-color")?.addEventListener("input", (e) => { wm.color = e.target.value; refresh(); });
    body.querySelector("#wm-layer")?.addEventListener("change", (e) => { wm.layer = e.target.value; });
    body.querySelector("#wm-op")?.addEventListener("input", (e) => { wm.opacity = Number(e.target.value); refresh(); });
    body.querySelector("#wm-fs")?.addEventListener("input", (e) => { wm.font_size = Number(e.target.value); refresh(); });
    body.querySelector("#wm-rot")?.addEventListener("input", (e) => { wm.rotation = Number(e.target.value); refresh(); });
    body.querySelector("#wm-tiled")?.addEventListener("change", (e) => { wm.tiled = e.target.checked; refresh(); });
    body.querySelector("#wm-range")?.addEventListener("input", (e) => { wm.page_range = e.target.value; });
    body.querySelector("#wm-logo-btn")?.addEventListener("click", () => document.getElementById("wm-image-input")?.click());
    body.querySelector("#wm-logo-clr")?.addEventListener("click", () => { wm.image_data_url = ""; renderStudio(); });
  } else if (id === "sign") {
    body.innerHTML = `
      <div class="segmented" style="margin-bottom:12px">
        <button type="button" class="${state.sigMode === "draw" ? "active" : ""}" data-sm="draw">Draw</button>
        <button type="button" class="${state.sigMode === "type" ? "active" : ""}" data-sm="type">Type</button>
        <button type="button" class="${state.sigMode === "upload" ? "active" : ""}" data-sm="upload">Image</button>
      </div>
      ${state.sigMode === "draw" ? `
        <div class="sig-pad-wrap"><canvas id="sig-pad-canvas" width="310" height="130"></canvas></div>
        <div style="display:flex;gap:6px;margin:8px 0 12px">
          <button type="button" class="btn btn-dark btn-sm" style="flex:1" id="sig-place-btn">Place on page</button>
          <button type="button" class="btn btn-subtle btn-sm" id="sig-clear-btn">Clear</button>
        </div>` : ""}
      ${state.sigMode === "type" ? `
        <div class="field"><input class="input" id="sig-typed" value="${escapeHtml(state.sigTypedText)}" placeholder="Your name" /></div>
        <button type="button" class="btn btn-dark btn-sm" style="width:100%;margin-bottom:12px" id="sig-type-place">Place typed signature</button>` : ""}
      ${state.sigMode === "upload" ? `
        <button type="button" class="btn btn-subtle btn-sm" style="width:100%;margin-bottom:12px" id="sig-up-btn">Upload PNG / JPG signature</button>` : ""}
      <div class="field-row" style="margin-bottom:10px">
        <div class="field"><label class="field-label">Ink color</label><input type="color" id="sig-color" value="${escapeHtml(state.sigColor)}" /></div>
        <label class="check-row" style="padding-top:18px"><span>All pages</span><input type="checkbox" id="sig-all" ${state.signApplyAll ? "checked" : ""} /></label>
      </div>
      <div class="field-label" style="margin-bottom:6px">Quick stamps</div>
      <div style="display:flex;flex-wrap:wrap;gap:5px;margin-bottom:12px">
        ${["APPROVED", "CONFIDENTIAL", "DRAFT", "PAID", "FINAL", "VOID"].map((st) => `<button type="button" class="btn btn-subtle btn-sm" data-stamp="${st}">${st}</button>`).join("")}
      </div>
      <div style="display:flex;gap:6px">
        <button type="button" class="btn btn-subtle btn-sm" style="flex:1" id="add-note-btn">+ Text note</button>
        <button type="button" class="btn btn-subtle btn-sm" style="flex:1" id="add-hl-btn">+ Highlight</button>
      </div>`;
    body.querySelectorAll("[data-sm]").forEach((b) => b.addEventListener("click", () => { state.sigMode = b.dataset.sm; renderInspector(); }));
    body.querySelector("#sig-color")?.addEventListener("input", (e) => { state.sigColor = e.target.value; });
    body.querySelector("#sig-all")?.addEventListener("change", (e) => { state.signApplyAll = e.target.checked; });
    body.querySelector("#sig-up-btn")?.addEventListener("click", () => document.getElementById("sig-upload-input")?.click());
    body.querySelectorAll("[data-stamp]").forEach((b) => b.addEventListener("click", () => {
      state.signItems.push({ type: "stamp", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.58, y: 0.10, w: 0.28, h: 0.075, label: b.dataset.stamp, color: b.dataset.stamp === "APPROVED" || b.dataset.stamp === "PAID" ? "#1b7f4d" : "#D63B25" });
      renderCanvasArea();
    }));
    body.querySelector("#add-note-btn")?.addEventListener("click", () => {
      const txt = prompt("Enter text to place on page:", "Verified");
      if (!txt) return;
      state.signItems.push({ type: "text", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.12, y: 0.2, w: 0.36, h: 0.06, text: txt, font_size: 13, color: state.sigColor });
      renderCanvasArea();
    });
    body.querySelector("#add-hl-btn")?.addEventListener("click", () => {
      state.signItems.push({ type: "highlight", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.12, y: 0.3, w: 0.45, h: 0.04, color: "#facc15", opacity: 0.3 });
      renderCanvasArea();
    });
    body.querySelector("#sig-typed")?.addEventListener("input", (e) => { state.sigTypedText = e.target.value; });
    body.querySelector("#sig-type-place")?.addEventListener("click", () => {
      const c = document.createElement("canvas"); c.width = 480; c.height = 140;
      const ctx = c.getContext("2d");
      ctx.font = "600 72px Caveat, cursive, serif";
      ctx.fillStyle = state.sigColor;
      ctx.textBaseline = "middle";
      ctx.fillText(state.sigTypedText || "Signature", 18, 72);
      state.signItems.push({ type: "image", page: state.signApplyAll ? "all" : state.pageIndex, x: 0.10, y: 0.72, w: 0.34, h: 0.10, data_url: c.toDataURL("image/png") });
      renderCanvasArea();
    });
    if (state.sigMode === "draw") setupSignaturePad(body);
  } else if (id === "redact") {
    const patterns = state.caps?.redaction_patterns || ["email", "phone", "ssn", "credit_card", "url", "ipv4", "date"];
    body.innerHTML = `
      <p class="field-hint" style="margin:0 0 12px">True content-stream redaction permanently deletes underlying text &amp; image pixels.</p>
      <div class="field"><label class="field-label">Keywords to redact (comma-separated)</label><input class="input" id="red-kw" placeholder="secret, acme, john doe" value="${escapeHtml(state.redactKeywords)}" /></div>
      <div class="field-label" style="margin-bottom:4px">Auto-detect PII patterns</div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 8px;margin-bottom:12px">
        ${patterns.map((p) => `<label class="check-row" style="padding:4px 0"><span class="mono" style="font-size:12px">${p}</span><input type="checkbox" data-pat="${p}" ${state.redactPatterns.includes(p) ? "checked" : ""} /></label>`).join("")}
      </div>
      <div class="field"><label class="field-label">Custom regex</label><input class="input mono" id="red-rx" placeholder="\\bACCT-\\d{6}\\b" value="${escapeHtml(state.redactCustomRegex)}" /></div>
      <div class="field"><label class="field-label">Redaction box color</label><input type="color" id="red-fill" value="${escapeHtml(state.redactFill)}" /></div>`;
    body.querySelector("#red-kw")?.addEventListener("input", (e) => { state.redactKeywords = e.target.value; });
    body.querySelector("#red-rx")?.addEventListener("input", (e) => { state.redactCustomRegex = e.target.value; });
    body.querySelector("#red-fill")?.addEventListener("input", (e) => { state.redactFill = e.target.value; renderCanvasArea(); });
    body.querySelectorAll("[data-pat]").forEach((cb) => cb.addEventListener("change", () => {
      const p = cb.dataset.pat;
      state.redactPatterns = cb.checked ? [...new Set([...state.redactPatterns, p])] : state.redactPatterns.filter((x) => x !== p);
    }));
  } else if (id === "crop") {
    body.innerHTML = `
      <div class="segmented" style="margin-bottom:12px">
        <button type="button" class="${state.crop.mode === "box" ? "active" : ""}" data-cm="box">Visual Box</button>
        <button type="button" class="${state.crop.mode === "auto" ? "active" : ""}" data-cm="auto">Auto-Trim</button>
        <button type="button" class="${state.crop.mode === "margins" ? "active" : ""}" data-cm="margins">Margins</button>
      </div>
      ${state.crop.mode !== "box" ? `<div class="field"><label class="field-label">${state.crop.mode === "auto" ? "Padding (mm)" : "Trim each edge (mm)"}</label><input class="input mono" type="number" id="crp-mm" value="${state.crop.margin_mm}" /></div>` : `<p class="field-hint">Drag across the page preview to draw the exact crop rectangle.</p>`}
      <div class="field"><label class="field-label">Apply to</label>
        <select class="select" id="crp-par"><option value="all" ${state.crop.apply_parity === "all" ? "selected" : ""}>All pages</option><option value="odd" ${state.crop.apply_parity === "odd" ? "selected" : ""}>Odd pages</option><option value="even" ${state.crop.apply_parity === "even" ? "selected" : ""}>Even pages</option></select>
      </div>
      <div class="field"><label class="field-label">Page range (optional)</label><input class="input mono" id="crp-range" placeholder="All pages" value="${escapeHtml(state.crop.page_range)}" /></div>`;
    body.querySelectorAll("[data-cm]").forEach((b) => b.addEventListener("click", () => { state.crop.mode = b.dataset.cm; renderInspector(); }));
    body.querySelector("#crp-mm")?.addEventListener("input", (e) => { state.crop.margin_mm = Number(e.target.value) || 0; });
    body.querySelector("#crp-par")?.addEventListener("change", (e) => { state.crop.apply_parity = e.target.value; });
    body.querySelector("#crp-range")?.addEventListener("input", (e) => { state.crop.page_range = e.target.value; });
  } else if (id === "page_numbers") {
    const n = state.nums;
    body.innerHTML = `
      <div class="field"><label class="field-label">Format template</label><input class="input mono" id="num-fmt" value="${escapeHtml(n.fmt)}" /><span class="field-hint">Tokens: {n}, {total}</span></div>
      <div class="field"><label class="field-label">Bates prefix (optional)</label><input class="input mono" id="num-bates" placeholder="e.g. EXH-" value="${escapeHtml(n.bates_prefix)}" /></div>
      <div class="field"><label class="field-label">Position</label>
        <select class="select" id="num-pos">
          ${["bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left"].map((p) => `<option value="${p}" ${n.position === p ? "selected" : ""}>${p}</option>`).join("")}
        </select>
      </div>
      <div class="field-row">
        <div class="field"><label class="field-label">Start #</label><input class="input mono" type="number" id="num-start" value="${n.start_num}" /></div>
        <div class="field"><label class="field-label">Font pt</label><input class="input mono" type="number" id="num-fs" value="${n.font_size}" /></div>
      </div>
      <label class="check-row"><span>Skip first / cover page</span><input type="checkbox" id="num-skip" ${n.skip_first ? "checked" : ""} /></label>`;
    body.querySelector("#num-fmt")?.addEventListener("input", (e) => { n.fmt = e.target.value; });
    body.querySelector("#num-bates")?.addEventListener("input", (e) => { n.bates_prefix = e.target.value; });
    body.querySelector("#num-pos")?.addEventListener("change", (e) => { n.position = e.target.value; });
    body.querySelector("#num-start")?.addEventListener("input", (e) => { n.start_num = Number(e.target.value) || 1; });
    body.querySelector("#num-fs")?.addEventListener("input", (e) => { n.font_size = Number(e.target.value) || 9.5; });
    body.querySelector("#num-skip")?.addEventListener("change", (e) => { n.skip_first = e.target.checked; });
  } else if (id === "header_footer") {
    const h = state.hf;
    body.innerHTML = `
      <span class="field-hint" style="display:block;margin-bottom:10px">Tokens: {title}, {filename}, {date}, {n}, {total}</span>
      <div class="field"><label class="field-label">Header left / right</label><div class="field-row"><input class="input" id="hf-hl" value="${escapeHtml(h.header_left)}" /><input class="input" id="hf-hr" value="${escapeHtml(h.header_right)}" /></div></div>
      <div class="field"><label class="field-label">Header center</label><input class="input" id="hf-hc" value="${escapeHtml(h.header_center)}" /></div>
      <div class="field"><label class="field-label">Footer left / right</label><div class="field-row"><input class="input" id="hf-fl" value="${escapeHtml(h.footer_left)}" /><input class="input" id="hf-fr" value="${escapeHtml(h.footer_right)}" /></div></div>
      <div class="field"><label class="field-label">Footer center</label><input class="input" id="hf-fc" value="${escapeHtml(h.footer_center)}" /></div>
      <label class="check-row"><span>Subtle divider lines</span><input type="checkbox" id="hf-div" ${h.divider_line ? "checked" : ""} /></label>
      <label class="check-row"><span>Skip first page</span><input type="checkbox" id="hf-skip" ${h.skip_first ? "checked" : ""} /></label>`;
    [["#hf-hl", "header_left"], ["#hf-hc", "header_center"], ["#hf-hr", "header_right"], ["#hf-fl", "footer_left"], ["#hf-fc", "footer_center"], ["#hf-fr", "footer_right"]]
      .forEach(([sel, k]) => body.querySelector(sel)?.addEventListener("input", (e) => { h[k] = e.target.value; }));
    body.querySelector("#hf-div")?.addEventListener("change", (e) => { h.divider_line = e.target.checked; });
    body.querySelector("#hf-skip")?.addEventListener("change", (e) => { h.skip_first = e.target.checked; });
  } else if (id === "protect") {
    const p = state.protect;
    body.innerHTML = `
      <div class="field"><label class="field-label">User (open) password</label><input class="input" type="password" id="pr-pw" value="${escapeHtml(p.password)}" /></div>
      <div class="field"><label class="field-label">Owner password (optional)</label><input class="input" type="password" id="pr-opw" value="${escapeHtml(p.owner_password)}" /></div>
      <label class="check-row"><span>Allow printing</span><input type="checkbox" id="pr-print" ${p.allow_print ? "checked" : ""} /></label>
      <label class="check-row"><span>Allow copying text</span><input type="checkbox" id="pr-copy" ${p.allow_copy ? "checked" : ""} /></label>
      <label class="check-row"><span>Allow modifying pages</span><input type="checkbox" id="pr-mod" ${p.allow_modify ? "checked" : ""} /></label>
      <label class="check-row"><span>Allow form filling</span><input type="checkbox" id="pr-form" ${p.allow_forms ? "checked" : ""} /></label>`;
    body.querySelector("#pr-pw")?.addEventListener("input", (e) => { p.password = e.target.value; });
    body.querySelector("#pr-opw")?.addEventListener("input", (e) => { p.owner_password = e.target.value; });
    body.querySelector("#pr-print")?.addEventListener("change", (e) => { p.allow_print = e.target.checked; });
    body.querySelector("#pr-copy")?.addEventListener("change", (e) => { p.allow_copy = e.target.checked; });
    body.querySelector("#pr-mod")?.addEventListener("change", (e) => { p.allow_modify = e.target.checked; });
    body.querySelector("#pr-form")?.addEventListener("change", (e) => { p.allow_forms = e.target.checked; });
  } else if (id === "unlock") {
    body.innerHTML = `<div class="field"><label class="field-label">Current password</label><input class="input" type="password" id="ul-pw" value="${escapeHtml(state.unlock.password)}" /></div>`;
    body.querySelector("#ul-pw")?.addEventListener("input", (e) => { state.unlock.password = e.target.value; });
  } else if (id === "flatten") {
    body.innerHTML = `<div class="field"><label class="field-label">Flatten mode</label>
      <select class="select" id="flt-mode"><option value="annotations" ${state.flatten.mode === "annotations" ? "selected" : ""}>Vector bake annotations &amp; forms</option><option value="rasterize" ${state.flatten.mode === "rasterize" ? "selected" : ""}>Full rasterize (maximum lock)</option></select>
    </div>${state.flatten.mode === "rasterize" ? `<div class="field"><label class="field-label">DPI</label><input class="input mono" type="number" id="flt-dpi" value="${state.flatten.dpi}" /></div>` : ""}`;
    body.querySelector("#flt-mode")?.addEventListener("change", (e) => { state.flatten.mode = e.target.value; renderInspector(); });
    body.querySelector("#flt-dpi")?.addEventListener("input", (e) => { state.flatten.dpi = Number(e.target.value) || 200; });
  } else if (id === "ocr") {
    const langs = state.caps?.ocr_languages?.length ? state.caps.ocr_languages : ["eng"];
    body.innerHTML = `
      <div class="field"><label class="field-label">Output mode</label>
        <select class="select" id="ocr-mode"><option value="pdf" ${state.ocr.output_mode === "pdf" ? "selected" : ""}>Searchable PDF (invisible text layer)</option><option value="txt" ${state.ocr.output_mode === "txt" ? "selected" : ""}>Plain text (.txt)</option></select>
      </div>
      <div class="field-row">
        <div class="field"><label class="field-label">Language</label><select class="select" id="ocr-lang">${langs.map((l) => `<option value="${l}" ${state.ocr.lang === l ? "selected" : ""}>${l}</option>`).join("")}</select></div>
        <div class="field"><label class="field-label">Scan DPI</label><input class="input mono" type="number" id="ocr-dpi" value="${state.ocr.dpi}" /></div>
      </div>`;
    body.querySelector("#ocr-mode")?.addEventListener("change", (e) => { state.ocr.output_mode = e.target.value; });
    body.querySelector("#ocr-lang")?.addEventListener("change", (e) => { state.ocr.lang = e.target.value; });
    body.querySelector("#ocr-dpi")?.addEventListener("input", (e) => { state.ocr.dpi = Number(e.target.value) || 220; });
  } else if (id === "nup") {
    const n = state.nup;
    body.innerHTML = `
      <label class="check-row"><span>Saddle-stitch booklet imposition</span><input type="checkbox" id="nup-bk" ${n.booklet ? "checked" : ""} /></label>
      ${!n.booklet ? `<div class="field"><label class="field-label">Pages per sheet</label><select class="select" id="nup-n">${[2, 4, 6, 9, 16].map((v) => `<option value="${v}" ${n.n === v ? "selected" : ""}>${v}-up</option>`).join("")}</select></div>` : ""}
      <div class="field"><label class="field-label">Sheet size</label><select class="select" id="nup-sz">${["a4", "letter", "a3", "legal"].map((s) => `<option value="${s}" ${n.sheet_size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>
      <label class="check-row"><span>Draw hairline borders</span><input type="checkbox" id="nup-bdr" ${n.draw_border ? "checked" : ""} /></label>`;
    body.querySelector("#nup-bk")?.addEventListener("change", (e) => { n.booklet = e.target.checked; renderInspector(); });
    body.querySelector("#nup-n")?.addEventListener("change", (e) => { n.n = Number(e.target.value); });
    body.querySelector("#nup-sz")?.addEventListener("change", (e) => { n.sheet_size = e.target.value; });
    body.querySelector("#nup-bdr")?.addEventListener("change", (e) => { n.draw_border = e.target.checked; });
  } else if (id === "resize") {
    const r = state.resize;
    body.innerHTML = `
      <div class="field"><label class="field-label">Target size</label><select class="select" id="rsz-sz">${["a4", "a3", "a5", "letter", "legal", "tabloid", "b5", "custom"].map((s) => `<option value="${s}" ${r.size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>
      ${r.size === "custom" ? `<div class="field-row"><div class="field"><label class="field-label">Width mm</label><input class="input mono" type="number" id="rsz-w" value="${r.custom_w_mm}" /></div><div class="field"><label class="field-label">Height mm</label><input class="input mono" type="number" id="rsz-h" value="${r.custom_h_mm}" /></div></div>` : ""}
      <div class="field"><label class="field-label">Orientation</label><select class="select" id="rsz-ori"><option value="auto" ${r.orientation === "auto" ? "selected" : ""}>Auto (match page)</option><option value="portrait" ${r.orientation === "portrait" ? "selected" : ""}>Portrait</option><option value="landscape" ${r.orientation === "landscape" ? "selected" : ""}>Landscape</option></select></div>`;
    body.querySelector("#rsz-sz")?.addEventListener("change", (e) => { r.size = e.target.value; renderInspector(); });
    body.querySelector("#rsz-w")?.addEventListener("input", (e) => { r.custom_w_mm = Number(e.target.value) || 210; });
    body.querySelector("#rsz-h")?.addEventListener("input", (e) => { r.custom_h_mm = Number(e.target.value) || 297; });
    body.querySelector("#rsz-ori")?.addEventListener("change", (e) => { r.orientation = e.target.value; });
  } else if (id === "color") {
    body.innerHTML = `
      <div class="segmented" style="margin-bottom:12px">
        <button type="button" class="${state.color.mode === "grayscale" ? "active" : ""}" data-cm="grayscale">Grayscale</button>
        <button type="button" class="${state.color.mode === "bw" ? "active" : ""}" data-cm="bw">Pure B&amp;W</button>
      </div>
      ${state.color.mode === "bw" ? `<div class="field"><label class="field-label"><span>Threshold</span><span class="mono">${state.color.threshold}</span></label><input type="range" min="60" max="240" id="clr-th" value="${state.color.threshold}" /></div>` : ""}
      <div class="field"><label class="field-label">DPI</label><input class="input mono" type="number" id="clr-dpi" value="${state.color.dpi}" /></div>`;
    body.querySelectorAll("[data-cm]").forEach((b) => b.addEventListener("click", () => { state.color.mode = b.dataset.cm; renderInspector(); }));
    body.querySelector("#clr-th")?.addEventListener("input", (e) => { state.color.threshold = Number(e.target.value); });
    body.querySelector("#clr-dpi")?.addEventListener("input", (e) => { state.color.dpi = Number(e.target.value) || 180; });
  } else if (id === "repair") {
    body.innerHTML = `<label class="check-row"><span>Linearize (Fast Web View)</span><input type="checkbox" id="rep-lin" ${state.repair.linearize ? "checked" : ""} /></label>`;
    body.querySelector("#rep-lin")?.addEventListener("change", (e) => { state.repair.linearize = e.target.checked; });
  } else if (id === "pdf_to_images") {
    const p = state.p2i;
    body.innerHTML = `
      <div class="field"><label class="field-label">Output format</label><select class="select" id="p2i-fmt">${["png", "jpg", "webp", "tiff", "svg"].map((f) => `<option value="${f}" ${p.fmt === f ? "selected" : ""}>${f.toUpperCase()}</option>`).join("")}</select></div>
      <div class="field-row">
        <div class="field"><label class="field-label">DPI</label><input class="input mono" type="number" min="72" max="600" id="p2i-dpi" value="${p.dpi}" /></div>
        <div class="field"><label class="field-label">Quality</label><input class="input mono" type="number" min="20" max="100" id="p2i-q" value="${p.quality}" /></div>
      </div>
      <div class="field"><label class="field-label">Page range (optional)</label><input class="input mono" id="p2i-rng" placeholder="All pages" value="${escapeHtml(p.page_range)}" /></div>`;
    body.querySelector("#p2i-fmt")?.addEventListener("change", (e) => { p.fmt = e.target.value; });
    body.querySelector("#p2i-dpi")?.addEventListener("input", (e) => { p.dpi = Number(e.target.value) || 180; });
    body.querySelector("#p2i-q")?.addEventListener("input", (e) => { p.quality = Number(e.target.value) || 90; });
    body.querySelector("#p2i-rng")?.addEventListener("input", (e) => { p.page_range = e.target.value; });
  } else if (id === "images_to_pdf") {
    const i = state.i2p;
    body.innerHTML = `
      <div class="field"><label class="field-label">Output filename</label><input class="input" id="i2p-name" value="${escapeHtml(i.output_name)}" /></div>
      <div class="field-row">
        <div class="field"><label class="field-label">Page size</label><select class="select" id="i2p-sz">${["a4", "letter", "fit", "a3", "legal"].map((s) => `<option value="${s}" ${i.page_size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>
        <div class="field"><label class="field-label">Margin (mm)</label><input class="input mono" type="number" id="i2p-m" value="${i.margin_mm}" /></div>
      </div>
      <div class="field"><label class="field-label">JPEG quality</label><input type="range" min="30" max="100" id="i2p-q" value="${i.quality}" /></div>`;
    body.querySelector("#i2p-name")?.addEventListener("input", (e) => { i.output_name = e.target.value; });
    body.querySelector("#i2p-sz")?.addEventListener("change", (e) => { i.page_size = e.target.value; });
    body.querySelector("#i2p-m")?.addEventListener("input", (e) => { i.margin_mm = Number(e.target.value) || 0; });
    body.querySelector("#i2p-q")?.addEventListener("input", (e) => { i.quality = Number(e.target.value); });
  } else if (id === "extract_tables") {
    body.innerHTML = `<div class="field"><label class="field-label">Export format</label><select class="select" id="tbl-fmt"><option value="xlsx" ${state.tbl.fmt === "xlsx" ? "selected" : ""}>Excel (.xlsx)</option><option value="csv" ${state.tbl.fmt === "csv" ? "selected" : ""}>CSV</option><option value="json" ${state.tbl.fmt === "json" ? "selected" : ""}>JSON</option></select></div>`;
    body.querySelector("#tbl-fmt")?.addEventListener("change", (e) => { state.tbl.fmt = e.target.value; });
  } else if (id === "compare" || id === "interleave") {
    const target = id === "compare" ? state.compare : state.interleave;
    const opts = state.files.map((f) => `<option value="${f.id}">${escapeHtml(f.name)}</option>`).join("");
    body.innerHTML = `
      <div class="field"><label class="field-label">Document A (Front / Original)</label><select class="select" id="du-a">${opts}</select></div>
      <div class="field"><label class="field-label">Document B (Back / Revised)</label><select class="select" id="du-b">${opts}</select></div>
      ${id === "interleave" ? `<label class="check-row"><span>Reverse Document B order</span><input type="checkbox" id="ilv-rev" ${state.interleave.reverse_b ? "checked" : ""} /></label>` : ""}`;
    const sa = body.querySelector("#du-a"); const sb = body.querySelector("#du-b");
    if (sa) { sa.value = target.file_a || state.files[0]?.id || ""; target.file_a = sa.value; sa.addEventListener("change", () => { target.file_a = sa.value; renderCanvasArea(); }); }
    if (sb) { sb.value = target.file_b || state.files[1]?.id || state.files[0]?.id || ""; target.file_b = sb.value; sb.addEventListener("change", () => { target.file_b = sb.value; renderCanvasArea(); }); }
    body.querySelector("#ilv-rev")?.addEventListener("change", (e) => { state.interleave.reverse_b = e.target.checked; });
  } else if (id === "markup_to_pdf") {
    body.innerHTML = `
      <div class="field"><label class="field-label">Source type</label><select class="select" id="mk-type"><option value="markdown" ${state.markup.source_type === "markdown" ? "selected" : ""}>Markdown</option><option value="html" ${state.markup.source_type === "html" ? "selected" : ""}>Raw HTML</option></select></div>
      <div class="field"><label class="field-label">Output filename</label><input class="input" id="mk-name" value="${escapeHtml(state.markup.output_name)}" /></div>`;
    body.querySelector("#mk-type")?.addEventListener("change", (e) => { state.markup.source_type = e.target.value; renderCanvasArea(); });
    body.querySelector("#mk-name")?.addEventListener("input", (e) => { state.markup.output_name = e.target.value; });
  } else if (id === "forms") {
    body.innerHTML = `<label class="check-row"><span>Flatten filled fields (make read-only)</span><input type="checkbox" id="frm-flat" ${state.flatten.mode === "annotations" ? "" : "checked"} /></label>`;
  } else if (id === "inspect") {
    body.innerHTML = `<p class="field-hint">Audit report shown on the left. Run <em>Sanitize &amp; Scrub</em> if you want to strip hidden metadata, XMP, annotations, and scripts.</p>`;
  } else if (id === "sanitize") {
    body.innerHTML = `<p class="field-hint">Removes XMP streams, Info metadata, embedded attachments, annotations, launch links, JavaScript, and OpenAction hooks.</p>`;
  } else if (id === "metadata") {
    body.innerHTML = `<p class="field-hint">Edit document properties and outline bookmarks on the left, then save a clean updated PDF.</p>`;
  }

  // Last result card pinned at top of inspector for instant visibility
  if (state.lastResult) {
    const rc = buildResultCard(state.lastResult);
    rc.style.marginTop = "0";
    rc.style.marginBottom = "14px";
    body.prepend(rc);
    body.scrollTop = 0;
  }

  // Primary Action Button
  const isNoAction = id === "inspect";
  foot.innerHTML = isNoAction
    ? `<button type="button" class="btn btn-subtle btn-lg" id="ins-sanitize-shortcut">Sanitize this PDF</button>`
    : `<button type="button" class="btn btn-primary btn-lg" id="run-tool-btn" ${state.busy ? "disabled" : ""}>${state.busy ? '<span class="spinner"></span> Processing…' : `Run ${escapeHtml(tool.name)}`}</button>`;
  foot.querySelector("#run-tool-btn")?.addEventListener("click", runActiveTool);
  foot.querySelector("#ins-sanitize-shortcut")?.addEventListener("click", () => selectTool("sanitize"));
}

function setupSignaturePad(body) {
  const canvas = body.querySelector("#sig-pad-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  ctx.lineWidth = 2.6;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  let drawing = false;
  let hasInk = false;
  const pt = (e) => {
    const r = canvas.getBoundingClientRect();
    return [(e.clientX - r.left) * (canvas.width / r.width), (e.clientY - r.top) * (canvas.height / r.height)];
  };
  canvas.addEventListener("pointerdown", (e) => {
    drawing = true; hasInk = true;
    ctx.strokeStyle = state.sigColor;
    const [x, y] = pt(e);
    ctx.beginPath(); ctx.moveTo(x, y);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const [x, y] = pt(e);
    ctx.lineTo(x, y); ctx.stroke();
  });
  window.addEventListener("pointerup", () => { drawing = false; });
  body.querySelector("#sig-clear-btn")?.addEventListener("click", () => {
    ctx.clearRect(0, 0, canvas.width, canvas.height); hasInk = false;
  });
  body.querySelector("#sig-place-btn")?.addEventListener("click", () => {
    if (!hasInk) { toast("Draw your signature first", "error"); return; }
    state.signItems.push({
      type: "image", page: state.signApplyAll ? "all" : state.pageIndex,
      x: 0.10, y: 0.72, w: 0.30, h: 0.11, data_url: canvas.toDataURL("image/png"),
    });
    renderCanvasArea();
  });
}

function buildResultCard(res) {
  const card = document.createElement("div");
  card.className = "result-card";
  const pct = res.delta_pct;
  const pillText = pct > 0 ? `−${pct}%` : pct < 0 ? `+${Math.abs(pct)}%` : `${res.elapsed_ms || 0} ms`;
  card.innerHTML = `
    <div class="result-card-top">
      <div class="result-name">${escapeHtml(res.name)}</div>
      <span class="result-pill ${pct <= 0 ? "neutral" : ""}">${pillText}</span>
    </div>
    <div class="result-metrics">${fmtBytes(res.source_bytes)} → <strong>${fmtBytes(res.size)}</strong> · ${res.elapsed_ms || 0} ms</div>
    <div class="result-actions">
      <a class="btn btn-primary btn-sm" href="${res.download_url}" download="${escapeHtml(res.name)}">Download</a>
      <button type="button" class="btn btn-subtle btn-sm" data-act="preview">Preview</button>
      <button type="button" class="btn btn-subtle btn-sm" data-act="chain">Edit next</button>
    </div>`;
  card.querySelector('[data-act="preview"]')?.addEventListener("click", () => openPreviewModal(res));
  card.querySelector('[data-act="chain"]')?.addEventListener("click", async () => {
    try {
      const p = await apiJson(`/api/promote/${res.id}`, { method: "POST" });
      state.files = [p.file];
      state.activeFileId = p.file.id;
      state.orgFileId = null;
      state.inspectCache = null;
      state.lastResult = null;
      renderStudio();
      toast(`Loaded ${p.file.name} as new workspace input`, "ok");
    } catch (e) { toast(e.message, "error"); }
  });
  return card;
}

// ─── Execute Active Tool ──────────────────────────────────────────────────────
async function runActiveTool() {
  const id = state.activeTool;
  const file = activeFile();
  if (id !== "markup_to_pdf" && !file) { toast("Upload a file first", "error"); return; }

  state.busy = true;
  renderInspector();
  try {
    let res;
    if (id === "organize") {
      res = await apiJson("/api/pdf/organize", { method: "POST", body: { file_id: file.id, operations: state.orgPages, password: state.password || undefined } });
    } else if (id === "split") {
      res = await apiJson("/api/pdf/split", { method: "POST", body: { file_id: file.id, mode: state.splitMode, ranges: state.splitRanges, every_n: state.splitEveryN, password: state.password || undefined } });
    } else if (id === "merge") {
      res = await apiJson("/api/pdf/merge", { method: "POST", body: { files: state.files.map((f) => ({ id: f.id })), add_bookmarks: state.merge.add_bookmarks, normalize_size: state.merge.normalize_size, output_name: state.merge.output_name } });
    } else if (id === "interleave") {
      res = await apiJson("/api/pdf/interleave", { method: "POST", body: state.interleave });
    } else if (id === "compress") {
      res = await apiJson("/api/pdf/compress", { method: "POST", body: { file_id: file.id, ...state.compress, password: state.password || undefined } });
    } else if (id === "repair") {
      res = await apiJson("/api/pdf/repair", { method: "POST", body: { file_id: file.id, linearize: state.repair.linearize } });
    } else if (id === "color") {
      res = await apiJson("/api/pdf/color", { method: "POST", body: { file_id: file.id, ...state.color } });
    } else if (id === "watermark") {
      res = await apiJson("/api/pdf/watermark", { method: "POST", body: { file_id: file.id, ...state.watermark } });
    } else if (id === "page_numbers") {
      res = await apiJson("/api/pdf/page-numbers", { method: "POST", body: { file_id: file.id, ...state.nums } });
    } else if (id === "header_footer") {
      res = await apiJson("/api/pdf/header-footer", { method: "POST", body: { file_id: file.id, ...state.hf } });
    } else if (id === "sign") {
      if (!state.signItems.length) throw new Error("Place at least one signature, stamp, note, or highlight first.");
      res = await apiJson("/api/pdf/sign-annotate", { method: "POST", body: { file_id: file.id, items: state.signItems } });
    } else if (id === "redact") {
      res = await apiJson("/api/pdf/redact", { method: "POST", body: { file_id: file.id, boxes: state.redactBoxes, keywords: state.redactKeywords, patterns: state.redactPatterns, custom_regex: state.redactCustomRegex, fill_color: state.redactFill } });
    } else if (id === "crop") {
      res = await apiJson("/api/pdf/crop", { method: "POST", body: { file_id: file.id, ...state.crop } });
    } else if (id === "resize") {
      res = await apiJson("/api/pdf/resize", { method: "POST", body: { file_id: file.id, ...state.resize } });
    } else if (id === "nup") {
      res = await apiJson("/api/pdf/nup", { method: "POST", body: { file_id: file.id, ...state.nup } });
    } else if (id === "protect") {
      res = await apiJson("/api/pdf/protect", { method: "POST", body: { file_id: file.id, ...state.protect } });
    } else if (id === "unlock") {
      res = await apiJson("/api/pdf/unlock", { method: "POST", body: { file_id: file.id, password: state.unlock.password } });
    } else if (id === "sanitize") {
      res = await apiJson("/api/pdf/sanitize", { method: "POST", body: { file_id: file.id } });
    } else if (id === "flatten") {
      res = await apiJson("/api/pdf/flatten", { method: "POST", body: { file_id: file.id, ...state.flatten } });
    } else if (id === "metadata") {
      res = await apiJson("/api/pdf/metadata", { method: "POST", body: { file_id: file.id, metadata: state.metaDraft, toc: state.tocDraft } });
    } else if (id === "forms") {
      const flat = document.getElementById("frm-flat")?.checked || false;
      res = await apiJson("/api/pdf/form-fill", { method: "POST", body: { file_id: file.id, values: state.formValues, flatten: flat } });
    } else if (id === "ocr") {
      res = await apiJson("/api/pdf/ocr", { method: "POST", body: { file_id: file.id, ...state.ocr } });
    } else if (id === "extract_images") {
      res = await apiJson("/api/pdf/extract-images", { method: "POST", body: { file_id: file.id } });
    } else if (id === "pdf_to_images") {
      res = await apiJson("/api/pdf/to-images", { method: "POST", body: { file_id: file.id, ...state.p2i } });
    } else if (id === "extract_tables") {
      res = await apiJson("/api/pdf/extract-tables", { method: "POST", body: { file_id: file.id, fmt: state.tbl.fmt } });
    } else if (id === "pdf_to_markdown") {
      res = await apiJson("/api/pdf/to-markdown", { method: "POST", body: { file_id: file.id } });
    } else if (id === "compare") {
      res = await apiJson("/api/pdf/compare", { method: "POST", body: { file_a: state.compare.file_a, file_b: state.compare.file_b } });
      state.compare.lastDiff = res;
      renderCanvasArea();
    } else if (id === "images_to_pdf") {
      const imgs = state.files.filter((f) => f.category === "image").map((f) => f.id);
      res = await apiJson("/api/images/to-pdf", { method: "POST", body: { file_ids: imgs, ...state.i2p } });
    } else if (id === "markup_to_pdf") {
      res = await apiJson("/api/markup/to-pdf", { method: "POST", body: state.markup });
    }
    if (res) await handleJobSuccess(res);
  } catch (err) {
    toast(err.message, "error", 5200);
  } finally {
    state.busy = false;
    renderInspector();
  }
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

async function handleJobSuccess(res) {
  state.lastResult = res;
  const mine = loadLocalHistory().filter((x) => x.id !== res.id);
  mine.unshift({
    id: res.id,
    name: res.name,
    ext: res.ext,
    size: res.size,
    operation: res.operation,
    elapsed_ms: res.elapsed_ms,
    created_at: res.created_at || Date.now() / 1000,
    download_url: res.download_url,
  });
  saveLocalHistory(mine);
  toast(`Ready: ${res.name} (${fmtBytes(res.size)})`, "ok");
  await refreshHistory();
  if (state.view === "studio") renderInspector();
}

async function quickConvertToPdf(file) {
  try {
    const res = await apiJson("/api/convert", { method: "POST", body: { file_id: file.id, target_ext: "pdf" } });
    const p = await apiJson(`/api/promote/${res.id}`, { method: "POST" });
    state.files.push(p.file);
    state.activeFileId = p.file.id;
    state.activeTool = "organize";
    renderStudio();
    toast(`Converted ${file.name} → PDF`, "ok");
  } catch (e) { toast(e.message, "error"); }
}

// ─── All Tools Directory View ─────────────────────────────────────────────────
function renderToolsDirectory() {
  const chips = document.getElementById("tools-category-chips");
  const dir = document.getElementById("tools-directory");
  if (!chips || !dir) return;

  chips.innerHTML = TOOL_CATEGORIES.map((c) => `<button type="button" class="chip ${state.dirCategory === c.id ? "active" : ""}" data-cat="${c.id}">${c.label}</button>`).join("");
  chips.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => { state.dirCategory = b.dataset.cat; renderToolsDirectory(); }));

  const q = state.dirSearch.trim().toLowerCase();
  const filtered = TOOLS.filter((t) => {
    if (state.dirCategory !== "all" && t.category !== state.dirCategory) return false;
    if (!q) return true;
    return `${t.name} ${t.desc} ${t.keywords} ${t.category}`.toLowerCase().includes(q);
  });

  const groups = TOOL_CATEGORIES.filter((c) => c.id !== "all");
  dir.innerHTML = groups.map((g) => {
    const items = filtered.filter((t) => t.category === g.id);
    if (!items.length) return "";
    return `<div class="dir-section"><h4>${g.label}</h4><div class="dir-grid">
      ${items.map((t) => `<button type="button" class="dir-card" data-tool="${t.id}">
        <div class="dir-icon">${ICONS[t.icon] || ICONS.grid}</div>
        <div><div class="dir-title">${escapeHtml(t.name)}</div><div class="dir-desc">${escapeHtml(t.desc)}</div></div>
      </button>`).join("")}
    </div></div>`;
  }).join("") || `<div class="field-hint">No tools match "${escapeHtml(q)}".</div>`;

  dir.querySelectorAll(".dir-card").forEach((b) => b.addEventListener("click", () => selectTool(b.dataset.tool)));
}

// ─── Universal Converter View ─────────────────────────────────────────────────
function renderConvertView() {
  const wrap = document.getElementById("convert-workspace");
  if (!wrap) return;
  if (!state.files.length) {
    wrap.innerHTML = `<div class="dropzone" id="conv-drop-empty" style="margin-top:8px">
      <div class="dropzone-title">Drop any file(s) to convert</div>
      <div class="dropzone-meta">PDF · DOCX · DOC · ODT · RTF · XLSX · XLS · ODS · CSV · JSON · YAML · XML · SQL · PPTX · ODP · PNG · JPG · WEBP · AVIF · HEIC · SVG · TIFF · ICO · MP4 · MKV · WEBM · MOV · GIF · MP3 · WAV · FLAC · OPUS · OGG · ZIP · TAR.GZ · 7Z · EPUB · MD · HTML</div>
      <button type="button" class="btn btn-primary" id="conv-browse-btn">Browse files</button>
    </div>`;
    wrap.querySelector("#conv-browse-btn")?.addEventListener("click", () => document.getElementById("file-input")?.click());
    wrap.querySelector("#conv-drop-empty")?.addEventListener("click", (e) => { if (e.target.id === "conv-drop-empty") document.getElementById("file-input")?.click(); });
    return;
  }

  // Union of compatible targets across loaded files
  const first = activeFile();
  const targets = first?.targets || [];
  if (!state.convertTarget || !targets.some((t) => t.ext === state.convertTarget)) {
    state.convertTarget = targets[0]?.ext || "pdf";
  }
  const grouped = {};
  targets.forEach((t) => { (grouped[t.group] = grouped[t.group] || []).push(t); });

  const o = state.convertOpts;
  wrap.innerHTML = `
    <div class="convert-matrix">
      <div class="convert-file-list">
        ${state.files.map((f) => `
          <div class="conv-row">
            <div style="display:flex;align-items:center;gap:10px;min-width:0">
              <span class="ext-badge ${f.category === "pdf" ? "pdf" : ""}">${escapeHtml(f.ext || "file")}</span>
              <div style="min-width:0">
                <div class="file-chip-name" style="max-width:none">${escapeHtml(f.name)}</div>
                <div class="file-chip-meta">${escapeHtml(describeFileMeta(f))}</div>
              </div>
            </div>
            <span class="conv-arrow">→ .${escapeHtml(state.convertTarget)}</span>
            <button type="button" class="chip-x" data-del="${f.id}">×</button>
          </div>`).join("")}
      </div>
      <div class="convert-panel">
        <div class="field-label" style="margin-bottom:4px">Convert ${state.files.length > 1 ? `all ${state.files.length} files` : ""} to</div>
        ${Object.entries(grouped).map(([grp, list]) => `
          <div class="fmt-group-label">${escapeHtml(grp)}</div>
          <div class="fmt-pills">
            ${list.map((t) => `<button type="button" class="fmt-pill ${state.convertTarget === t.ext ? "active" : ""}" data-ext="${t.ext}" title="${escapeHtml(t.label)}">${t.ext}</button>`).join("")}
          </div>`).join("")}
        <div class="field-row" style="margin-top:12px">
          <div class="field"><label class="field-label">Quality (Img)</label><input class="input mono" type="number" min="10" max="100" id="cv-q" value="${o.quality}" /></div>
          <div class="field"><label class="field-label">DPI (PDF→Img)</label><input class="input mono" type="number" min="72" max="600" id="cv-dpi" value="${o.dpi}" /></div>
        </div>
        <div class="field-row">
          <div class="field"><label class="field-label">Max width (px)</label><input class="input mono" type="number" id="cv-mw" placeholder="Original" value="${escapeHtml(o.max_width)}" /></div>
          <div class="field"><label class="field-label">Audio bitrate</label><input class="input mono" id="cv-br" value="${escapeHtml(o.audio_bitrate)}" /></div>
        </div>
        <label class="check-row"><span>Strip EXIF metadata (images)</span><input type="checkbox" id="cv-exif" ${o.strip_exif ? "checked" : ""} /></label>
        <button type="button" class="btn btn-primary btn-lg" id="cv-run-btn" style="margin-top:8px">Convert to .${escapeHtml(state.convertTarget.toUpperCase())}</button>
        <div id="cv-result-slot"></div>
      </div>
    </div>`;

  wrap.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => {
    state.files = state.files.filter((x) => x.id !== b.dataset.del);
    if (state.activeFileId === b.dataset.del) state.activeFileId = state.files[0]?.id || null;
    renderConvertView();
  }));
  wrap.querySelectorAll("[data-ext]").forEach((b) => b.addEventListener("click", () => {
    state.convertTarget = b.dataset.ext; renderConvertView();
  }));
  wrap.querySelector("#cv-q")?.addEventListener("input", (e) => { o.quality = Number(e.target.value) || 88; });
  wrap.querySelector("#cv-dpi")?.addEventListener("input", (e) => { o.dpi = Number(e.target.value) || 180; });
  wrap.querySelector("#cv-mw")?.addEventListener("input", (e) => { o.max_width = e.target.value; });
  wrap.querySelector("#cv-br")?.addEventListener("input", (e) => { o.audio_bitrate = e.target.value; });
  wrap.querySelector("#cv-exif")?.addEventListener("change", (e) => { o.strip_exif = e.target.checked; });
  if (state.lastResult) wrap.querySelector("#cv-result-slot")?.appendChild(buildResultCard(state.lastResult));

  wrap.querySelector("#cv-run-btn")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Converting…`;
    try {
      const res = await apiJson("/api/convert", {
        method: "POST",
        body: { file_ids: state.files.map((f) => f.id), target_ext: state.convertTarget, options: o },
      });
      await handleJobSuccess(res);
      renderConvertView();
    } catch (err) { toast(err.message, "error", 5200); btn.disabled = false; btn.textContent = `Convert to .${state.convertTarget.toUpperCase()}`; }
  });
}

// ─── Pipelines Builder View ───────────────────────────────────────────────────
function renderPipelinesView() {
  const list = document.getElementById("pipe-presets-list");
  const builder = document.getElementById("pipe-builder");
  if (!list || !builder) return;

  list.innerHTML = state.pipelines.map((p, i) => `
    <button type="button" class="pipe-preset ${i === state.activePipeIdx ? "active" : ""}" data-pi="${i}">
      <strong>${escapeHtml(p.name)}</strong>
      <span>${p.steps.length} step${p.steps.length === 1 ? "" : "s"} · ${escapeHtml(p.desc || "")}</span>
    </button>`).join("");
  list.querySelectorAll("[data-pi]").forEach((b) => b.addEventListener("click", () => {
    state.activePipeIdx = Number(b.dataset.pi); renderPipelinesView();
  }));

  const pipe = state.pipelines[state.activePipeIdx] || state.pipelines[0];
  builder.innerHTML = `
    <div class="field-row" style="margin-bottom:16px">
      <div class="field" style="margin:0"><label class="field-label">Pipeline name</label><input class="input" id="pipe-name" value="${escapeHtml(pipe.name)}" /></div>
      <div class="field" style="margin:0"><label class="field-label">Loaded files ready</label><div class="input mono" style="background:var(--bg-subtle)">${state.files.length} file${state.files.length === 1 ? "" : "s"}</div></div>
    </div>
    <div id="pipe-steps-list">
      ${pipe.steps.map((st, idx) => {
        const def = PIPELINE_OPS.find((o) => o.op === st.op);
        return `<div class="pipe-step">
          <div class="pipe-step-num">${idx + 1}</div>
          <div class="pipe-step-body">
            <div class="pipe-step-head">
              <strong>${escapeHtml(def?.label || st.op)}</strong>
              <button type="button" class="btn btn-ghost btn-sm danger-text" data-pdel="${idx}">Remove</button>
            </div>
            ${renderPipeStepParams(st, idx)}
          </div>
        </div>`;
      }).join("")}
    </div>
    <div style="display:flex;gap:8px;margin-top:12px">
      <select class="select" id="pipe-add-sel" style="max-width:260px">
        ${PIPELINE_OPS.map((o) => `<option value="${o.op}">${escapeHtml(o.label)}</option>`).join("")}
      </select>
      <button type="button" class="btn btn-subtle" id="pipe-add-step">+ Add step</button>
    </div>
    <div id="pipe-result-slot"></div>
  `;

  builder.querySelector("#pipe-name")?.addEventListener("input", (e) => { pipe.name = e.target.value; savePipelines(); });
  builder.querySelectorAll("[data-pdel]").forEach((b) => b.addEventListener("click", () => {
    pipe.steps.splice(Number(b.dataset.pdel), 1); savePipelines(); renderPipelinesView();
  }));
  builder.querySelector("#pipe-add-step")?.addEventListener("click", () => {
    const op = builder.querySelector("#pipe-add-sel").value;
    const def = PIPELINE_OPS.find((o) => o.op === op);
    pipe.steps.push({ op, params: structuredClone(def?.params || {}) });
    savePipelines(); renderPipelinesView();
  });
  builder.querySelectorAll("[data-ps]").forEach((el) => el.addEventListener("input", () => {
    const i = Number(el.dataset.ps);
    const k = el.dataset.pk;
    pipe.steps[i].params[k] = el.type === "checkbox" ? el.checked : el.value;
    savePipelines();
  }));
  if (state.lastResult && (state.lastResult.operation || "").startsWith("pipeline")) {
    builder.querySelector("#pipe-result-slot")?.appendChild(buildResultCard(state.lastResult));
  }
}

function renderPipeStepParams(st, idx) {
  const p = st.params || {};
  if (st.op === "compress") {
    return `<div class="field-row">
      <select class="select" data-ps="${idx}" data-pk="level">${["lossless", "quality", "balanced", "extreme"].map((l) => `<option value="${l}" ${p.level === l ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input class="input mono" placeholder="Target KB (opt)" data-ps="${idx}" data-pk="target_kb" value="${escapeHtml(p.target_kb || "")}" />
    </div>`;
  }
  if (st.op === "watermark") {
    return `<div class="field-row">
      <input class="input" data-ps="${idx}" data-pk="text" value="${escapeHtml(p.text || "CONFIDENTIAL")}" />
      <label class="check-row" style="padding:0 6px"><span>Tiled</span><input type="checkbox" data-ps="${idx}" data-pk="tiled" ${p.tiled ? "checked" : ""} /></label>
    </div>`;
  }
  if (st.op === "page_numbers") {
    return `<div class="field-row">
      <input class="input mono" data-ps="${idx}" data-pk="bates_prefix" placeholder="Bates prefix (opt)" value="${escapeHtml(p.bates_prefix || "")}" />
      <input class="input mono" data-ps="${idx}" data-pk="fmt" value="${escapeHtml(p.fmt || "{n} / {total}")}" />
    </div>`;
  }
  if (st.op === "protect") {
    return `<input class="input" type="password" placeholder="Encryption password" data-ps="${idx}" data-pk="password" value="${escapeHtml(p.password || "")}" />`;
  }
  if (st.op === "resize") {
    return `<select class="select" style="max-width:160px" data-ps="${idx}" data-pk="size">${["a4", "letter", "legal", "a3"].map((s) => `<option value="${s}" ${p.size === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select>`;
  }
  return `<span class="field-hint">Runs automatically with sensible defaults.</span>`;
}

async function runActivePipeline() {
  if (!state.files.length) { toast("Drop or upload at least one file first", "error"); switchView("studio"); return; }
  const pipe = state.pipelines[state.activePipeIdx];
  if (!pipe?.steps?.length) { toast("Add at least one step to the pipeline", "error"); return; }
  const btn = document.getElementById("pipe-run-btn");
  btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Running…`;
  try {
    const res = await apiJson("/api/pipeline/run", {
      method: "POST",
      body: { file_ids: state.files.map((f) => f.id), steps: pipe.steps },
    });
    await handleJobSuccess(res);
    renderPipelinesView();
  } catch (e) { toast(e.message, "error", 5200); }
  finally { btn.disabled = false; btn.textContent = "Run on loaded files"; }
}

// ─── History Drawer / Modals ──────────────────────────────────────────────────
async function refreshHistory() {
  try {
    if (state.caps?.public_history) {
      const data = await apiJson("/api/files?kind=output&limit=30");
      state.history = data.files || [];
    } else {
      const ttl = state.caps?.file_ttl_seconds || 7200;
      const nowSec = Date.now() / 1000;
      const filtered = loadLocalHistory().filter((f) => !f.created_at || (nowSec - f.created_at) < ttl);
      saveLocalHistory(filtered);
      state.history = filtered;
    }
    const badge = document.getElementById("history-count");
    if (badge) {
      badge.textContent = String(state.history.length);
      badge.classList.toggle("hidden", state.history.length === 0);
    }
    const list = document.getElementById("history-list");
    if (!list) return;
    if (!state.history.length) {
      list.innerHTML = `<div class="field-hint" style="padding:20px 0;text-align:center">Your processed outputs appear here (private to your browser).</div>`;
      return;
    }
    list.innerHTML = state.history.map((f) => `
      <div class="result-card" style="margin:0">
        <div class="result-card-top">
          <div class="result-name">${escapeHtml(f.name)}</div>
          <span class="ext-badge">${escapeHtml(f.operation || f.ext)}</span>
        </div>
        <div class="result-metrics">${fmtBytes(f.size)}${f.elapsed_ms ? ` · ${f.elapsed_ms} ms` : ""}</div>
        <div style="display:flex;gap:6px">
          <a class="btn btn-primary btn-sm" style="flex:1" href="/api/download/${f.id}" download="${escapeHtml(f.name)}">Download</a>
          <button type="button" class="btn btn-subtle btn-sm" data-prev="${f.id}">Preview</button>
          <button type="button" class="btn btn-ghost btn-sm danger-text" data-hdel="${f.id}">×</button>
        </div>
      </div>`).join("");
    list.querySelectorAll("[data-prev]").forEach((b) => b.addEventListener("click", () => {
      const rec = state.history.find((x) => x.id === b.dataset.prev);
      if (rec) openPreviewModal(rec);
    }));
    list.querySelectorAll("[data-hdel]").forEach((b) => b.addEventListener("click", async () => {
      const id = b.dataset.hdel;
      await apiJson(`/api/files/${id}`, { method: "DELETE" }).catch(() => {});
      saveLocalHistory(loadLocalHistory().filter((x) => x.id !== id));
      await refreshHistory();
    }));
  } catch {}
}

function openHistory(show) {
  document.getElementById("history-drawer")?.classList.toggle("open", show);
  document.getElementById("drawer-backdrop")?.classList.toggle("hidden", !show);
  if (show) refreshHistory();
}

function openCmdPalette() {
  const m = document.getElementById("cmd-modal");
  m.classList.remove("hidden");
  const inp = document.getElementById("cmd-input");
  inp.value = "";
  renderCmdResults("");
  setTimeout(() => inp.focus(), 20);
}
function renderCmdResults(query) {
  const box = document.getElementById("cmd-results");
  const q = query.trim().toLowerCase();
  const hits = TOOLS.filter((t) => !q || `${t.name} ${t.desc} ${t.keywords} ${t.category}`.toLowerCase().includes(q));
  box.innerHTML = hits.map((t) => `
    <button type="button" class="cmd-item" data-tool="${t.id}">
      <span class="cmd-item-left">${ICONS[t.icon] || ""}<span><strong>${escapeHtml(t.name)}</strong><span class="field-hint" style="display:block">${escapeHtml(t.desc)}</span></span></span>
      <span class="cmd-item-cat">${escapeHtml(t.category)}</span>
    </button>`).join("") || `<div class="field-hint" style="padding:18px;text-align:center">No matching tools.</div>`;
  box.querySelectorAll(".cmd-item").forEach((b) => b.addEventListener("click", () => {
    closeModal("cmd-modal"); selectTool(b.dataset.tool);
  }));
}

async function openEnginesModal() {
  document.getElementById("engines-modal").classList.remove("hidden");
  const body = document.getElementById("engines-modal-body");
  const sub = document.getElementById("engines-summary-sub");
  if (!state.caps) state.caps = await apiJson("/api/capabilities");
  const list = Object.values(state.caps.engines || {});
  const onCount = list.filter((e) => e.available).length;
  const rl = state.caps.rate_limits;
  const rlText = rl?.enabled ? ` · Rate limit: ${rl.jobs_per_min} jobs/min` : "";
  sub.textContent = `${onCount} of ${list.length} engines installed · ${state.caps.total_extensions}+ extensions · OCR: ${(state.caps.ocr_languages || []).join(", ") || "none"}${rlText}`;
  body.innerHTML = list.map((e) => `
    <div class="engine-row">
      <div>
        <strong style="font-size:13.5px">${escapeHtml(e.name)}</strong>
        <div class="field-hint">${escapeHtml(e.role)}</div>
      </div>
      <div style="text-align:right">
        <span class="engine-badge ${e.available ? "on" : "off"}">${e.available ? "READY" : "MISSING"}</span>
        <div class="field-hint mono" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(e.version || "")}</div>
      </div>
    </div>`).join("");
}

async function openPreviewModal(rec) {
  const modal = document.getElementById("preview-modal");
  modal.classList.remove("hidden");
  document.getElementById("preview-modal-title").textContent = rec.name;
  const dl = document.getElementById("preview-download-link");
  dl.href = `/api/download/${rec.id}`;
  dl.download = rec.name;
  const body = document.getElementById("preview-modal-body");
  const ext = (rec.ext || "").toLowerCase();
  if (ext === "pdf") {
    body.innerHTML = `<iframe src="/api/download/${rec.id}?inline=1"></iframe>`;
  } else if (["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"].includes(ext)) {
    body.innerHTML = `<img src="/api/download/${rec.id}?inline=1" alt="${escapeHtml(rec.name)}" />`;
  } else if (["txt", "md", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml", "sql", "html"].includes(ext)) {
    const txt = rec.preview_text || await (await fetch(`/api/download/${rec.id}?inline=1`)).text();
    body.innerHTML = `<pre>${escapeHtml(txt.slice(0, 60000))}</pre>`;
  } else {
    body.innerHTML = `<div style="padding:36px;text-align:center"><p>Preview not available for <strong>.${escapeHtml(ext)}</strong> files.</p><a class="btn btn-primary" href="/api/download/${rec.id}" download="${escapeHtml(rec.name)}">Download ${escapeHtml(rec.name)}</a></div>`;
  }
}

function closeModal(id) { document.getElementById(id)?.classList.add("hidden"); }

init();

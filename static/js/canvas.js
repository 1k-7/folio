// Interactive Canvas renderers for Organize/Split page grids, Sign/Annotate overlay,
// True Redact box drawing, Crop box overlay, live Watermark preview, and Inspect/Diff views.

import { escapeHtml, fmtBytes } from "./api.js";
import { ICONS } from "./icons.js";

function pageImgUrl(fileId, pageIdx, width = 320, rotate = 0, password = "") {
  const q = new URLSearchParams({ width: String(width), rotate: String(rotate) });
  if (password) q.set("password", password);
  return `/api/render/${fileId}/page/${pageIdx}?${q.toString()}`;
}

export function renderPageGrid({
  stage, toolbar, file, pages, mode, selectedSet, splitCuts, onUpdate, password = "",
}) {
  // Toolbar
  toolbar.innerHTML = "";
  const left = document.createElement("div");
  left.className = "toolbar-group";
  left.innerHTML = `<span class="field-hint mono">${pages.length} ${pages.length === 1 ? "page" : "pages"}${mode === "split" ? ` · ${splitCuts.size + 1} part${splitCuts.size ? "s" : ""}` : ""}</span>`;
  toolbar.appendChild(left);

  const right = document.createElement("div");
  right.className = "toolbar-group";
  if (mode === "organize") {
    right.innerHTML = `
      <button type="button" class="btn btn-subtle btn-sm" id="tb-rot-all">Rotate all ↻</button>
      <button type="button" class="btn btn-subtle btn-sm" id="tb-reverse">Reverse order</button>
      <button type="button" class="btn btn-subtle btn-sm" id="tb-add-blank">+ Blank page</button>
      <button type="button" class="btn btn-ghost btn-sm" id="tb-reset">Reset</button>
    `;
  } else {
    right.innerHTML = `
      <button type="button" class="btn btn-subtle btn-sm" id="tb-sel-all">Select all</button>
      <button type="button" class="btn btn-subtle btn-sm" id="tb-sel-none">Clear</button>
      <button type="button" class="btn btn-subtle btn-sm" id="tb-sel-odd">Odd</button>
      <button type="button" class="btn btn-subtle btn-sm" id="tb-sel-even">Even</button>
    `;
  }
  toolbar.appendChild(right);

  if (mode === "organize") {
    right.querySelector("#tb-rot-all")?.addEventListener("click", () => {
      pages.forEach((p) => (p.rotate = (p.rotate + 90) % 360));
      onUpdate("rerender");
    });
    right.querySelector("#tb-reverse")?.addEventListener("click", () => {
      pages.reverse();
      onUpdate("rerender");
    });
    right.querySelector("#tb-add-blank")?.addEventListener("click", () => {
      pages.push({ type: "blank", size: "match", rotate: 0, uid: crypto.randomUUID() });
      onUpdate("rerender");
    });
    right.querySelector("#tb-reset")?.addEventListener("click", () => onUpdate("reset"));
  } else {
    right.querySelector("#tb-sel-all")?.addEventListener("click", () => {
      pages.forEach((_, i) => selectedSet.add(i));
      onUpdate("selection");
    });
    right.querySelector("#tb-sel-none")?.addEventListener("click", () => {
      selectedSet.clear();
      onUpdate("selection");
    });
    right.querySelector("#tb-sel-odd")?.addEventListener("click", () => {
      selectedSet.clear();
      pages.forEach((_, i) => { if ((i + 1) % 2 === 1) selectedSet.add(i); });
      onUpdate("selection");
    });
    right.querySelector("#tb-sel-even")?.addEventListener("click", () => {
      selectedSet.clear();
      pages.forEach((_, i) => { if ((i + 1) % 2 === 0) selectedSet.add(i); });
      onUpdate("selection");
    });
  }

  // Grid
  stage.innerHTML = "";
  const grid = document.createElement("div");
  grid.className = "page-grid";

  let dragIdx = null;

  pages.forEach((pg, pos) => {
    const tile = document.createElement("div");
    tile.className = "page-tile" + (selectedSet.has(pos) ? " selected" : "");
    tile.draggable = mode === "organize";

    const thumbWrap = document.createElement("div");
    thumbWrap.className = "page-thumb-wrap";
    if (pg.type === "blank") {
      thumbWrap.innerHTML = `<div class="page-blank-box">Blank page</div>`;
    } else {
      const img = document.createElement("img");
      img.loading = "lazy";
      img.alt = `Page ${pg.index + 1}`;
      img.src = pageImgUrl(file.id, pg.index, 300, pg.rotate || 0, password);
      thumbWrap.appendChild(img);
    }
    tile.appendChild(thumbWrap);

    if (mode === "organize") {
      const acts = document.createElement("div");
      acts.className = "page-actions";
      acts.innerHTML = `
        <button type="button" class="tile-act" data-act="rot" title="Rotate 90°">↻</button>
        <button type="button" class="tile-act" data-act="dup" title="Duplicate">+</button>
        <button type="button" class="tile-act del" data-act="del" title="Remove">×</button>
      `;
      acts.addEventListener("click", (e) => {
        e.stopPropagation();
        const act = e.target.closest("button")?.dataset.act;
        if (act === "rot") {
          pg.rotate = ((pg.rotate || 0) + 90) % 360;
          onUpdate("rerender");
        } else if (act === "dup") {
          pages.splice(pos + 1, 0, { ...pg, uid: crypto.randomUUID() });
          onUpdate("rerender");
        } else if (act === "del") {
          if (pages.length <= 1) return;
          pages.splice(pos, 1);
          onUpdate("rerender");
        }
      });
      tile.appendChild(acts);

      tile.addEventListener("dragstart", () => {
        dragIdx = pos;
        tile.classList.add("dragging");
      });
      tile.addEventListener("dragend", () => {
        dragIdx = null;
        tile.classList.remove("dragging");
        grid.querySelectorAll(".drag-over").forEach((el) => el.classList.remove("drag-over"));
      });
      tile.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (dragIdx !== null && dragIdx !== pos) tile.classList.add("drag-over");
      });
      tile.addEventListener("dragleave", () => tile.classList.remove("drag-over"));
      tile.addEventListener("drop", (e) => {
        e.preventDefault();
        tile.classList.remove("drag-over");
        if (dragIdx === null || dragIdx === pos) return;
        const [moved] = pages.splice(dragIdx, 1);
        pages.splice(pos, 0, moved);
        onUpdate("rerender");
      });
    } else {
      // Split mode: click tile toggles selection for single extract
      tile.style.cursor = "pointer";
      tile.addEventListener("click", () => {
        if (selectedSet.has(pos)) selectedSet.delete(pos);
        else selectedSet.add(pos);
        onUpdate("selection");
      });
      // Visual split divider between pages
      if (pos < pages.length - 1) {
        const cut = document.createElement("button");
        cut.type = "button";
        cut.className = "split-cut-btn" + (splitCuts.has(pos) ? " active" : "");
        cut.title = splitCuts.has(pos) ? "Remove split here" : "Split after this page";
        cut.textContent = "✂";
        cut.addEventListener("click", (e) => {
          e.stopPropagation();
          if (splitCuts.has(pos)) splitCuts.delete(pos);
          else splitCuts.add(pos);
          onUpdate("cuts");
        });
        tile.appendChild(cut);
      }
    }

    const foot = document.createElement("div");
    foot.className = "page-foot";
    const srcLabel = pg.type === "blank" ? "Blank" : `p.${pg.index + 1}`;
    foot.innerHTML = `<span>#${pos + 1}</span><span>${srcLabel}${pg.rotate ? ` · ${pg.rotate}°` : ""}</span>`;
    tile.appendChild(foot);
    grid.appendChild(tile);
  });

  stage.appendChild(grid);
}

export function renderInteractiveSinglePage({
  stage, toolbar, file, pageIndex, totalPages, onPageChange, password = "",
  overlaySetup,
}) {
  toolbar.innerHTML = `
    <div class="toolbar-group">
      <button type="button" class="btn btn-subtle btn-sm" id="pg-prev" ${pageIndex <= 0 ? "disabled" : ""}>← Prev</button>
      <span class="mono field-hint" style="padding:0 6px">Page ${pageIndex + 1} / ${Math.max(1, totalPages)}</span>
      <button type="button" class="btn btn-subtle btn-sm" id="pg-next" ${pageIndex >= totalPages - 1 ? "disabled" : ""}>Next →</button>
    </div>
    <div class="toolbar-group" id="pg-extra-tools"></div>
  `;
  toolbar.querySelector("#pg-prev")?.addEventListener("click", () => onPageChange(Math.max(0, pageIndex - 1)));
  toolbar.querySelector("#pg-next")?.addEventListener("click", () => onPageChange(Math.min(totalPages - 1, pageIndex + 1)));

  stage.innerHTML = "";
  const wrap = document.createElement("div");
  wrap.className = "single-canvas-wrap";

  const img = document.createElement("img");
  img.alt = `Page ${pageIndex + 1}`;
  img.src = pageImgUrl(file.id, pageIndex, 920, 0, password);
  wrap.appendChild(img);

  const overlay = document.createElement("div");
  overlay.className = "overlay-layer";
  wrap.appendChild(overlay);
  stage.appendChild(wrap);

  if (overlaySetup) {
    overlaySetup(overlay, toolbar.querySelector("#pg-extra-tools"), wrap);
  }
}

export function attachDraggableOverlayItems(overlay, items, pageIndex, onChange) {
  overlay.innerHTML = "";
  const visible = items.filter((it) => it.page === "all" || it.page === pageIndex);
  visible.forEach((item) => {
    const el = document.createElement("div");
    el.className = "placed-item";
    el.style.left = `${item.x * 100}%`;
    el.style.top = `${item.y * 100}%`;
    el.style.width = `${item.w * 100}%`;
    el.style.height = `${item.h * 100}%`;

    if (item.type === "image") {
      const im = document.createElement("img");
      im.src = item.data_url;
      el.appendChild(im);
    } else if (item.type === "stamp") {
      el.style.border = "0";
      el.style.background = "transparent";
      el.innerHTML = `<div class="placed-stamp" style="color:${escapeHtml(item.color || "#D63B25")}">${escapeHtml(item.label || "APPROVED")}</div>`;
    } else if (item.type === "text") {
      el.style.justifyContent = "flex-start";
      el.style.alignItems = "flex-start";
      el.style.padding = "2px 4px";
      el.style.color = item.color || "#141418";
      el.style.fontSize = `${Math.max(9, (item.font_size || 13) * 0.92)}px`;
      el.textContent = item.text || "Note";
    } else if (item.type === "highlight") {
      el.style.background = item.color || "#facc15";
      el.style.opacity = String(item.opacity ?? 0.32);
      el.style.borderStyle = "solid";
    }

    const del = document.createElement("button");
    del.type = "button";
    del.className = "item-del";
    del.textContent = "×";
    del.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      const idx = items.indexOf(item);
      if (idx >= 0) items.splice(idx, 1);
      onChange();
    });
    el.appendChild(del);

    const rh = document.createElement("div");
    rh.className = "resize-handle";
    el.appendChild(rh);

    // Drag move
    el.addEventListener("pointerdown", (e) => {
      if (e.target === rh || e.target === del) return;
      e.preventDefault();
      const rect = overlay.getBoundingClientRect();
      const startX = e.clientX;
      const startY = e.clientY;
      const origX = item.x;
      const origY = item.y;
      const move = (ev) => {
        item.x = Math.max(0, Math.min(1 - item.w, origX + (ev.clientX - startX) / rect.width));
        item.y = Math.max(0, Math.min(1 - item.h, origY + (ev.clientY - startY) / rect.height));
        el.style.left = `${item.x * 100}%`;
        el.style.top = `${item.y * 100}%`;
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    });

    // Resize corner
    rh.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      e.preventDefault();
      const rect = overlay.getBoundingClientRect();
      const startX = e.clientX;
      const startY = e.clientY;
      const origW = item.w;
      const origH = item.h;
      const move = (ev) => {
        item.w = Math.max(0.04, Math.min(1 - item.x, origW + (ev.clientX - startX) / rect.width));
        item.h = Math.max(0.025, Math.min(1 - item.y, origH + (ev.clientY - startY) / rect.height));
        el.style.width = `${item.w * 100}%`;
        el.style.height = `${item.h * 100}%`;
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    });

    overlay.appendChild(el);
  });
}

export function attachRedactionDrawing(overlay, boxes, pageIndex, fillColor, onChange) {
  overlay.classList.add("draw-mode");
  const render = () => {
    overlay.innerHTML = "";
    boxes.filter((b) => b.page === pageIndex).forEach((b) => {
      const el = document.createElement("div");
      el.className = "redact-box";
      el.style.background = fillColor || "#000000";
      el.style.left = `${b.x * 100}%`;
      el.style.top = `${b.y * 100}%`;
      el.style.width = `${b.w * 100}%`;
      el.style.height = `${b.h * 100}%`;
      const del = document.createElement("button");
      del.type = "button";
      del.className = "item-del";
      del.textContent = "×";
      del.addEventListener("pointerdown", (e) => {
        e.stopPropagation();
        const i = boxes.indexOf(b);
        if (i >= 0) boxes.splice(i, 1);
        render();
        onChange();
      });
      el.appendChild(del);
      overlay.appendChild(el);
    });
  };
  render();

  overlay.onpointerdown = (e) => {
    if (e.target.closest("button")) return;
    e.preventDefault();
    const rect = overlay.getBoundingClientRect();
    const sx = (e.clientX - rect.left) / rect.width;
    const sy = (e.clientY - rect.top) / rect.height;
    const draft = document.createElement("div");
    draft.className = "redact-box";
    draft.style.background = fillColor || "#000000";
    draft.style.opacity = "0.6";
    overlay.appendChild(draft);
    let nx = sx, ny = sy, nw = 0, nh = 0;

    const move = (ev) => {
      const cx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const cy = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      nx = Math.min(sx, cx);
      ny = Math.min(sy, cy);
      nw = Math.abs(cx - sx);
      nh = Math.abs(cy - sy);
      draft.style.left = `${nx * 100}%`;
      draft.style.top = `${ny * 100}%`;
      draft.style.width = `${nw * 100}%`;
      draft.style.height = `${nh * 100}%`;
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      draft.remove();
      if (nw > 0.01 && nh > 0.008) {
        boxes.push({ page: pageIndex, x: nx, y: ny, w: nw, h: nh });
        render();
        onChange();
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
}

export function attachCropDrawing(overlay, cropBox, onChange) {
  overlay.classList.add("draw-mode");
  const render = () => {
    overlay.innerHTML = "";
    const r = document.createElement("div");
    r.className = "crop-rect";
    r.style.left = `${cropBox.x * 100}%`;
    r.style.top = `${cropBox.y * 100}%`;
    r.style.width = `${cropBox.w * 100}%`;
    r.style.height = `${cropBox.h * 100}%`;
    overlay.appendChild(r);
  };
  render();

  overlay.onpointerdown = (e) => {
    e.preventDefault();
    const rect = overlay.getBoundingClientRect();
    const sx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const sy = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    const move = (ev) => {
      const cx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const cy = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      cropBox.x = Math.min(sx, cx);
      cropBox.y = Math.min(sy, cy);
      cropBox.w = Math.max(0.05, Math.abs(cx - sx));
      cropBox.h = Math.max(0.05, Math.abs(cy - sy));
      render();
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      onChange();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
}

export function renderWatermarkLivePreview(overlay, wm) {
  overlay.innerHTML = "";
  const layer = document.createElement("div");
  layer.className = "wm-preview-layer";

  if (wm.image_data_url) {
    const img = document.createElement("img");
    img.src = wm.image_data_url;
    img.style.width = `${(wm.image_scale || 0.35) * 100}%`;
    img.style.opacity = String(wm.opacity ?? 0.22);
    img.style.objectFit = "contain";
    layer.appendChild(img);
  } else if (wm.tiled) {
    const grid = document.createElement("div");
    grid.className = "wm-tile-grid";
    for (let i = 0; i < 9; i++) {
      const sp = document.createElement("span");
      sp.className = "wm-preview-text";
      sp.textContent = wm.text || "CONFIDENTIAL";
      sp.style.color = wm.color || "#D63B25";
      sp.style.opacity = String(wm.opacity ?? 0.22);
      sp.style.fontSize = `${Math.max(12, (wm.font_size || 44) * 0.62)}px`;
      sp.style.transform = `rotate(${-Number(wm.rotation || 45)}deg)`;
      grid.appendChild(sp);
    }
    layer.appendChild(grid);
  } else {
    const sp = document.createElement("span");
    sp.className = "wm-preview-text";
    sp.textContent = wm.text || "CONFIDENTIAL";
    sp.style.color = wm.color || "#D63B25";
    sp.style.opacity = String(wm.opacity ?? 0.22);
    sp.style.fontSize = `${Math.max(14, (wm.font_size || 48) * 0.8)}px`;
    sp.style.transform = `rotate(${-Number(wm.rotation || 45)}deg)`;
    if (wm.position === "top") layer.style.alignItems = "flex-start";
    if (wm.position === "bottom") layer.style.alignItems = "flex-end";
    layer.style.padding = "12% 0";
    layer.appendChild(sp);
  }
  overlay.appendChild(layer);
}

export function renderInspectReport(stage, info) {
  stage.innerHTML = "";
  const box = document.createElement("div");
  box.className = "report-surface";
  box.innerHTML = `
    <div class="kv-grid">
      <div class="kv-box"><span>Pages</span><strong>${info.page_count}</strong></div>
      <div class="kv-box"><span>File size</span><strong>${fmtBytes(info.file_size)}</strong></div>
      <div class="kv-box"><span>Encrypted</span><strong>${info.encrypted ? "Yes" : "No"}</strong></div>
      <div class="kv-box"><span>Images</span><strong>${info.total_images}</strong></div>
      <div class="kv-box"><span>Annotations</span><strong>${info.total_annotations}</strong></div>
      <div class="kv-box"><span>Form fields</span><strong>${(info.form_fields || []).length}</strong></div>
    </div>
    <h4 style="margin:0 0 8px">Metadata</h4>
    <table class="data-table" style="margin-bottom:20px">
      <tbody>
        ${Object.entries(info.metadata || {})
          .filter(([, v]) => v)
          .map(([k, v]) => `<tr><th style="width:140px">${escapeHtml(k)}</th><td class="mono">${escapeHtml(v)}</td></tr>`)
          .join("") || '<tr><td colspan="2" class="field-hint">No metadata dictionary entries found.</td></tr>'}
      </tbody>
    </table>
    <h4 style="margin:0 0 8px">Embedded fonts (${(info.fonts || []).length})</h4>
    <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:20px">
      ${(info.fonts || []).map((f) => `<span class="ext-badge">${escapeHtml(f)}</span>`).join("") || '<span class="field-hint">None detected</span>'}
    </div>
    <h4 style="margin:0 0 8px">Page dimensions</h4>
    <table class="data-table">
      <thead><tr><th>Page</th><th>Size (mm)</th><th>Rotation</th><th>Images</th><th>Chars</th></tr></thead>
      <tbody>
        ${(info.pages || []).slice(0, 60).map((p) => `
          <tr>
            <td class="mono">#${p.page}</td>
            <td class="mono">${p.width_mm} × ${p.height_mm}</td>
            <td class="mono">${p.rotation}°</td>
            <td class="mono">${p.images}</td>
            <td class="mono">${p.chars}</td>
          </tr>`).join("")}
      </tbody>
    </table>
  `;
  stage.appendChild(box);
}

export function renderCompareOutput(stage, result) {
  const details = result.details || {};
  const diffLines = details.text_diff_lines || [];
  stage.innerHTML = "";
  const box = document.createElement("div");
  box.className = "report-surface";
  box.innerHTML = `
    <div class="kv-grid">
      <div class="kv-box"><span>Doc A pages</span><strong>${details.pages_a ?? "—"}</strong></div>
      <div class="kv-box"><span>Doc B pages</span><strong>${details.pages_b ?? "—"}</strong></div>
      <div class="kv-box"><span>Changed pages</span><strong style="color:${details.changed_pages ? "var(--accent)" : "var(--ok)"}">${details.changed_pages ?? 0}</strong></div>
      <div class="kv-box"><span>Verdict</span><strong>${details.identical ? "Identical" : "Differences"}</strong></div>
    </div>
    <div style="margin-bottom:18px">
      <h4 style="margin:0 0 8px">Visual diff overlay (changed pixels highlighted in vermilion)</h4>
      <iframe src="/api/download/${result.id}?inline=1" style="width:100%;height:500px;border:1px solid var(--border);border-radius:8px;background:#fff"></iframe>
    </div>
    <h4 style="margin:0 0 8px">Unified text diff</h4>
    <pre class="diff-pre">${diffLines.length
      ? diffLines.map((ln) => {
          const esc = escapeHtml(ln);
          if (ln.startsWith("+") && !ln.startsWith("+++")) return `<span class="diff-add">${esc}</span>`;
          if (ln.startsWith("-") && !ln.startsWith("---")) return `<span class="diff-del">${esc}</span>`;
          return esc;
        }).join("\n")
      : "No text differences detected."}</pre>
  `;
  stage.appendChild(box);
}

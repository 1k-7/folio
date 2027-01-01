// Interactive page grid (fixed cross-browser drag-reorder + arrow buttons),
// sign/stamp/text/highlight overlay, redact drawing, crop box, live watermark preview, inspect & diff.

import { escapeHtml, fmtBytes } from "./api.js";

function pageUrl(fileId, pageIdx, width = 300, rotate = 0, password = "") {
  const q = new URLSearchParams({ width: String(width), rotate: String(rotate) });
  if (password) q.set("password", password);
  return `/api/render/${fileId}/page/${pageIdx}?${q.toString()}`;
}

export function renderPageGrid({
  stage, toolbar, file, pages, mode, selectedSet, splitCuts, onUpdate, password = "",
}) {
  toolbar.innerHTML = "";
  const left = document.createElement("div");
  left.className = "tb-group";
  left.innerHTML = `<span class="hint mono">${pages.length} ${pages.length === 1 ? "page" : "pages"}${mode === "split" ? ` · ${splitCuts.size + 1} part${splitCuts.size ? "s" : ""}` : " · drag or use ← → to reorder"}</span>`;
  toolbar.appendChild(left);

  const right = document.createElement("div");
  right.className = "tb-group";
  if (mode === "organize") {
    right.innerHTML = `
      <button type="button" class="btn btn-outline btn-sm" id="tb-rot-all">Rotate all ↻</button>
      <button type="button" class="btn btn-outline btn-sm" id="tb-rev">Reverse</button>
      <button type="button" class="btn btn-outline btn-sm" id="tb-blank">+ Blank</button>
      <button type="button" class="btn btn-ghost btn-sm" id="tb-reset">Reset</button>
    `;
  } else {
    right.innerHTML = `
      <button type="button" class="btn btn-outline btn-sm" id="tb-all">All</button>
      <button type="button" class="btn btn-outline btn-sm" id="tb-none">None</button>
      <button type="button" class="btn btn-outline btn-sm" id="tb-odd">Odd</button>
      <button type="button" class="btn btn-outline btn-sm" id="tb-even">Even</button>
    `;
  }
  toolbar.appendChild(right);

  if (mode === "organize") {
    right.querySelector("#tb-rot-all").onclick = () => { pages.forEach((p) => (p.rotate = (p.rotate + 90) % 360)); onUpdate("rerender"); };
    right.querySelector("#tb-rev").onclick = () => { pages.reverse(); onUpdate("rerender"); };
    right.querySelector("#tb-blank").onclick = () => { pages.push({ type: "blank", size: "match", rotate: 0, uid: crypto.randomUUID() }); onUpdate("rerender"); };
    right.querySelector("#tb-reset").onclick = () => onUpdate("reset");
  } else {
    right.querySelector("#tb-all").onclick = () => { pages.forEach((_, i) => selectedSet.add(i)); onUpdate("selection"); };
    right.querySelector("#tb-none").onclick = () => { selectedSet.clear(); onUpdate("selection"); };
    right.querySelector("#tb-odd").onclick = () => { selectedSet.clear(); pages.forEach((_, i) => { if ((i + 1) % 2 === 1) selectedSet.add(i); }); onUpdate("selection"); };
    right.querySelector("#tb-even").onclick = () => { selectedSet.clear(); pages.forEach((_, i) => { if ((i + 1) % 2 === 0) selectedSet.add(i); }); onUpdate("selection"); };
  }

  stage.innerHTML = "";
  const grid = document.createElement("div");
  grid.className = "page-grid";

  let dragFrom = null;
  const clearIndicators = () => grid.querySelectorAll(".drop-before,.drop-after,.dragging").forEach((el) => el.classList.remove("drop-before", "drop-after", "dragging"));

  pages.forEach((pg, pos) => {
    const card = document.createElement("div");
    card.className = "page-card" + (selectedSet.has(pos) ? " selected" : "");
    card.dataset.pos = String(pos);
    if (mode === "organize") card.draggable = true;

    const thumb = document.createElement("div");
    thumb.className = "page-thumb";
    if (pg.type === "blank") {
      thumb.innerHTML = `<div class="page-blank">Blank</div>`;
    } else {
      const img = document.createElement("img");
      img.loading = "lazy";
      img.draggable = false;
      img.alt = `Page ${pg.index + 1}`;
      img.src = pageUrl(file.id, pg.index, 280, pg.rotate || 0, password);
      thumb.appendChild(img);
    }
    card.appendChild(thumb);

    const meta = document.createElement("div");
    meta.className = "page-meta";
    meta.innerHTML = `<span>#${pos + 1}</span><span>${pg.type === "blank" ? "Blank" : `p.${pg.index + 1}`}${pg.rotate ? ` · ${pg.rotate}°` : ""}</span>`;
    card.appendChild(meta);

    if (mode === "organize") {
      const btns = document.createElement("div");
      btns.className = "page-btns";
      btns.innerHTML = `
        <button type="button" class="pg-btn" data-act="left" title="Move left" ${pos === 0 ? "disabled" : ""}>←</button>
        <button type="button" class="pg-btn" data-act="right" title="Move right" ${pos === pages.length - 1 ? "disabled" : ""}>→</button>
        <button type="button" class="pg-btn" data-act="rot" title="Rotate 90°">↻</button>
        <button type="button" class="pg-btn" data-act="dup" title="Duplicate">+</button>
        <button type="button" class="pg-btn del" data-act="del" title="Remove" ${pages.length <= 1 ? "disabled" : ""}>×</button>
      `;
      btns.addEventListener("click", (e) => {
        e.stopPropagation();
        const act = e.target.closest("button")?.dataset.act;
        if (act === "left" && pos > 0) {
          [pages[pos - 1], pages[pos]] = [pages[pos], pages[pos - 1]];
          onUpdate("rerender");
        } else if (act === "right" && pos < pages.length - 1) {
          [pages[pos + 1], pages[pos]] = [pages[pos], pages[pos + 1]];
          onUpdate("rerender");
        } else if (act === "rot") {
          pg.rotate = ((pg.rotate || 0) + 90) % 360;
          onUpdate("rerender");
        } else if (act === "dup") {
          pages.splice(pos + 1, 0, { ...pg, uid: crypto.randomUUID() });
          onUpdate("rerender");
        } else if (act === "del" && pages.length > 1) {
          pages.splice(pos, 1);
          onUpdate("rerender");
        }
      });
      card.appendChild(btns);

      // Cross-browser reliable HTML5 Drag & Drop (requires setData + non-draggable img!)
      card.addEventListener("dragstart", (e) => {
        if (e.target.closest("button")) { e.preventDefault(); return; }
        dragFrom = pos;
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", String(pos));
        requestAnimationFrame(() => card.classList.add("dragging"));
      });
      card.addEventListener("dragend", () => {
        dragFrom = null;
        clearIndicators();
      });
      card.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (dragFrom === null || dragFrom === pos) return;
        e.dataTransfer.dropEffect = "move";
        const rect = card.getBoundingClientRect();
        const after = e.clientX > rect.left + rect.width / 2;
        grid.querySelectorAll(".drop-before,.drop-after").forEach((el) => el.classList.remove("drop-before", "drop-after"));
        card.classList.add(after ? "drop-after" : "drop-before");
      });
      card.addEventListener("drop", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const raw = e.dataTransfer.getData("text/plain");
        const from = dragFrom !== null ? dragFrom : (raw !== "" ? Number(raw) : null);
        if (from === null || Number.isNaN(from) || from === pos) { clearIndicators(); return; }
        const rect = card.getBoundingClientRect();
        const after = e.clientX > rect.left + rect.width / 2;
        const [moved] = pages.splice(from, 1);
        let target = pos;
        if (from < pos) target -= 1;
        if (after) target += 1;
        target = Math.max(0, Math.min(pages.length, target));
        pages.splice(target, 0, moved);
        dragFrom = null;
        clearIndicators();
        onUpdate("rerender");
      });
    } else {
      card.style.cursor = "pointer";
      card.addEventListener("click", () => {
        if (selectedSet.has(pos)) selectedSet.delete(pos);
        else selectedSet.add(pos);
        onUpdate("selection");
      });
      if (pos < pages.length - 1) {
        const cut = document.createElement("button");
        cut.type = "button";
        cut.className = "split-cut" + (splitCuts.has(pos) ? " active" : "");
        cut.title = splitCuts.has(pos) ? "Remove split" : "Split after this page";
        cut.textContent = "✂";
        cut.addEventListener("click", (e) => {
          e.stopPropagation();
          if (splitCuts.has(pos)) splitCuts.delete(pos);
          else splitCuts.add(pos);
          onUpdate("cuts");
        });
        card.appendChild(cut);
      }
    }

    grid.appendChild(card);
  });

  stage.appendChild(grid);
}

// Reorderable file card grid for Merge / Images-to-PDF (fixed: reorders by ID, non-draggable img + ← → buttons!)
export function renderReorderFileGrid({ stage, toolbar, files, onReorder }) {
  toolbar.innerHTML = `<div class="tb-group"><span class="hint mono">${files.length} files · drag or use ← → to set order</span></div>`;
  stage.innerHTML = "";
  const grid = document.createElement("div");
  grid.className = "page-grid";
  let dragFrom = null;

  files.forEach((f, pos) => {
    const card = document.createElement("div");
    card.className = "page-card";
    card.draggable = true;
    const canPrev = f.category === "pdf" || f.category === "image";

    card.innerHTML = `
      <div class="page-thumb">
        ${canPrev
          ? `<img src="/api/render/${f.id}/page/0?width=260" draggable="false" loading="lazy" alt="${escapeHtml(f.name)}" />`
          : `<div class="page-blank" style="text-align:center;padding:8px">${escapeHtml((f.ext || "FILE").toUpperCase())}<br/>${fmtBytes(f.size)}</div>`}
      </div>
      <div class="page-meta"><span class="mono">#${pos + 1}</span><span class="truncate" style="max-width:105px">${escapeHtml(f.name)}</span></div>
      <div class="page-btns">
        <button type="button" class="pg-btn" data-act="left" ${pos === 0 ? "disabled" : ""}>←</button>
        <button type="button" class="pg-btn" data-act="right" ${pos === files.length - 1 ? "disabled" : ""}>→</button>
        <button type="button" class="pg-btn del" data-act="rm">×</button>
      </div>
    `;
    card.querySelector(".page-btns").addEventListener("click", (e) => {
      e.stopPropagation();
      const act = e.target.closest("button")?.dataset.act;
      if (act === "left" && pos > 0) onReorder("swap", f.id, files[pos - 1].id);
      else if (act === "right" && pos < files.length - 1) onReorder("swap", f.id, files[pos + 1].id);
      else if (act === "rm") onReorder("remove", f.id);
    });
    card.addEventListener("dragstart", (e) => {
      if (e.target.closest("button")) { e.preventDefault(); return; }
      dragFrom = pos;
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", f.id);
      requestAnimationFrame(() => card.classList.add("dragging"));
    });
    card.addEventListener("dragend", () => {
      dragFrom = null;
      grid.querySelectorAll(".dragging,.drop-before,.drop-after").forEach((el) => el.classList.remove("dragging", "drop-before", "drop-after"));
    });
    card.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (dragFrom === null || dragFrom === pos) return;
      card.classList.add("drop-before");
    });
    card.addEventListener("dragleave", () => card.classList.remove("drop-before"));
    card.addEventListener("drop", (e) => {
      e.preventDefault();
      const fromId = e.dataTransfer.getData("text/plain") || (dragFrom !== null ? files[dragFrom]?.id : null);
      if (fromId && fromId !== f.id) onReorder("moveBefore", fromId, f.id);
    });
    grid.appendChild(card);
  });
  stage.appendChild(grid);
}

export function renderSinglePage({
  stage, toolbar, file, pageIndex, totalPages, onPageChange, password = "", setup,
}) {
  toolbar.innerHTML = `
    <div class="tb-group">
      <button type="button" class="btn btn-outline btn-sm" id="pg-prev" ${pageIndex <= 0 ? "disabled" : ""}>←</button>
      <span class="hint mono" style="padding:0 4px">${pageIndex + 1} / ${Math.max(1, totalPages)}</span>
      <button type="button" class="btn btn-outline btn-sm" id="pg-next" ${pageIndex >= totalPages - 1 ? "disabled" : ""}>→</button>
    </div>
    <div class="tb-group" id="pg-extra"></div>
  `;
  toolbar.querySelector("#pg-prev").onclick = () => onPageChange(Math.max(0, pageIndex - 1));
  toolbar.querySelector("#pg-next").onclick = () => onPageChange(Math.min(totalPages - 1, pageIndex + 1));

  stage.innerHTML = "";
  const wrap = document.createElement("div");
  wrap.className = "canvas-wrap";
  const img = document.createElement("img");
  img.draggable = false;
  img.src = pageUrl(file.id, pageIndex, 860, 0, password);
  img.alt = `Page ${pageIndex + 1}`;
  wrap.appendChild(img);

  const overlay = document.createElement("div");
  overlay.className = "overlay";
  wrap.appendChild(overlay);
  stage.appendChild(wrap);
  if (setup) setup(overlay, toolbar.querySelector("#pg-extra"));
}

export function renderPlacedItems(overlay, items, pageIndex, onChange) {
  overlay.innerHTML = "";
  items.filter((it) => it.page === "all" || it.page === pageIndex).forEach((item) => {
    const el = document.createElement("div");
    el.className = "placed";
    el.style.left = `${item.x * 100}%`;
    el.style.top = `${item.y * 100}%`;
    el.style.width = `${item.w * 100}%`;
    el.style.height = `${item.h * 100}%`;

    if (item.type === "image") {
      const im = document.createElement("img"); im.src = item.data_url; im.draggable = false; el.appendChild(im);
    } else if (item.type === "stamp") {
      el.style.border = "0"; el.style.background = "transparent";
      el.innerHTML = `<div class="placed-stamp" style="color:${escapeHtml(item.color || "#dc2626")}">${escapeHtml(item.label || "APPROVED")}</div>`;
    } else if (item.type === "text") {
      el.style.justifyContent = "flex-start"; el.style.alignItems = "flex-start"; el.style.padding = "2px 4px";
      el.style.color = item.color || "#111"; el.style.fontSize = `${Math.max(10, (item.font_size || 13) * 0.9)}px`;
      el.textContent = item.text || "";
    } else if (item.type === "highlight") {
      el.style.background = item.color || "#facc15"; el.style.opacity = String(item.opacity ?? 0.32); el.style.borderStyle = "solid";
    }

    const del = document.createElement("button"); del.type = "button"; del.className = "del"; del.textContent = "×";
    del.addEventListener("pointerdown", (e) => { e.stopPropagation(); const i = items.indexOf(item); if (i >= 0) items.splice(i, 1); onChange(); });
    el.appendChild(del);

    const rh = document.createElement("div"); rh.className = "rh"; el.appendChild(rh);

    el.addEventListener("pointerdown", (e) => {
      if (e.target === rh || e.target === del) return;
      e.preventDefault();
      const rect = overlay.getBoundingClientRect();
      const sx = e.clientX, sy = e.clientY, ox = item.x, oy = item.y;
      const move = (ev) => {
        item.x = Math.max(0, Math.min(1 - item.w, ox + (ev.clientX - sx) / rect.width));
        item.y = Math.max(0, Math.min(1 - item.h, oy + (ev.clientY - sy) / rect.height));
        el.style.left = `${item.x * 100}%`; el.style.top = `${item.y * 100}%`;
      };
      const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
      window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
    });
    rh.addEventListener("pointerdown", (e) => {
      e.stopPropagation(); e.preventDefault();
      const rect = overlay.getBoundingClientRect();
      const sx = e.clientX, sy = e.clientY, ow = item.w, oh = item.h;
      const move = (ev) => {
        item.w = Math.max(0.04, Math.min(1 - item.x, ow + (ev.clientX - sx) / rect.width));
        item.h = Math.max(0.025, Math.min(1 - item.y, oh + (ev.clientY - sy) / rect.height));
        el.style.width = `${item.w * 100}%`; el.style.height = `${item.h * 100}%`;
      };
      const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
      window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
    });
    overlay.appendChild(el);
  });
}

export function attachRedactionBoxes(overlay, boxes, pageIndex, fillColor, onChange) {
  overlay.classList.add("cross");
  const draw = () => {
    overlay.innerHTML = "";
    boxes.filter((b) => b.page === pageIndex).forEach((b) => {
      const el = document.createElement("div"); el.className = "redact-rect";
      el.style.background = fillColor || "#000";
      el.style.left = `${b.x * 100}%`; el.style.top = `${b.y * 100}%`;
      el.style.width = `${b.w * 100}%`; el.style.height = `${b.h * 100}%`;
      const d = document.createElement("button"); d.type = "button"; d.className = "del"; d.textContent = "×";
      d.addEventListener("pointerdown", (e) => { e.stopPropagation(); boxes.splice(boxes.indexOf(b), 1); draw(); onChange(); });
      el.appendChild(d); overlay.appendChild(el);
    });
  };
  draw();
  overlay.onpointerdown = (e) => {
    if (e.target.closest("button")) return;
    e.preventDefault();
    const r = overlay.getBoundingClientRect();
    const sx = (e.clientX - r.left) / r.width, sy = (e.clientY - r.top) / r.height;
    const draft = document.createElement("div"); draft.className = "redact-rect"; draft.style.background = fillColor || "#000"; draft.style.opacity = "0.55";
    overlay.appendChild(draft);
    let nx = sx, ny = sy, nw = 0, nh = 0;
    const move = (ev) => {
      const cx = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
      const cy = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height));
      nx = Math.min(sx, cx); ny = Math.min(sy, cy); nw = Math.abs(cx - sx); nh = Math.abs(cy - sy);
      draft.style.left = `${nx * 100}%`; draft.style.top = `${ny * 100}%`; draft.style.width = `${nw * 100}%`; draft.style.height = `${nh * 100}%`;
    };
    const up = () => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); draft.remove();
      if (nw > 0.01 && nh > 0.008) { boxes.push({ page: pageIndex, x: nx, y: ny, w: nw, h: nh }); draw(); onChange(); }
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  };
}

export function attachCropBox(overlay, box, onChange) {
  overlay.classList.add("cross");
  const draw = () => {
    overlay.innerHTML = `<div class="crop-rect" style="left:${box.x * 100}%;top:${box.y * 100}%;width:${box.w * 100}%;height:${box.h * 100}%"></div>`;
  };
  draw();
  overlay.onpointerdown = (e) => {
    e.preventDefault();
    const r = overlay.getBoundingClientRect();
    const sx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    const sy = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
    const move = (ev) => {
      const cx = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
      const cy = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height));
      box.x = Math.min(sx, cx); box.y = Math.min(sy, cy);
      box.w = Math.max(0.05, Math.abs(cx - sx)); box.h = Math.max(0.05, Math.abs(cy - sy));
      draw();
    };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); onChange(); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  };
}

export function renderWatermarkPreview(overlay, wm) {
  overlay.innerHTML = "";
  const layer = document.createElement("div"); layer.className = "wm-layer";
  if (wm.image_data_url) {
    const im = document.createElement("img");
    im.src = wm.image_data_url; im.style.width = `${(wm.image_scale || 0.35) * 100}%`;
    im.style.opacity = String(wm.opacity ?? 0.22); im.style.objectFit = "contain";
    layer.appendChild(im);
  } else if (wm.tiled) {
    const g = document.createElement("div"); g.className = "wm-grid";
    for (let i = 0; i < 9; i++) {
      const s = document.createElement("span"); s.className = "wm-txt";
      s.textContent = wm.text || "CONFIDENTIAL"; s.style.color = wm.color || "#dc2626";
      s.style.opacity = String(wm.opacity ?? 0.22); s.style.fontSize = `${Math.max(12, (wm.font_size || 46) * 0.6)}px`;
      s.style.transform = `rotate(${-Number(wm.rotation || 45)}deg)`; g.appendChild(s);
    }
    layer.appendChild(g);
  } else {
    const s = document.createElement("span"); s.className = "wm-txt";
    s.textContent = wm.text || "CONFIDENTIAL"; s.style.color = wm.color || "#dc2626";
    s.style.opacity = String(wm.opacity ?? 0.22); s.style.fontSize = `${Math.max(14, (wm.font_size || 46) * 0.78)}px`;
    s.style.transform = `rotate(${-Number(wm.rotation || 45)}deg)`;
    if (wm.position === "top") layer.style.alignItems = "flex-start";
    if (wm.position === "bottom") layer.style.alignItems = "flex-end";
    layer.style.padding = "12% 0"; layer.appendChild(s);
  }
  overlay.appendChild(layer);
}

export function renderInspectPanel(stage, info) {
  stage.innerHTML = `<div class="panel">
    <div class="stats">
      <div class="stat"><span>Pages</span><strong>${info.page_count}</strong></div>
      <div class="stat"><span>Size</span><strong>${fmtBytes(info.file_size)}</strong></div>
      <div class="stat"><span>Encrypted</span><strong>${info.encrypted ? "Yes" : "No"}</strong></div>
      <div class="stat"><span>Images</span><strong>${info.total_images}</strong></div>
      <div class="stat"><span>Forms</span><strong>${(info.form_fields || []).length}</strong></div>
    </div>
    <table class="tbl" style="margin-bottom:16px"><tbody>
      ${Object.entries(info.metadata || {}).filter(([, v]) => v).map(([k, v]) => `<tr><th style="width:120px">${escapeHtml(k)}</th><td class="mono">${escapeHtml(v)}</td></tr>`).join("") || '<tr><td colspan="2" class="hint">No metadata</td></tr>'}
    </tbody></table>
    <table class="tbl"><thead><tr><th>Page</th><th>Size (mm)</th><th>Rot</th><th>Imgs</th><th>Chars</th></tr></thead><tbody>
      ${(info.pages || []).slice(0, 60).map((p) => `<tr><td class="mono">#${p.page}</td><td class="mono">${p.width_mm} × ${p.height_mm}</td><td class="mono">${p.rotation}°</td><td class="mono">${p.images}</td><td class="mono">${p.chars}</td></tr>`).join("")}
    </tbody></table>
  </div>`;
}

export function renderDiffPanel(stage, result) {
  const d = result.details || {};
  const lines = d.text_diff_lines || [];
  stage.innerHTML = `<div class="panel">
    <div class="stats">
      <div class="stat"><span>Doc A</span><strong>${d.pages_a ?? "—"} pgs</strong></div>
      <div class="stat"><span>Doc B</span><strong>${d.pages_b ?? "—"} pgs</strong></div>
      <div class="stat"><span>Changed</span><strong style="color:${d.changed_pages ? "var(--red)" : "var(--green)"}">${d.changed_pages ?? 0} pgs</strong></div>
    </div>
    <iframe src="/api/download/${result.id}?inline=1" style="width:100%;height:460px;border:1px solid var(--border);border-radius:6px;background:#fff;margin-bottom:14px"></iframe>
    <pre class="diff">${lines.length ? lines.map((l) => { const e = escapeHtml(l); return l.startsWith("+") && !l.startsWith("+++") ? `<span class="d-add">${e}</span>` : l.startsWith("-") && !l.startsWith("---") ? `<span class="d-del">${e}</span>` : e; }).join("\n") : "No text differences."}</pre>
  </div>`;
}

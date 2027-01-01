// Folio API client & formatting utilities

export function fmtBytes(bytes) {
  if (bytes === 0) return "0 B";
  if (!bytes || bytes < 0) return "—";
  const units = ["B", "KB", "MB", "GB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / Math.pow(1024, i);
  return `${val >= 100 || i === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[i]}`;
}

export function fmtDuration(sec) {
  if (!sec && sec !== 0) return "";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return m > 0 ? `${m}:${String(s).padStart(2, "0")}` : `${s}s`;
}

export function describeFileMeta(file) {
  const m = file.meta || {};
  const parts = [fmtBytes(file.size)];
  if (m.page_count) parts.push(`${m.page_count} ${m.page_count === 1 ? "pg" : "pgs"}`);
  if (m.encrypted && m.needs_pass) parts.push("locked");
  if (m.width && m.height) parts.push(`${m.width}×${m.height}`);
  if (m.slides) parts.push(`${m.slides} slides`);
  if (m.sheets) parts.push(`${m.sheets.length} ${m.sheets.length === 1 ? "sheet" : "sheets"}`);
  if (m.rows) parts.push(`${m.rows} rows`);
  if (m.duration_s) parts.push(fmtDuration(m.duration_s));
  if (m.entries) parts.push(`${m.entries} files`);
  return parts.join(" · ");
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export async function apiJson(url, options = {}) {
  const opts = { ...options };
  if (opts.body && typeof opts.body !== "string" && !(opts.body instanceof FormData)) {
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      msg = data.detail || data.error || msg;
    } catch {
      const txt = await res.text();
      if (txt) msg = txt.slice(0, 220);
    }
    throw new Error(msg);
  }
  return res.json();
}

export async function uploadFiles(fileList) {
  const fd = new FormData();
  for (const f of fileList) fd.append("files", f);
  const res = await fetch("/api/upload", { method: "POST", body: fd });
  if (!res.ok) {
    let msg = `Upload failed (${res.status})`;
    try {
      const d = await res.json();
      msg = d.detail || msg;
    } catch {}
    throw new Error(msg);
  }
  const data = await res.json();
  return data.files || [];
}

export function triggerDownload(url, filename) {
  const a = document.createElement("a");
  a.href = url;
  if (filename) a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

export function toast(message, kind = "info", duration = 3600) {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.2s ease";
    setTimeout(() => el.remove(), 220);
  }, duration);
}

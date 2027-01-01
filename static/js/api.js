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

const CHUNK_THRESHOLD_BYTES = 20 * 1024 * 1024; // Switch to chunked uploads above 20 MB
const DEFAULT_CHUNK_BYTES = 16 * 1024 * 1024;   // Safe well under Cloudflare's 100 MB per-request cap

async function uploadSingleChunk(uploadId, index, blob, maxRetries = 3) {
  let lastErr;
  for (let attempt = 1; attempt <= maxRetries; attempt++) {
    try {
      const fd = new FormData();
      fd.append("chunk", blob, `chunk_${index}.part`);
      const res = await fetch(`/api/upload/chunk/${uploadId}?index=${index}`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) {
        let msg = `Chunk ${index} failed (${res.status})`;
        try {
          const d = await res.json();
          msg = d.detail || msg;
        } catch {}
        throw new Error(msg);
      }
      return await res.json();
    } catch (err) {
      lastErr = err;
      if (attempt < maxRetries) {
        await new Promise((r) => setTimeout(r, 400 * attempt));
      }
    }
  }
  throw lastErr;
}

async function uploadFileChunked(file, onProgress) {
  const init = await apiJson("/api/upload/init", {
    method: "POST",
    body: { filename: file.name, size: file.size },
  });
  const uploadId = init.upload_id;
  const chunkSize = Math.min(init.chunk_size || DEFAULT_CHUNK_BYTES, 64 * 1024 * 1024);
  const totalChunks = Math.ceil(file.size / chunkSize);

  try {
    let sent = 0;
    for (let i = 0; i < totalChunks; i++) {
      const start = i * chunkSize;
      const end = Math.min(file.size, start + chunkSize);
      const blob = file.slice(start, end);
      await uploadSingleChunk(uploadId, i, blob);
      sent = end;
      if (onProgress) onProgress({ file, loaded: sent, total: file.size, chunk: i + 1, totalChunks });
    }
    const res = await apiJson(`/api/upload/complete/${uploadId}`, { method: "POST" });
    return res.file;
  } catch (err) {
    fetch(`/api/upload/${uploadId}`, { method: "DELETE" }).catch(() => {});
    throw err;
  }
}

export async function uploadFiles(fileList, onProgress) {
  const files = Array.from(fileList);
  const small = files.filter((f) => f.size <= CHUNK_THRESHOLD_BYTES);
  const large = files.filter((f) => f.size > CHUNK_THRESHOLD_BYTES);
  const results = [];

  if (small.length) {
    const fd = new FormData();
    for (const f of small) fd.append("files", f);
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
    results.push(...(data.files || []));
  }

  for (const f of large) {
    const rec = await uploadFileChunked(f, onProgress);
    results.push(rec);
  }

  return results;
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
  if (!container) return null;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.appendChild(el);
  if (duration > 0) {
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, duration);
  }
  return {
    update: (msg, newKind) => {
      el.textContent = msg;
      if (newKind) el.className = `toast ${newKind}`;
    },
    close: (delay = 0) => {
      setTimeout(() => {
        el.style.opacity = "0";
        el.style.transition = "opacity 0.2s ease";
        setTimeout(() => el.remove(), 220);
      }, delay);
    },
  };
}

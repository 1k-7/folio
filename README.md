# Folio — Self-Hosted PDF & Universal File Workbench

A clean, fast, ad-free self-hosted alternative to iLovePDF, Smallpdf, and Adobe Acrobat Web — designed to run on a subdomain like `pdf.yourdomain.com` on your own VPS.

## Highlights
- **30+ PDF Tools:** Merge (mixed PDFs/Office/images/text), visual Split (range, every N, dividers, bookmarks), Organize (drag-reorder, rotate, duplicate, blank pages), Interleave duplex scans, N-Up & saddle-stitch Booklet imposition, Resize/Normalize, Repair & Linearize, Grayscale/B&W.
- **Exact Target-Size Compression:** Ghostscript + PyMuPDF hybrid compressor with presets *plus* exact target KB mode.
- **True Permanent Redaction:** Draw boxes visually and/or auto-redact emails, phones, SSNs, credit cards, URLs, keywords, and custom regex via content-stream destruction (`apply_redactions`).
- **Interactive Signing & Markup:** Draw, type, or upload signatures, quick stamps (`APPROVED`, `CONFIDENTIAL`, `PAID`, etc.), text notes, highlights, live-preview watermarks (single/tiled/logo), drag-to-crop + auto-trim whitespace, page numbers & Bates stamps, headers/footers.
- **Security & Extraction:** AES-256 encryption with granular permissions, Unlock, Metadata/XMP/JS Sanitizer, Vector/Raster Flatten, Tesseract OCR (searchable PDF or TXT), Table Extraction (XLSX/CSV/JSON), PDF to Markdown, Embedded Image Ripper, Deep Inspector, AcroForm Filler, and Visual + Unified Text Diff comparison.
- **Universal Any-to-Any Converter:** Documents (`PDF`, `DOCX`, `DOC`, `ODT`, `RTF`, `TXT`, `MD`, `HTML`, `EPUB`, `RST`, `TEX`), Spreadsheets & Data (`XLSX`, `XLS`, `ODS`, `CSV`, `TSV`, `JSON`, `JSONL`, `YAML`, `XML`, `SQL`), Presentations (`PPTX`, `PPT`, `ODP`), Images (`PNG`, `JPG`, `WEBP`, `AVIF`, `HEIC`, `SVG`, `TIFF`, `BMP`, `ICO`, `GIF`), Audio (`MP3`, `WAV`, `FLAC`, `M4A`, `OGG`, `OPUS`), Video (`MP4`, `WEBM`, `MKV`, `MOV`, `AVI`, animated `GIF`), and Archives (`ZIP`, `TAR`, `TAR.GZ`, `TAR.BZ2`, `TAR.XZ`, `7Z`).
- **Reusable Workflow Pipelines:** Chain operations into 1-click recipes (e.g., *Convert → OCR → Redact PII → Sanitize → Watermark → Compress → Protect*).
- **Zero fluff:** Keyboard command palette (`⌘K`), drag-drop anywhere, output chaining (*Edit next*), light & dark themes, auto-TTL cleanup, optional HTTP Basic Auth.

## Quick VPS Deployment (Cloudflare Tunnel — recommended, zero open ports)

Run `bash deploy.sh` and pick **Option 2** (paste your Cloudflare Zero Trust tunnel token, with Public Hostname `pdf.yourdomain.com` → `http://folio:8000`).

Or, if you already run `cloudflared` on your VPS host, pick **Option 3** and add this ingress rule to `~/.cloudflared/config.yml`:

```yaml
ingress:
  - hostname: pdf.yourdomain.com
    service: http://127.0.0.1:8000
  - service: http_status:404
```

*(Files over **20 MB** automatically upload in **16 MB chunks**, smoothly bypassing Cloudflare's 100 MB per-request upload cap up to `FOLIO_MAX_UPLOAD_MB`.)*

## Alternative Deployment (Docker + Caddy)

1. Copy the folder to your VPS and run `bash deploy.sh` (pick **Option 1**), or manually:
   ```bash
   cp .env.example .env
   ```
2. Point DNS `A` record for `pdf.yourdomain.com` to your VPS IP.
3. Update `Caddyfile` with your subdomain and uncomment the `caddy` service in `docker-compose.yml` (or point your existing Caddy/Nginx/Traefik reverse proxy to `127.0.0.1:8000` with `client_max_body_size 500M`).
4. Launch:
   ```bash
   docker compose up -d --build
   ```

## Local Development (without Docker)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

## Security Notes
- Set `FOLIO_BASIC_USER` and `FOLIO_BASIC_PASS` in `.env` (or put behind Authelia / Tailscale / Cloudflare Access) for private personal use.
- Uploaded and generated files are automatically deleted after `FOLIO_FILE_TTL_SECONDS` (default 2 hours).

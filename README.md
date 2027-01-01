# Convert (Folio) — Self-Hosted Universal File Converter & PDF Workbench

A clean, fast, ad-free self-hosted universal file converter and PDF toolkit — designed to run on a subdomain like `convert.yourdomain.com` on your own VPS.

## Highlights
- **30+ PDF Tools:** Merge (mixed PDFs/Office/images/text), visual Split (range, every N, dividers, bookmarks), Organize (drag-reorder, rotate, duplicate, blank pages), Interleave duplex scans, N-Up & saddle-stitch Booklet imposition, Resize/Normalize, Repair & Linearize, Grayscale/B&W.
- **Exact Target-Size Compression:** Ghostscript + PyMuPDF hybrid compressor with presets *plus* exact target KB mode.
- **True Permanent Redaction:** Draw boxes visually and/or auto-redact emails, phones, SSNs, credit cards, URLs, keywords, and custom regex via content-stream destruction (`apply_redactions`).
- **Interactive Signing & Markup:** Draw, type, or upload signatures, quick stamps (`APPROVED`, `CONFIDENTIAL`, `PAID`, etc.), text notes, highlights, live-preview watermarks (single/tiled/logo), drag-to-crop + auto-trim whitespace, page numbers & Bates stamps, headers/footers.
- **Security & Extraction:** AES-256 encryption with granular permissions, Unlock, Metadata/XMP/JS Sanitizer, Vector/Raster Flatten, Tesseract OCR (searchable PDF or TXT), Table Extraction (XLSX/CSV/JSON), PDF to Markdown, Embedded Image Ripper, Deep Inspector, AcroForm Filler, and Visual + Unified Text Diff comparison.
- **Universal Any-to-Any Converter (185+ Extensions):**
  - *Documents & Notebooks:* `PDF`, `DOCX`, `DOC`, `ODT`, `FODT`, `RTF`, `TXT`, `MD`, `HTML`, `IPYNB`, `TEX`, `RST`, `ADOC`, `ORG`, `TYP`, `MEDIAWIKI`, `TEXTILE`, `DOCBOOK`, `MAN`, `BIB`, `OPML`
  - *Ebooks & Comics:* `EPUB`, `FB2`, `MOBI`, `AZW3`, `CBZ`, `XPS`, `OXPS`
  - *Spreadsheets & Data:* `XLSX`, `XLSM`, `XLS`, `ODS`, `FODS`, `CSV`, `TSV`, `JSON`, `JSONL`, `NDJSON`, `YAML`, `TOML`, `INI`, `XML`, `SQL`
  - *Presentations:* `PPTX`, `PPSX`, `PPT`, `ODP`, `FODP` (to PDF, PNG/JPG/WEBP slide decks, CBZ, or TXT)
  - *Images & Icons:* `PNG`, `JPG`, `WEBP`, `AVIF`, `HEIC`, `SVG`, `GIF`, `APNG`, `TIFF`, `BMP`, `ICO`, `ICNS`, `CUR`, `TGA`, `JP2`, `PCX`, `PPM`, `PGM`, `PBM`, `DDS`, `HDR`, `PSD`, `WBMP`, `XBM`, `XPM`, `EPS` (plus RAW read support)
  - *Audio & Video:* `MP4`, `MKV`, `WEBM`, `MOV`, `AVI`, `FLV`, `WMV`, `M4V`, `MPG`, `OGV`, `3GP`, `TS`, `VOB`, `ASF`, `MXF`, animated `GIF`/`WEBP`/`APNG`, `MP3`, `WAV`, `FLAC`, `ALAC`, `M4A`, `AAC`, `OGG`, `OPUS`, `WMA`, `AIFF`, `AC3`, `EAC3`, `MP2`, `AU`, `CAF`, `MKA`, `VOC`
  - *Fonts, Subtitles & Archives:* `TTF`, `OTF`, `WOFF`, `WOFF2` · `SRT`, `VTT`, `ASS`, `SSA`, `LRC`, `TXT` · `ZIP`, `7Z`, `TAR`, `TAR.GZ`, `TAR.BZ2`, `TAR.XZ`, `GZ`/`BZ2`/`XZ`, `RAR`/`ISO`/`CAB` (extract)
- **Reusable Workflow Pipelines:** Chain operations into 1-click recipes (e.g., *Convert → OCR → Redact PII → Sanitize → Watermark → Compress → Protect*).
- **Zero fluff:** Keyboard command palette (`⌘K`), drag-drop anywhere, output chaining (*Edit next*), built-in Cloudflare-aware rate limiting, private per-browser history, auto-TTL cleanup, optional HTTP Basic Auth.

## Quick VPS Deployment (Cloudflare Tunnel — recommended, zero open ports)

Run `bash deploy.sh` and pick **Option 2** (paste your Cloudflare Zero Trust tunnel token, with Public Hostname `convert.yourdomain.com` → `http://folio:8000`).

Or, if you already run `cloudflared` on your VPS host, pick **Option 3** and add this ingress rule to `~/.cloudflared/config.yml`:

```yaml
ingress:
  - hostname: convert.yourdomain.com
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

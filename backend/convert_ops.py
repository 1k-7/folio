"""
Universal Any-to-Any file conversion engine for Folio.
Supports Documents, PDFs, Spreadsheets, Structured Data, Presentations,
Images (incl. HEIC/AVIF/SVG/TIFF/ICO/PSD), Audio, Video (incl. Animated GIF),
and Archives (ZIP, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, 7Z, RAR extraction).
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import fitz
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 40_000_000

from .config import SUBPROCESS_TIMEOUT_SECONDS
from .engines import detect_extension, find_libreoffice_bin, find_magick_bin, get_category
from .security import (
    MAX_ARCHIVE_FILES,
    MAX_ARCHIVE_RATIO,
    MAX_ARCHIVE_UNCOMPRESSED_BYTES,
    is_safe_subpath,
    safe_parse_xml_to_df,
    safe_subprocess_env,
    sanitize_html_for_render,
    sanitize_svg_bytes,
    validate_media_options,
    write_safe_lo_profile,
)

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass


def _run_libreoffice(src: Path, target_ext: str, work_dir: Path) -> Path:
    lo = find_libreoffice_bin()
    if not lo:
        raise RuntimeError("LibreOffice is not installed on this server.")
    out_dir = work_dir / f"lo_{abs(hash(str(src))) % 99999}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Isolated hardened user profile: disables macros, automatic external links, and lock contention
    profile = work_dir / f"lo_prof_{abs(hash(str(src))) % 99999}"
    write_safe_lo_profile(profile)
    cmd = [
        lo,
        f"-env:UserInstallation=file://{profile}",
        "--headless",
        "--norestore",
        "--nolockcheck",
        "--convert-to",
        target_ext,
        "--outdir",
        str(out_dir),
        str(src),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env=safe_subprocess_env(),
    )
    expected = out_dir / f"{src.stem}.{target_ext}"
    if expected.exists():
        return expected
    # Sometimes LibreOffice emits a slightly different case or suffix
    matches = sorted(out_dir.glob(f"*.{target_ext}"), key=lambda p: p.stat().st_mtime, reverse=True)
    if matches:
        return matches[0]
    raise RuntimeError(f"LibreOffice conversion to .{target_ext} failed: {(proc.stderr or proc.stdout)[:240]}")


_PANDOC_FMT_MAP = {
    "md": "gfm", "markdown": "gfm", "adoc": "asciidoc", "asciidoc": "asciidoc",
    "tex": "latex", "latex": "latex", "typ": "typst", "bib": "bibtex",
    "bibtex": "bibtex", "txt": "plain", "htm": "html", "html": "html",
    "rst": "rst", "org": "org", "mediawiki": "mediawiki", "textile": "textile",
    "docbook": "docbook", "ipynb": "ipynb", "man": "man", "opml": "opml",
    "epub": "epub", "fb2": "fb2", "docx": "docx", "odt": "odt",
    "rtf": "rtf", "pptx": "pptx",
}


_PANDOC_TEMPLATE_TARGETS = {"docx", "odt", "epub", "pptx"}


def _strip_pandoc_ast_images(node: Any) -> Any:
    """Remove external/file Image targets from Pandoc JSON AST so step-2 writers can never SSRF or LFI."""
    if isinstance(node, list):
        return [_strip_pandoc_ast_images(x) for x in node]
    if isinstance(node, dict):
        if node.get("t") == "Image" and isinstance(node.get("c"), list) and len(node["c"]) >= 3:
            target = node["c"][2]
            url = target[0] if isinstance(target, list) and target else ""
            if not (isinstance(url, str) and url.startswith("data:image/")):
                # Replace with alt text span
                return {"t": "Span", "c": [["", [], []], _strip_pandoc_ast_images(node["c"][1])]}
        return {k: _strip_pandoc_ast_images(v) for k, v in node.items()}
    return node


def _run_pandoc(src: Path, dst: Path, from_fmt: Optional[str] = None, to_fmt: Optional[str] = None) -> bool:
    if not shutil.which("pandoc"):
        return False
    s_ext = detect_extension(src.name)
    t_ext = detect_extension(dst.name)
    in_f = from_fmt or _PANDOC_FMT_MAP.get(s_ext)
    out_f = to_fmt or _PANDOC_FMT_MAP.get(t_ext)
    env = safe_subprocess_env()

    # For container outputs needing Pandoc's bundled data templates (docx/odt/epub/pptx),
    # parse under --sandbox to JSON AST first (blocks ALL ..include / #+INCLUDE / \input / SSRF),
    # strip external/file Image nodes, then serialize JSON AST -> target container.
    if t_ext in _PANDOC_TEMPLATE_TARGETS:
        attempts = [in_f] if in_f else []
        if s_ext in ("md", "markdown"):
            attempts.append("gfm-yaml_metadata_block")
        attempts.append(None)
        for fmt_try in attempts:
            ast_cmd = ["pandoc", "--sandbox", str(src), "-t", "json"]
            if fmt_try:
                ast_cmd.extend(["-f", fmt_try])
            ast_proc = subprocess.run(
                ast_cmd, capture_output=True, text=True,
                timeout=SUBPROCESS_TIMEOUT_SECONDS, env=env,
            )
            if ast_proc.returncode == 0 and ast_proc.stdout.strip():
                try:
                    ast_obj = json.loads(ast_proc.stdout)
                    ast_clean = json.dumps(_strip_pandoc_ast_images(ast_obj))
                except Exception:
                    continue
                out_cmd = ["pandoc", "-f", "json", "-o", str(dst)]
                if out_f:
                    out_cmd.extend(["-t", out_f])
                if t_ext == "epub":
                    out_cmd.append("--standalone")
                out_proc = subprocess.run(
                    out_cmd, input=ast_clean, capture_output=True, text=True,
                    timeout=SUBPROCESS_TIMEOUT_SECONDS, env=env,
                )
                if out_proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                    return True
        return False

    # All other targets run directly under --sandbox
    in_attempts = [in_f] if in_f else []
    if s_ext in ("md", "markdown"):
        in_attempts.append("gfm-yaml_metadata_block")
    in_attempts.append(None)
    for fmt_try in in_attempts:
        cmd = ["pandoc", "--sandbox", str(src), "-o", str(dst)]
        if fmt_try:
            cmd.extend(["-f", fmt_try])
        if out_f:
            cmd.extend(["-t", out_f])
        if t_ext in ("html", "htm", "fb2", "man"):
            cmd.append("--standalone")
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=SUBPROCESS_TIMEOUT_SECONDS, env=env,
        )
        if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
            return True
    return False


def convert_file_to_pdf(src: Path, dst: Path, work_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Convert virtually any supported document, spreadsheet, presentation, image, or text file to PDF."""
    ext = detect_extension(src.name)
    cat = get_category(ext)
    own_tmp = False
    if work_dir is None:
        work_dir = Path(tempfile.mkdtemp(prefix="folio_topdf_"))
        own_tmp = True
    try:
        if ext == "pdf":
            shutil.copy2(src, dst)
            return {"engine": "passthrough"}

        if cat == "image":
            from .pdf_ops import images_to_pdf
            images_to_pdf([src], dst, page_size="fit", margin_mm=0)
            return {"engine": "pillow+pymupdf"}

        if ext in ("md", "markdown"):
            from .pdf_ops import markup_to_pdf
            txt = src.read_text(encoding="utf-8-sig", errors="replace")
            return markup_to_pdf(txt, dst, work_dir, source_type="markdown")

        if ext in ("html", "htm"):
            from .pdf_ops import markup_to_pdf
            txt = sanitize_html_for_render(src.read_text(encoding="utf-8-sig", errors="replace"))
            return markup_to_pdf(txt, dst, work_dir, source_type="html")

        if ext in ("csv", "tsv", "json", "jsonl", "ndjson", "yaml", "yml", "toml", "ini"):
            df = _load_dataframe(src, ext)
            html = _dataframe_to_styled_html(df, title=src.stem)
            # Use fast PyMuPDF Story for tabular data PDFs to avoid LibreOffice hangs on large files
            try:
                pw, ph = 595.28, 841.89
                if len(df.columns) >= 5:
                    pw, ph = 841.89, 595.28  # landscape for wide tables
                mediabox = fitz.Rect(0, 0, pw, ph)
                where = mediabox + (24, 24, -24, -24)
                story = fitz.Story(html=html)
                writer = fitz.DocumentWriter(str(dst))
                more = True
                pages = 0
                while more and pages < 200:
                    dev = writer.begin_page(mediabox)
                    more, _ = story.place(where)
                    story.draw(dev)
                    writer.end_page()
                    pages += 1
                writer.close()
                if dst.exists() and dst.stat().st_size > 0:
                    return {"engine": "pymupdf-story", "pages": pages, "rows": len(df)}
            except Exception:
                pass
            from .pdf_ops import markup_to_pdf
            return markup_to_pdf(html, dst, work_dir, source_type="html")

        if ext in ("txt", "log", "py", "js", "css", "sh", "ini", "toml", "cfg", "env", "srt", "vtt", "sql", "xml"):
            raw = src.read_text(encoding="utf-8-sig", errors="replace")
            truncated_note = ""
            if len(raw) > 200_000:
                raw = raw[:200_000]
                truncated_note = f"\n\n[... Preview truncated at 200,000 characters from {src.stat().st_size:,} bytes ...]"
            escaped = (
                (raw + truncated_note).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            )
            html = f"""<!doctype html><html><head><meta charset='utf-8'><style>
            body {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 9pt; line-height: 1.4; margin: 24px; color: #16161a; white-space: pre-wrap; word-break: break-word; }}
            </style></head><body>{escaped}</body></html>"""
            from .pdf_ops import markup_to_pdf
            return markup_to_pdf(html, dst, work_dir, source_type="html")

        # Try LibreOffice for Office / OpenDocument / RTF / Presentations / Spreadsheets
        if find_libreoffice_bin() and ext in (
            "docx", "doc", "odt", "fodt", "rtf", "xlsx", "xlsm", "xls", "ods", "fods",
            "pptx", "ppsx", "ppt", "odp", "fodp", "wps", "sxw",
        ):
            pdf_out = _run_libreoffice(src, "pdf", work_dir)
            shutil.copy2(pdf_out, dst)
            return {"engine": "libreoffice"}

        # EPUB / RST / LaTeX / Org / FB2 -> HTML via pandoc -> PDF
        if shutil.which("pandoc"):
            html_mid = work_dir / f"{src.stem}.html"
            if _run_pandoc(src, html_mid):
                from .pdf_ops import markup_to_pdf
                txt = html_mid.read_text(encoding="utf-8", errors="replace")
                return markup_to_pdf(txt, dst, work_dir, source_type="html")

        # Last resort: PyMuPDF can natively open EPUB, XPS, CBZ, FB2, MOBI, SVG!
        doc = fitz.open(str(src))
        pdf_bytes = doc.convert_to_pdf()
        doc.close()
        dst.write_bytes(pdf_bytes)
        return {"engine": "pymupdf-native"}
    finally:
        if own_tmp:
            shutil.rmtree(work_dir, ignore_errors=True)


def _cell_to_text(val: Any, max_len: int = 240) -> str:
    if val is None or (isinstance(val, float) and val != val):
        return ""
    if isinstance(val, (dict, list)):
        s = json.dumps(val, ensure_ascii=False)
    else:
        s = str(val)
    if max_len and len(s) > max_len:
        return s[:max_len] + "…"
    return s


def _normalize_any_to_df(raw: Any):
    """Convert any parsed JSON/YAML structure safely into a pandas DataFrame."""
    import pandas as pd

    if raw is None:
        return pd.DataFrame([{"value": None}])

    if isinstance(raw, list):
        if not raw:
            return pd.DataFrame(columns=["value"])
        if all(isinstance(x, dict) for x in raw):
            try:
                return pd.json_normalize(raw, max_level=2)
            except Exception:
                return pd.DataFrame([{k: _cell_to_text(v, 0) for k, v in row.items()} for row in raw])
        if all(not isinstance(x, (dict, list)) for x in raw):
            return pd.DataFrame({"value": raw})
        # Mixed list (strings, numbers, lists, dicts)
        normalized = []
        for item in raw:
            if isinstance(item, dict):
                normalized.append(item)
            else:
                normalized.append({"value": _cell_to_text(item, 0)})
        try:
            return pd.json_normalize(normalized, max_level=2)
        except Exception:
            return pd.DataFrame({"value": [_cell_to_text(x, 0) for x in raw]})

    if isinstance(raw, dict):
        # If dict wraps a single obvious list of records (e.g. {"items": [...], "meta": {...}}), prefer that
        list_candidates = [
            v for v in raw.values()
            if isinstance(v, list) and len(v) > 0 and all(isinstance(x, dict) for x in v[:25])
        ]
        if list_candidates:
            best = max(list_candidates, key=len)
            return _normalize_any_to_df(best)
        # If dict values are all simple lists/primitives of huge length (e.g. {"title1": "text", ...}), make clean key/value table
        if len(raw) > 8 or any(isinstance(v, (dict, list)) for v in raw.values()):
            rows = []
            for k, v in raw.items():
                if isinstance(v, dict):
                    row = {"key": str(k)}
                    for sk, sv in v.items():
                        row[str(sk)] = _cell_to_text(sv, 0)
                    rows.append(row)
                else:
                    rows.append({"key": str(k), "value": _cell_to_text(v, 0)})
            return pd.DataFrame(rows)
        try:
            return pd.json_normalize([raw], max_level=2)
        except Exception:
            return pd.DataFrame([{"key": str(k), "value": _cell_to_text(v, 0)} for k, v in raw.items()])

    return pd.DataFrame([{"value": raw}])


def _sanitize_col_xml(name: Any, idx: int) -> str:
    import re as _re
    s = _re.sub(r"[^A-Za-z0-9_]+", "_", str(name)).strip("_")
    if not s or s[0].isdigit():
        s = f"col_{idx}_{s}" if s else f"col_{idx}"
    return s


def _sanitize_df_for_excel(df):
    import re as _re
    import pandas as pd
    ctrl_re = _re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
    clean = df.copy()
    for col in clean.columns:
        if clean[col].dtype == object or pd.api.types.is_string_dtype(clean[col]):
            clean[col] = clean[col].map(
                lambda v: ctrl_re.sub("", _cell_to_text(v, 32000)) if v is not None else v
            )
    return clean


def _load_dataframe(src: Path, ext: str):
    import pandas as pd

    if ext == "csv":
        try:
            return pd.read_csv(src, encoding="utf-8-sig")
        except UnicodeDecodeError:
            return pd.read_csv(src, encoding="latin-1")
    if ext == "tsv":
        try:
            return pd.read_csv(src, sep="\t", encoding="utf-8-sig")
        except UnicodeDecodeError:
            return pd.read_csv(src, sep="\t", encoding="latin-1")
    if ext in ("xlsx", "xlsm"):
        return pd.read_excel(src)
    if ext == "xls":
        return pd.read_excel(src, engine="xlrd")
    if ext in ("ods", "fods"):
        return pd.read_excel(src, engine="odf")
    if ext == "json":
        text = src.read_text(encoding="utf-8-sig", errors="replace").strip()
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            rows = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
            raw = rows
        return _normalize_any_to_df(raw)
    if ext in ("jsonl", "ndjson"):
        rows = [json.loads(ln) for ln in src.read_text(encoding="utf-8-sig", errors="replace").splitlines() if ln.strip()]
        return _normalize_any_to_df(rows)
    if ext in ("yaml", "yml"):
        import yaml
        raw = yaml.safe_load(src.read_text(encoding="utf-8-sig", errors="replace"))
        return _normalize_any_to_df(raw)
    if ext == "toml":
        import tomllib
        raw = tomllib.loads(src.read_text(encoding="utf-8-sig", errors="replace"))
        return _normalize_any_to_df(raw)
    if ext == "ini":
        import configparser
        cp = configparser.ConfigParser(interpolation=None)
        cp.read_string(src.read_text(encoding="utf-8-sig", errors="replace"))
        rows = [{"section": sec, "key": k, "value": v} for sec in cp.sections() for k, v in cp.items(sec)]
        return pd.DataFrame(rows or [{"section": "", "key": "", "value": ""}])
    if ext == "xml":
        return safe_parse_xml_to_df(src)
    raise ValueError(f"Cannot parse .{ext} as structured tabular data.")


def _dataframe_to_styled_html(df, title: str = "Data", max_rows: int = 300, max_cols: int = 12) -> str:
    total_rows = len(df)
    total_cols = len(df.columns)
    sub = df.head(max_rows).iloc[:, :max_cols].copy()
    for col in sub.columns:
        sub[col] = sub[col].map(lambda v: _cell_to_text(v, 220))
    safe_title = str(title).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    notes = []
    if total_rows > max_rows:
        notes.append(f"showing first {max_rows:,} of {total_rows:,} rows")
    if total_cols > max_cols:
        notes.append(f"first {max_cols} of {total_cols} columns")
    note_html = f"<p style='color:#666;font-size:8pt;margin:4px 0 10px'>Note: {', '.join(notes)} — export to CSV/XLSX for full dataset.</p>" if notes else ""
    table_html = sub.to_html(index=False, border=0, classes="folio-table", escape=True)
    return f"""<!doctype html><html><head><meta charset='utf-8'><style>
    body {{ font-family: 'Liberation Sans', sans-serif; font-size: 8.5pt; color: #16161a; margin: 16px; }}
    h1 {{ font-size: 13pt; margin: 0 0 6px 0; }}
    table.folio-table {{ border-collapse: collapse; width: 100%; table-layout: fixed; word-wrap: break-word; }}
    table.folio-table th, table.folio-table td {{ border: 1px solid #d5d3cc; padding: 4px 6px; text-align: left; vertical-align: top; }}
    table.folio-table th {{ background: #f2f1ec; font-weight: 700; }}
    </style></head><body><h1>{safe_title}</h1>{note_html}{table_html}</body></html>"""


def _df_to_sql(df, table_name: str) -> str:
    safe_tbl = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name) or "records"
    cols = []
    for c in df.columns:
        safe_c = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(c)) or "col"
        cols.append(safe_c)
    lines = [f"CREATE TABLE IF NOT EXISTS {safe_tbl} ("]
    lines.append(",\n".join(f"  {c} TEXT" for c in cols))
    lines.append(");\n")
    for _, row in df.iterrows():
        vals = []
        for v in row:
            if v is None or (isinstance(v, float) and v != v):
                vals.append("NULL")
            else:
                s = str(v).replace("'", "''")
                vals.append(f"'{s}'")
        lines.append(f"INSERT INTO {safe_tbl} ({', '.join(cols)}) VALUES ({', '.join(vals)});")
    return "\n".join(lines) + "\n"


def _df_to_markdown(df) -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
    for _, row in df.iterrows():
        vals = [str("" if (v is None or (isinstance(v, float) and v != v)) else v).replace("|", "\\|").replace("\n", " ") for v in row]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines) + "\n"


def _convert_image(
    src: Path,
    dst: Path,
    target_ext: str,
    quality: int = 88,
    max_width: Optional[int] = None,
    max_height: Optional[int] = None,
    strip_exif: bool = True,
) -> Dict[str, Any]:
    src_ext = detect_extension(src.name)
    t_ext = target_ext.lower().lstrip(".")
    if t_ext == "jpeg":
        t_ext = "jpg"

    # SVG -> raster / PDF (sanitized + unsafe=False prevents XXE/LFI/SSRF)
    if src_ext == "svg":
        import cairosvg
        svg_bytes = sanitize_svg_bytes(src.read_bytes())
        out_w = max(16, min(4096, int(max_width))) if max_width else 1600
        if t_ext == "pdf":
            cairosvg.svg2pdf(bytestring=svg_bytes, write_to=str(dst), unsafe=False)
            return {"engine": "cairosvg"}
        png_bytes = cairosvg.svg2png(bytestring=svg_bytes, output_width=out_w, unsafe=False)
        with Image.open(io.BytesIO(png_bytes)) as im:
            return _save_pil_image(im, dst, t_ext, quality, max_width, max_height, strip_exif)

    # Try Pillow first (handles PNG, JPG, WEBP, AVIF, HEIC, GIF, TIFF, BMP, ICO, TGA, PPM, JP2)
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            return _save_pil_image(im, dst, t_ext, quality, max_width, max_height, strip_exif)
    except Exception:
        # Block dangerous ImageMagick input coders (no Ghostscript/delegate/scripted reads)
        if src_ext in ("eps", "ps", "mvg", "msl", "svg", "pdf", "xps", "txt"):
            raise ValueError(f"Reading .{src_ext} via ImageMagick fallback is disabled for security.")
        mag = find_magick_bin()
        if not mag:
            raise
        cmd = [
            mag,
            "-limit", "thread", "2",
            "-limit", "time", "45",
            "-limit", "memory", "256MiB",
            "-limit", "map", "512MiB",
            "-limit", "disk", "512MiB",
            str(src),
        ]
        if strip_exif:
            cmd.append("-strip")
        if max_width or max_height:
            w_s = str(max(16, min(8192, int(max_width)))) if max_width else ""
            h_s = str(max(16, min(8192, int(max_height)))) if max_height else ""
            cmd.extend(["-resize", f"{w_s}x{h_s}>"])
        if t_ext in ("jpg", "webp", "avif"):
            cmd.extend(["-quality", str(max(1, min(100, int(quality))))])
        cmd.append(str(dst))
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=min(60, SUBPROCESS_TIMEOUT_SECONDS),
            env=safe_subprocess_env(),
        )
        if proc.returncode != 0 or not dst.exists():
            raise RuntimeError(f"Image conversion failed: {(proc.stderr or proc.stdout)[:240]}")
        return {"engine": "imagemagick"}


def _save_pil_image(
    im: Image.Image,
    dst: Path,
    t_ext: str,
    quality: int,
    max_width: Optional[int],
    max_height: Optional[int],
    strip_exif: bool,
) -> Dict[str, Any]:
    if max_width or max_height:
        mw = int(max_width) if max_width else im.width
        mh = int(max_height) if max_height else im.height
        im.thumbnail((mw, mh), Image.Resampling.LANCZOS)

    if t_ext in ("jpg", "bmp", "eps"):
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            rgba = im.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        else:
            im = im.convert("RGB")
    elif t_ext == "ico":
        im = im.convert("RGBA")
        sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        im.save(dst, format="ICO", sizes=[s for s in sizes if s[0] <= max(im.width, 256)])
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "icns":
        im = im.convert("RGBA")
        im.save(dst, format="ICNS")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "pdf":
        rgb = im.convert("RGB")
        rgb.save(dst, format="PDF", resolution=150.0)
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "xbm":
        im.convert("1").save(dst, format="XBM")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "pbm":
        im.convert("1").save(dst, format="PPM")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "pgm":
        im.convert("L").save(dst, format="PPM")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext in ("ppm", "pnm"):
        im.convert("RGB").save(dst, format="PPM")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "pcx":
        im.convert("RGB").save(dst, format="PCX")
        return {"engine": "pillow", "width": im.width, "height": im.height}
    elif t_ext == "apng":
        im.save(dst, format="PNG", save_all=True)
        return {"engine": "pillow", "width": im.width, "height": im.height}

    fmt_map = {
        "jpg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF",
        "heic": "HEIF", "heif": "HEIF", "gif": "GIF", "tiff": "TIFF",
        "tif": "TIFF", "bmp": "BMP", "tga": "TGA", "jp2": "JPEG2000",
        "j2k": "JPEG2000", "dds": "DDS", "sgi": "SGI",
    }
    if t_ext not in fmt_map:
        # Let ImageMagick handle specialized formats (CUR, HDR, PSD, WBMP, XPM, EPS, PS, etc.)
        raise ValueError(f"Delegate .{t_ext} to ImageMagick")
    pil_fmt = fmt_map[t_ext]
    if pil_fmt == "JPEG2000" and im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGB")
    kwargs: Dict[str, Any] = {}
    if pil_fmt in ("JPEG", "WEBP", "AVIF", "HEIF"):
        kwargs["quality"] = max(1, min(100, int(quality)))
    if pil_fmt == "JPEG":
        kwargs["optimize"] = True
    if not strip_exif and "exif" in im.info:
        kwargs["exif"] = im.info["exif"]
    im.save(dst, format=pil_fmt, **kwargs)
    return {"engine": "pillow", "width": im.width, "height": im.height}


def _convert_font(src: Path, dst: Path, target_ext: str) -> Dict[str, Any]:
    """Convert TTF / OTF / WOFF / WOFF2 using fontTools + brotli."""
    from fontTools.ttLib import TTFont

    t_ext = target_ext.lower().lstrip(".")
    font = TTFont(str(src))
    if t_ext == "woff2":
        font.flavor = "woff2"
    elif t_ext == "woff":
        font.flavor = "woff"
    elif t_ext in ("ttf", "otf"):
        font.flavor = None
        if t_ext == "ttf" and "CFF " in font:
            raise ValueError("Direct CFF (OTF) outline conversion to TTF is not supported; convert to WOFF2/WOFF instead.")
        if t_ext == "otf" and "glyf" in font:
            raise ValueError("Direct TrueType (TTF) outline conversion to OTF is not supported; convert to WOFF2/WOFF instead.")
    else:
        raise ValueError(f"Unsupported font target: .{t_ext}")
    font.save(str(dst))
    font.close()
    return {"engine": "fonttools", "format": t_ext}


def _convert_media(
    src: Path,
    dst: Path,
    target_ext: str,
    options: Dict[str, Any],
) -> Dict[str, Any]:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg is not installed on this server.")
    t_ext = target_ext.lower().lstrip(".")
    safe_opts = validate_media_options(options or {})
    # ALAC lives inside an .m4a container
    actual_dst = dst.with_suffix(".m4a") if t_ext == "alac" else dst
    # -nostdin -protocol_whitelist file,pipe prevents HLS/playlist SSRF & local file read tricks
    cmd = ["ffmpeg", "-nostdin", "-y", "-protocol_whitelist", "file,pipe", "-max_alloc", "536870912", "-i", str(src)]

    # Optional trim (validated)
    if safe_opts.get("start_time"):
        cmd.extend(["-ss", safe_opts["start_time"]])
    if safe_opts.get("end_time"):
        cmd.extend(["-to", safe_opts["end_time"]])

    audio_targets = (
        "mp3", "wav", "flac", "m4a", "aac", "alac", "ogg", "opus",
        "wma", "aiff", "ac3", "eac3", "mp2", "au", "caf", "mka", "voc",
    )

    if t_ext in ("png", "jpg"):
        cmd.extend(["-frames:v", "1", "-q:v", "2", str(actual_dst)])
    elif t_ext == "gif":
        fps = safe_opts["fps"]
        width = min(1280, safe_opts["max_width"] or 480)
        vf = f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        cmd.extend(["-vf", vf, "-loop", "0", str(actual_dst)])
    elif t_ext == "webp":
        fps = safe_opts["fps"]
        width = min(1280, safe_opts["max_width"] or 480)
        cmd.extend(["-vf", f"fps={fps},scale={width}:-1:flags=lanczos", "-c:v", "libwebp_anim", "-loop", "0", "-q:v", "70", "-an", str(actual_dst)])
    elif t_ext == "apng":
        fps = min(15, safe_opts["fps"])
        width = min(960, safe_opts["max_width"] or 480)
        cmd.extend(["-vf", f"fps={fps},scale={width}:-1:flags=lanczos", "-f", "apng", "-plays", "0", "-an", str(actual_dst)])
    elif t_ext in audio_targets:
        cmd.append("-vn")
        br = safe_opts["audio_bitrate"]
        sr = safe_opts.get("sample_rate")
        if sr:
            cmd.extend(["-ar", str(sr)])
        if t_ext == "mp3":
            cmd.extend(["-codec:a", "libmp3lame", "-b:a", br])
        elif t_ext in ("m4a", "aac"):
            cmd.extend(["-codec:a", "aac", "-b:a", br])
        elif t_ext == "alac":
            cmd.extend(["-codec:a", "alac"])
        elif t_ext == "ogg":
            cmd.extend(["-codec:a", "libvorbis", "-b:a", br])
        elif t_ext == "opus":
            cmd.extend(["-codec:a", "libopus", "-b:a", br])
        elif t_ext == "flac":
            cmd.extend(["-codec:a", "flac"])
        elif t_ext == "wma":
            cmd.extend(["-codec:a", "wmav2", "-b:a", br])
        elif t_ext == "ac3":
            cmd.extend(["-codec:a", "ac3", "-b:a", br])
        elif t_ext == "eac3":
            cmd.extend(["-codec:a", "eac3", "-b:a", br])
        elif t_ext == "mp2":
            cmd.extend(["-codec:a", "mp2", "-b:a", br])
        elif t_ext == "mka":
            cmd.extend(["-codec:a", "libopus", "-b:a", br])
        cmd.append(str(actual_dst))
    else:
        crf = str(safe_opts["crf"])
        scale_w = safe_opts.get("max_width")
        if scale_w:
            cmd.extend(["-vf", f"scale={int(scale_w)}:-2"])
        if t_ext in ("mp4", "m4v"):
            cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", crf, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"])
        elif t_ext == "webm":
            cmd.extend(["-c:v", "libvpx-vp9", "-crf", str(min(40, int(crf) + 6)), "-b:v", "0", "-c:a", "libopus"])
        elif t_ext == "ogv":
            cmd.extend(["-c:v", "libtheora", "-q:v", "6", "-c:a", "libvorbis", "-q:a", "4"])
        elif t_ext == "wmv":
            cmd.extend(["-c:v", "wmv2", "-q:v", "5", "-c:a", "wmav2", "-b:a", "128k"])
        elif t_ext == "mpg":
            cmd.extend(["-c:v", "mpeg2video", "-q:v", "5", "-c:a", "mp2", "-b:a", "192k"])
        elif t_ext == "3gp":
            cmd.extend(["-c:v", "mpeg4", "-q:v", "6", "-c:a", "aac", "-ar", "44100", "-ac", "1", "-b:a", "64k"])
        elif t_ext == "flv":
            cmd.extend(["-c:v", "flv", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k"])
        elif t_ext == "ts":
            cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", crf, "-c:a", "aac", "-f", "mpegts"])
        elif t_ext == "vob":
            cmd.extend(["-target", "ntsc-dvd"])
        elif t_ext == "mxf":
            # Broadcast MXF muxer requires 48 kHz PCM audio and standard frame rate
            cmd.extend(["-c:v", "mpeg2video", "-pix_fmt", "yuv420p", "-r", "25", "-q:v", "4", "-c:a", "pcm_s16le", "-ar", "48000"])
        cmd.append(str(actual_dst))

    proc = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env=safe_subprocess_env(),
    )
    if proc.returncode != 0 or not actual_dst.exists():
        raise RuntimeError(f"FFmpeg conversion failed: {(proc.stderr or '')[-260:]}")
    if actual_dst != dst:
        shutil.move(str(actual_dst), str(dst))
    return {"engine": "ffmpeg"}


def _extract_archive_to_dir(src: Path, extract_dir: Path) -> int:
    extract_dir.mkdir(parents=True, exist_ok=True)
    ext = detect_extension(src.name)
    src_size = max(1, src.stat().st_size)
    max_total = MAX_ARCHIVE_UNCOMPRESSED_BYTES

    def _check_extracted_limits(root: Path) -> int:
        count = 0
        total = 0
        for p in list(root.rglob("*")):
            if p.is_symlink():
                p.unlink(missing_ok=True)
                continue
            if p.is_file():
                count += 1
                total += p.stat().st_size
                if count > MAX_ARCHIVE_FILES:
                    raise ValueError(f"Archive exceeds maximum allowed file count ({MAX_ARCHIVE_FILES}).")
                if total > max_total:
                    raise ValueError(f"Archive uncompressed size exceeds {max_total // (1024 * 1024)} MB safety limit.")
        return count

    if ext == "zip" and zipfile.is_zipfile(src):
        with zipfile.ZipFile(src, "r") as zf:
            total_uncompressed = 0
            count = 0
            for member in zf.infolist():
                # Skip symlinks (Unix mode 0o120000) and directories
                if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                    continue
                if member.is_dir():
                    continue
                target = (extract_dir / member.filename).resolve()
                if not is_safe_subpath(extract_dir, target):
                    continue
                count += 1
                if count > MAX_ARCHIVE_FILES:
                    raise ValueError(f"Archive exceeds maximum allowed file count ({MAX_ARCHIVE_FILES}).")
                total_uncompressed += member.file_size
                if total_uncompressed > max_total:
                    raise ValueError(f"Archive uncompressed size exceeds {max_total // (1024 * 1024)} MB safety limit.")
                if member.compress_size > 0 and (member.file_size / member.compress_size) > MAX_ARCHIVE_RATIO and member.file_size > 10 * 1024 * 1024:
                    raise ValueError("Archive rejected: suspicious compression ratio (possible zip bomb).")
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with zf.open(member, "r") as fin, open(target, "wb") as fout:
                    while True:
                        buf = fin.read(65536)
                        if not buf:
                            break
                        written += len(buf)
                        if written > max_total:
                            raise ValueError("Archive extraction exceeded size safety limit.")
                        fout.write(buf)
    elif ext in ("tar", "gz", "tgz", "tar.gz", "bz2", "tbz2", "tar.bz2", "xz", "txz", "tar.xz"):
        try:
            with tarfile.open(src, "r:*") as tf:
                count = 0
                total_uncompressed = 0
                for member in tf.getmembers():
                    # Reject symlinks, hardlinks, FIFOs, and device nodes
                    if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                        continue
                    target = (extract_dir / member.name).resolve()
                    if not is_safe_subpath(extract_dir, target):
                        continue
                    if member.isfile():
                        count += 1
                        total_uncompressed += max(0, member.size)
                        if count > MAX_ARCHIVE_FILES:
                            raise ValueError(f"Archive exceeds maximum allowed file count ({MAX_ARCHIVE_FILES}).")
                        if total_uncompressed > max_total:
                            raise ValueError(f"Archive uncompressed size exceeds {max_total // (1024 * 1024)} MB safety limit.")
                    tf.extract(member, extract_dir, filter="data")
        except tarfile.ReadError:
            import bz2, gzip, lzma
            safe_stem = Path(src.stem or "output").name
            out_file = extract_dir / safe_stem
            opener = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}.get(ext)
            if not opener:
                raise
            cap = min(max_total, max(src_size * int(MAX_ARCHIVE_RATIO), 64 * 1024 * 1024))
            written = 0
            with opener(src, "rb") as fin, open(out_file, "wb") as fout:
                while True:
                    buf = fin.read(65536)
                    if not buf:
                        break
                    written += len(buf)
                    if written > cap:
                        raise ValueError("Compressed stream exceeded safety size limit (possible decompression bomb).")
                    fout.write(buf)
    elif ext == "7z":
        if shutil.which("7z"):
            subprocess.run(
                ["7z", "x", "-y", "-snl-", f"-o{extract_dir}", "--", str(src)],
                check=True, capture_output=True,
                timeout=SUBPROCESS_TIMEOUT_SECONDS,
                env=safe_subprocess_env(),
            )
        else:
            import py7zr
            with py7zr.SevenZipFile(src, mode="r") as sz:
                total_uncompressed = sum(f.uncompressed for f in sz.list())
                if total_uncompressed > max_total:
                    raise ValueError(f"Archive uncompressed size exceeds {max_total // (1024 * 1024)} MB safety limit.")
                sz.extractall(path=extract_dir)
    elif shutil.which("7z"):
        subprocess.run(
            ["7z", "x", "-y", "-snl-", f"-o{extract_dir}", "--", str(src)],
            check=True, capture_output=True,
            timeout=SUBPROCESS_TIMEOUT_SECONDS,
            env=safe_subprocess_env(),
        )
    else:
        raise ValueError(f"Unsupported archive format: .{ext}")
    return _check_extracted_limits(extract_dir)


def pack_directory_to_archive(src_dir: Path, dst: Path, target_ext: str) -> Dict[str, Any]:
    t = target_ext.lower().lstrip(".")
    files = [p for p in src_dir.rglob("*") if p.is_file() and not p.is_symlink() and is_safe_subpath(src_dir, p)]
    if t in ("zip", "extract"):
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, arcname=f.relative_to(src_dir))
    elif t in ("tar", "tar.gz", "tgz", "tar.bz2", "tar.xz"):
        mode_map = {"tar": "w", "tar.gz": "w:gz", "tgz": "w:gz", "tar.bz2": "w:bz2", "tar.xz": "w:xz"}
        with tarfile.open(dst, mode_map[t]) as tf:
            for f in files:
                tf.add(f, arcname=str(f.relative_to(src_dir)), recursive=False)
    elif t == "7z":
        try:
            import py7zr
            with py7zr.SevenZipFile(dst, "w") as sz:
                for f in files:
                    sz.write(f, arcname=str(f.relative_to(src_dir)))
        except Exception:
            if shutil.which("7z"):
                subprocess.run(
                    ["7z", "a", "-y", "--", str(dst), "."],
                    cwd=str(src_dir), check=True, capture_output=True,
                    timeout=SUBPROCESS_TIMEOUT_SECONDS,
                    env=safe_subprocess_env(),
                )
            else:
                raise
    else:
        raise ValueError(f"Unsupported target archive format: .{t}")
    return {"files_packed": len(files), "format": t}


def convert_universal(
    src: Path,
    target_ext: str,
    work_dir: Path,
    options: Optional[Dict[str, Any]] = None,
) -> tuple[Path, str, Dict[str, Any]]:
    """
    Universal converter entry point.
    Returns (output_path, suggested_download_name, details_dict).
    """
    opts = options or {}
    src_ext = detect_extension(src.name)
    src_cat = get_category(src_ext)
    t_ext = target_ext.lower().lstrip(".")
    stem = src.stem
    if src.name.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
        for suf in (".tar.gz", ".tar.bz2", ".tar.xz"):
            if src.name.lower().endswith(suf):
                stem = src.name[: -len(suf)]
                break

    # 1. Packing ANY file into an archive
    if t_ext in ("zip", "tar", "tar.gz", "tar.bz2", "tar.xz", "7z") and src_cat != "archive":
        stage = work_dir / "pack"
        stage.mkdir(exist_ok=True)
        shutil.copy2(src, stage / src.name)
        dst = work_dir / f"{stem}.{t_ext}"
        info = pack_directory_to_archive(stage, dst, t_ext)
        return dst, f"{stem}.{t_ext}", info

    # 2. Archive <-> Archive or Extract
    if src_cat == "archive":
        extract_dir = work_dir / "extracted"
        n_files = _extract_archive_to_dir(src, extract_dir)
        out_ext = "zip" if t_ext == "extract" else t_ext
        dst = work_dir / f"{stem}{'_extracted' if t_ext == 'extract' else ''}.{out_ext}"
        info = pack_directory_to_archive(extract_dir, dst, out_ext)
        info["extracted_files"] = n_files
        return dst, dst.name, info

    # 3. Target is PDF (works for almost EVERYTHING!)
    if t_ext == "pdf":
        dst = work_dir / f"{stem}.pdf"
        info = convert_file_to_pdf(src, dst, work_dir)
        return dst, f"{stem}.pdf", info

    # 4. Source is PDF -> other formats
    if src_cat == "pdf":
        if t_ext == "docx":
            dst = work_dir / f"{stem}.docx"
            try:
                from pdf2docx import Converter
                cv = Converter(str(src))
                cv.convert(str(dst))
                cv.close()
                if dst.exists() and dst.stat().st_size > 0:
                    return dst, f"{stem}.docx", {"engine": "pdf2docx"}
            except Exception:
                pass
            # Fallback via extracted markdown -> docx with pandoc
            from .pdf_ops import pdf_to_markdown
            md_p = work_dir / f"{stem}.md"
            md_p.write_text(pdf_to_markdown(src), encoding="utf-8")
            if _run_pandoc(md_p, dst):
                return dst, f"{stem}.docx", {"engine": "pandoc"}
            raise RuntimeError("Could not convert PDF to DOCX.")

        if t_ext in ("png", "jpg", "jpeg", "webp", "tiff", "svg"):
            from .pdf_ops import pdf_to_images_zip
            dpi = int(opts.get("dpi", 180))
            quality = int(opts.get("quality", 90))
            is_single_hint = False
            with fitz.open(str(src)) as d:
                is_single_hint = d.page_count == 1 and t_ext != "svg"
            out_ext = "tiff" if t_ext == "tiff" else (t_ext if is_single_hint else "zip")
            dst = work_dir / f"{stem}_pages.{out_ext}"
            info = pdf_to_images_zip(src, dst, fmt=t_ext, dpi=dpi, quality=quality)
            return dst, dst.name, info

        if t_ext == "cbz":
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}.cbz"
            info = pdf_to_images_zip(src, dst, fmt="png", dpi=int(opts.get("dpi", 150)))
            return dst, dst.name, info

        if t_ext in ("txt", "md", "html", "epub", "fb2", "odt", "rtf", "rst", "tex", "adoc", "org", "typ", "pptx"):
            from .pdf_ops import pdf_to_markdown
            if t_ext == "txt":
                with fitz.open(str(src)) as d:
                    txt = "\n\n".join(pg.get_text("text") or "" for pg in d)
                dst = work_dir / f"{stem}.txt"
                dst.write_text(txt, encoding="utf-8")
                return dst, dst.name, {"engine": "pymupdf", "chars": len(txt)}
            md_text = pdf_to_markdown(src)
            if t_ext == "md":
                dst = work_dir / f"{stem}.md"
                dst.write_text(md_text, encoding="utf-8")
                return dst, dst.name, {"engine": "pymupdf"}
            md_p = work_dir / f"{stem}.md"
            md_p.write_text(md_text, encoding="utf-8")
            dst = work_dir / f"{stem}.{t_ext}"
            if _run_pandoc(md_p, dst):
                return dst, dst.name, {"engine": "pymupdf+pandoc"}
            if t_ext in ("odt", "rtf") and find_libreoffice_bin():
                out = _run_libreoffice(md_p, t_ext, work_dir)
                return out, f"{stem}.{t_ext}", {"engine": "libreoffice"}
            if t_ext == "html":
                import markdown as md_lib
                html = f"<!doctype html><html><head><meta charset='utf-8'></head><body>{md_lib.markdown(md_text, extensions=['tables','fenced_code'])}</body></html>"
                dst.write_text(html, encoding="utf-8")
                return dst, dst.name, {"engine": "markdown"}
            raise RuntimeError(f"Conversion from PDF to .{t_ext} failed.")

        if t_ext in ("xlsx", "csv", "json"):
            from .pdf_ops import extract_tables
            dst = work_dir / f"{stem}_tables.{t_ext}"
            try:
                info = extract_tables(src, dst, fmt=t_ext)
                return dst, dst.name, info
            except ValueError:
                if t_ext == "json":
                    with fitz.open(str(src)) as d:
                        payload = [{"page": i + 1, "text": pg.get_text("text")} for i, pg in enumerate(d)]
                    dst = work_dir / f"{stem}.json"
                    dst.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                    return dst, dst.name, {"engine": "pymupdf-text"}
                raise

    # 5. Image -> Image or OCR
    if src_cat == "image":
        if t_ext in ("txt", "docx"):
            from .pdf_ops import ocr_pdf
            txt_dst = work_dir / f"{stem}.txt"
            info = ocr_pdf(src, txt_dst, work_dir, lang=opts.get("lang", "eng"), output_mode="txt")
            if t_ext == "txt":
                return txt_dst, txt_dst.name, info
            dst = work_dir / f"{stem}.docx"
            if _run_pandoc(txt_dst, dst):
                return dst, dst.name, {"engine": "tesseract+pandoc"}
            from docx import Document
            doc = Document()
            doc.add_paragraph(txt_dst.read_text(encoding="utf-8"))
            doc.save(str(dst))
            return dst, dst.name, {"engine": "tesseract+python-docx"}
        dst = work_dir / f"{stem}.{t_ext}"
        info = _convert_image(
            src, dst, t_ext,
            quality=int(opts.get("quality", 88)),
            max_width=opts.get("max_width") or None,
            max_height=opts.get("max_height") or None,
            strip_exif=bool(opts.get("strip_exif", True)),
        )
        return dst, dst.name, info

    # 6. Audio & Video (FFmpeg)
    if src_cat in ("audio", "video"):
        out_name = f"{stem}_alac.m4a" if t_ext == "alac" else f"{stem}.{t_ext}"
        dst = work_dir / out_name
        info = _convert_media(src, dst, t_ext, opts)
        return dst, out_name, info

    # 6b. Webfonts (fontTools + brotli)
    if src_cat == "font":
        dst = work_dir / f"{stem}.{t_ext}"
        info = _convert_font(src, dst, t_ext)
        return dst, dst.name, info

    # 6c. Subtitles (SRT / VTT / ASS / SSA / LRC / SBV / SUB / TXT)
    if src_cat == "subtitle":
        dst = work_dir / f"{stem}.{t_ext}"
        if t_ext in ("srt", "vtt", "ass", "ssa", "lrc") and shutil.which("ffmpeg"):
            proc = subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-protocol_whitelist", "file,pipe", "-i", str(src), str(dst)],
                capture_output=True, text=True, timeout=min(60, SUBPROCESS_TIMEOUT_SECONDS),
                env=safe_subprocess_env(),
            )
            if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                return dst, dst.name, {"engine": "ffmpeg"}
        raw = src.read_text(encoding="utf-8-sig", errors="replace")
        import re as _re
        if t_ext == "vtt":
            body = _re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", raw)
            if not body.lstrip().startswith("WEBVTT"):
                body = "WEBVTT\n\n" + body
            dst.write_text(body, encoding="utf-8")
        elif t_ext == "srt":
            lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("WEBVTT")]
            body = _re.sub(r"(\d{2}:\d{2}:\d{2})\.(\d{3})", r"\1,\2", "\n".join(lines))
            dst.write_text(body, encoding="utf-8")
        elif t_ext == "txt":
            cleaned = [
                ln.strip() for ln in raw.splitlines()
                if ln.strip() and not ln.strip().isdigit()
                and "-->" not in ln
                and not ln.strip().startswith(("WEBVTT", "[", "Dialogue:", "Format:", "Style:", "ScriptType:"))
            ]
            dst.write_text("\n".join(cleaned) + "\n", encoding="utf-8")
        else:
            raise RuntimeError(f"Subtitle conversion from .{src_ext} to .{t_ext} failed.")
        return dst, dst.name, {"engine": "subtitle"}

    # 7. Spreadsheets & Structured Data <-> Spreadsheets / Data / Docs
    if src_cat in ("spreadsheet", "data"):
        if t_ext in ("csv", "tsv", "json", "jsonl", "yaml", "yml", "toml", "ini", "xml", "xlsx", "ods", "html", "md", "sql", "txt"):
            df = _load_dataframe(src, src_ext)
            dst = work_dir / f"{stem}.{t_ext}"
            if t_ext == "csv":
                df.to_csv(dst, index=False)
            elif t_ext == "tsv":
                df.to_csv(dst, sep="\t", index=False)
            elif t_ext == "json":
                df.to_json(dst, orient="records", indent=2, force_ascii=False)
            elif t_ext == "jsonl":
                df.to_json(dst, orient="records", lines=True, force_ascii=False)
            elif t_ext in ("yaml", "yml"):
                import yaml
                clean_rows = json.loads(df.to_json(orient="records", force_ascii=False))
                dst.write_text(yaml.safe_dump(clean_rows, sort_keys=False, allow_unicode=True), encoding="utf-8")
            elif t_ext == "toml":
                import tomli_w
                clean_rows = json.loads(df.to_json(orient="records", force_ascii=False))
                dst.write_bytes(tomli_w.dumps({"records": clean_rows}).encode("utf-8"))
            elif t_ext == "ini":
                import configparser
                cp = configparser.ConfigParser(interpolation=None)
                clean_rows = json.loads(df.to_json(orient="records", force_ascii=False))
                for idx, row in enumerate(clean_rows[:2000], 1):
                    sec = f"record_{idx}"
                    cp.add_section(sec)
                    for k, v in row.items():
                        cp.set(sec, str(k), "" if v is None else str(v).replace("\n", " "))
                with open(dst, "w", encoding="utf-8") as fh:
                    cp.write(fh)
            elif t_ext == "xml":
                xml_df = _sanitize_df_for_excel(df)
                xml_df.columns = [_sanitize_col_xml(c, i) for i, c in enumerate(xml_df.columns)]
                xml_df.to_xml(dst, index=False)
            elif t_ext == "xlsx":
                _sanitize_df_for_excel(df).to_excel(dst, index=False)
            elif t_ext == "ods":
                _sanitize_df_for_excel(df).to_excel(dst, index=False, engine="odf")
            elif t_ext == "html":
                dst.write_text(_dataframe_to_styled_html(df, stem), encoding="utf-8")
            elif t_ext == "md":
                dst.write_text(_df_to_markdown(df), encoding="utf-8")
            elif t_ext == "sql":
                dst.write_text(_df_to_sql(df, stem), encoding="utf-8")
            elif t_ext == "txt":
                dst.write_text(df.to_string(index=False), encoding="utf-8")
            return dst, dst.name, {"engine": "pandas", "rows": len(df), "columns": len(df.columns)}
        if find_libreoffice_bin():
            out = _run_libreoffice(src, t_ext, work_dir)
            return out, f"{stem}.{t_ext}", {"engine": "libreoffice"}

    # 8. Presentations -> Images / CBZ / PPTX / ODP / TXT
    if src_cat == "presentation":
        if t_ext in ("png", "jpg", "jpeg", "webp"):
            tmp_pdf = work_dir / f"{stem}_slides.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}_slides.zip"
            info = pdf_to_images_zip(tmp_pdf, dst, fmt=t_ext, dpi=int(opts.get("dpi", 150)))
            return dst, dst.name, info
        if t_ext == "cbz":
            tmp_pdf = work_dir / f"{stem}_slides.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}.cbz"
            info = pdf_to_images_zip(tmp_pdf, dst, fmt="png", dpi=int(opts.get("dpi", 150)))
            return dst, dst.name, info
        if t_ext == "txt":
            tmp_pdf = work_dir / f"{stem}_slides.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            with fitz.open(str(tmp_pdf)) as d:
                txt = "\n\n".join(f"--- Slide {i+1} ---\n{pg.get_text('text')}" for i, pg in enumerate(d))
            dst = work_dir / f"{stem}.txt"
            dst.write_text(txt, encoding="utf-8")
            return dst, dst.name, {"engine": "libreoffice+pymupdf"}
        out = _run_libreoffice(src, t_ext, work_dir)
        return out, f"{stem}.{t_ext}", {"engine": "libreoffice"}

    # 8b. Ebooks & Comics (EPUB / FB2 / MOBI / AZW3 / CBZ / XPS / OXPS)
    if src_cat == "ebook":
        if t_ext in ("png", "jpg", "jpeg"):
            tmp_pdf = work_dir / f"{stem}.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}_pages.zip"
            info = pdf_to_images_zip(tmp_pdf, dst, fmt=t_ext, dpi=int(opts.get("dpi", 160)))
            return dst, dst.name, info
        if t_ext == "cbz":
            tmp_pdf = work_dir / f"{stem}.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}.cbz"
            info = pdf_to_images_zip(tmp_pdf, dst, fmt="png", dpi=int(opts.get("dpi", 150)))
            return dst, dst.name, info
        dst = work_dir / f"{stem}.{t_ext}"
        if src_ext in ("epub", "fb2") and shutil.which("pandoc") and _run_pandoc(src, dst):
            return dst, dst.name, {"engine": "pandoc"}
        # Fallback via PyMuPDF native open (handles EPUB, FB2, MOBI, CBZ, XPS, OXPS!)
        doc = fitz.open(str(src))
        try:
            if t_ext == "txt":
                txt = "\n\n".join(pg.get_text("text") or "" for pg in doc)
                dst.write_text(txt, encoding="utf-8")
                return dst, dst.name, {"engine": "pymupdf", "chars": len(txt)}
            tmp_pdf = work_dir / f"{stem}_eb.pdf"
            tmp_pdf.write_bytes(doc.convert_to_pdf())
        finally:
            doc.close()
        return convert_universal(tmp_pdf, t_ext, work_dir, opts)

    # 9. Documents, Markup & Notebooks <-> Documents / Ebooks / Slides / Images
    if src_cat in ("document", "text"):
        if src_cat == "text":
            raw_txt = src.read_text(encoding="utf-8-sig", errors="replace")
            dst = work_dir / f"{stem}.{t_ext}"
            if t_ext == "txt":
                dst.write_text(raw_txt, encoding="utf-8")
                return dst, dst.name, {"engine": "text"}
            fenced = f"```{src_ext}\n{raw_txt}\n```\n"
            if t_ext == "md":
                dst.write_text(fenced, encoding="utf-8")
                return dst, dst.name, {"engine": "markdown"}
            if t_ext in ("html", "docx", "epub") and shutil.which("pandoc"):
                md_tmp = work_dir / f"{stem}_code.md"
                md_tmp.write_text(fenced, encoding="utf-8")
                if _run_pandoc(md_tmp, dst):
                    return dst, dst.name, {"engine": "pandoc"}
            if t_ext == "html":
                esc = raw_txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                dst.write_text(f"<!doctype html><html><head><meta charset='utf-8'></head><body><pre>{esc}</pre></body></html>", encoding="utf-8")
                return dst, dst.name, {"engine": "html"}
        if t_ext in ("png", "jpg", "jpeg"):
            tmp_pdf = work_dir / f"{stem}.pdf"
            convert_file_to_pdf(src, tmp_pdf, work_dir)
            from .pdf_ops import pdf_to_images_zip
            dst = work_dir / f"{stem}_pages.zip"
            info = pdf_to_images_zip(tmp_pdf, dst, fmt=t_ext, dpi=int(opts.get("dpi", 160)))
            return dst, dst.name, info
        dst = work_dir / f"{stem}.{t_ext}"
        pandoc_inputs = (
            "md", "markdown", "html", "htm", "rst", "tex", "latex", "org",
            "adoc", "asciidoc", "mediawiki", "textile", "docbook", "ipynb",
            "typ", "opml", "man", "bib", "bibtex", "docx", "odt", "rtf", "txt",
        )
        if shutil.which("pandoc") and src_ext in pandoc_inputs:
            if _run_pandoc(src, dst):
                return dst, dst.name, {"engine": "pandoc"}
        if find_libreoffice_bin():
            out = _run_libreoffice(src, t_ext, work_dir)
            return out, f"{stem}.{t_ext}", {"engine": "libreoffice"}

    raise ValueError(f"Conversion from .{src_ext} to .{t_ext} is not currently supported.")

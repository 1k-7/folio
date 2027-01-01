"""
Core PDF processing engine for Folio.
Uses PyMuPDF (fitz), pikepdf, pypdf, Ghostscript, qpdf, Tesseract, and Pillow.
Every operation runs cleanly on disk in an isolated temp workspace.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageChops, ImageOps

Image.MAX_IMAGE_PIXELS = 40_000_000

from .config import CACHE_DIR, SUBPROCESS_TIMEOUT_SECONDS
from .engines import detect_extension, find_libreoffice_bin, get_category, get_tesseract_langs
from .security import (
    MAX_COMPARE_PAGES,
    MAX_OCR_PAGES,
    MAX_PDF_IMAGE_PAGES,
    safe_subprocess_env,
    sanitize_html_for_render,
    sanitize_svg_bytes,
    validate_safe_regex,
    validate_tesseract_lang,
    write_safe_lo_profile,
)

PAGE_SIZES_PT: Dict[str, Tuple[float, float]] = {
    "a3": (841.89, 1190.55),
    "a4": (595.28, 841.89),
    "a5": (419.53, 595.28),
    "letter": (612.0, 792.0),
    "legal": (612.0, 1008.0),
    "tabloid": (792.0, 1224.0),
    "b5": (498.9, 708.66),
}

REDACTION_PATTERNS: Dict[str, str] = {
    "email": r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
    "phone": r"(?:\+?\d{1,3}[\s\-.]?)?(?:\(?\d{2,4}\)?[\s\-.]?)?\d{3,4}[\s\-.]?\d{4}",
    "ssn": r"\b\d{3}-\d{2}-\d{4}\b",
    "credit_card": r"\b(?:\d{4}[\s\-]?){3}\d{4}\b",
    "url": r"https?://[^\s<>\"']+",
    "ipv4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    "date": r"\b\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}\b",
}


def hex_to_rgb01(color_hex: str, default: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Tuple[float, float, float]:
    h = (color_hex or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return default
    try:
        return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    except Exception:
        return default


def parse_page_ranges(spec: str, total_pages: int) -> List[int]:
    """Parse '1-3, 5, 8-end' into sorted unique 0-based page indices."""
    if not spec or not spec.strip():
        return list(range(total_pages))
    result: List[int] = []
    seen = set()
    tokens = re.split(r"[,;\s]+", spec.strip())
    for tok in tokens:
        if not tok:
            continue
        if "-" in tok:
            parts = tok.split("-", 1)
            start_s = parts[0].strip().lower()
            end_s = parts[1].strip().lower()
            start = 1 if start_s in ("", "start") else int(start_s)
            end = total_pages if end_s in ("", "end", "last") else int(end_s)
            if start > end:
                start, end = end, start
            for p in range(max(1, start), min(total_pages, end) + 1):
                idx = p - 1
                if idx not in seen:
                    seen.add(idx)
                    result.append(idx)
        else:
            p = total_pages if tok.lower() in ("end", "last") else int(tok)
            if 1 <= p <= total_pages:
                idx = p - 1
                if idx not in seen:
                    seen.add(idx)
                    result.append(idx)
    return result


def parse_split_groups(spec: str, total_pages: int) -> List[List[int]]:
    """Parse '1-3, 4-5, 6-end' into ordered groups of 0-based page indices."""
    groups: List[List[int]] = []
    for part in re.split(r"[,;]+", (spec or "").strip()):
        part = part.strip()
        if not part:
            continue
        g = parse_page_ranges(part, total_pages)
        if g:
            groups.append(g)
    return groups


def open_pdf(path: Path, password: Optional[str] = None) -> fitz.Document:
    doc = fitz.open(str(path))
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise PermissionError("This PDF is password-protected. Provide the correct password.")
    return doc


def render_page_png(
    file_path: Path,
    file_id: str,
    page_index: int,
    width: int = 360,
    password: Optional[str] = None,
    rotation_override: int = 0,
) -> Path:
    """Render any PDF or convertible document/image page to a cached PNG."""
    width = max(80, min(2200, int(width)))
    cache_dir = CACHE_DIR / file_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"p{page_index}_w{width}_r{rotation_override % 360}.png"
    if cached.exists():
        return cached

    ext = detect_extension(file_path.name)
    cat = get_category(ext)

    if cat == "image":
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        if ext == "svg":
            try:
                import cairosvg
                svg_bytes = sanitize_svg_bytes(file_path.read_bytes())
                cairosvg.svg2png(bytestring=svg_bytes, write_to=str(cached), output_width=width, unsafe=False)
                return cached
            except Exception:
                pass
        with Image.open(file_path) as img:
            img = ImageOps.exif_transpose(img)
            if rotation_override:
                img = img.rotate(-rotation_override, expand=True)
            ratio = width / max(1, img.width)
            nh = max(1, int(img.height * ratio))
            img = img.convert("RGBA").resize((width, nh), Image.Resampling.LANCZOS)
            img.save(cached, "PNG")
        return cached

    if cat != "pdf":
        # Check cached PDF proxy for office/markdown/html/txt
        proxy_pdf = cache_dir / "_preview.pdf"
        if not proxy_pdf.exists():
            from .convert_ops import convert_file_to_pdf
            convert_file_to_pdf(file_path, proxy_pdf)
        file_path = proxy_pdf

    doc = open_pdf(file_path, password)
    try:
        if page_index < 0 or page_index >= doc.page_count:
            raise IndexError(f"Page {page_index + 1} out of range (1..{doc.page_count})")
        page = doc[page_index]
        zoom = width / max(1.0, page.rect.width)
        zoom = min(zoom, 4.0)
        mat = fitz.Matrix(zoom, zoom).prerotate(rotation_override % 360)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        pix.save(str(cached))
        return cached
    finally:
        doc.close()


def _ensure_pdf_input(path: Path, work_dir: Path, password: Optional[str] = None) -> Path:
    ext = detect_extension(path.name)
    if ext == "pdf":
        return path
    from .convert_ops import convert_file_to_pdf
    out = work_dir / f"{path.stem}_{abs(hash(str(path))) % 99999}.pdf"
    convert_file_to_pdf(path, out)
    return out


# ─── 1. MERGE PDF (Supports PDFs + Images + Office + Text/MD/HTML!) ──────────
def merge_pdfs(
    inputs: List[Tuple[Path, str, Optional[str]]],
    output_path: Path,
    work_dir: Path,
    add_bookmarks: bool = True,
    normalize_size: str = "",
) -> Dict[str, Any]:
    out = fitz.open()
    toc: List[list] = []
    cur_page = 1
    try:
        for path, orig_name, pwd in inputs:
            pdf_path = _ensure_pdf_input(path, work_dir, pwd)
            src = open_pdf(pdf_path, pwd)
            try:
                if add_bookmarks:
                    title = Path(orig_name).stem
                    toc.append([1, title, cur_page])
                if normalize_size and normalize_size.lower() in PAGE_SIZES_PT:
                    tw, th = PAGE_SIZES_PT[normalize_size.lower()]
                    for pg in src:
                        nw, nh = (th, tw) if pg.rect.width > pg.rect.height else (tw, th)
                        np = out.new_page(width=nw, height=nh)
                        np.show_pdf_page(np.rect, src, pg.number, keep_proportion=True)
                else:
                    out.insert_pdf(src)
                cur_page += src.page_count
            finally:
                src.close()
        if add_bookmarks and toc:
            out.set_toc(toc)
        out.save(str(output_path), garbage=4, deflate=True)
        return {"pages": out.page_count, "sources": len(inputs)}
    finally:
        out.close()


# ─── 2. SPLIT PDF ────────────────────────────────────────────────────────────
def split_pdf(
    input_path: Path,
    output_path: Path,
    work_dir: Path,
    mode: str = "ranges",
    ranges: str = "",
    every_n: int = 1,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        total = doc.page_count
        parts: List[Tuple[str, List[int]]] = []
        stem = input_path.stem

        if mode == "single":
            # Extract selected pages into a single PDF
            idxs = parse_page_ranges(ranges, total)
            if not idxs:
                raise ValueError("No valid pages selected.")
            out = fitz.open()
            for idx in idxs:
                out.insert_pdf(doc, from_page=idx, to_page=idx)
            out.save(str(output_path), garbage=4, deflate=True)
            out.close()
            return {"mode": "extract", "pages": len(idxs), "parts": 1, "is_zip": False}

        if mode == "every":
            n = max(1, int(every_n))
            for i in range(0, total, n):
                end = min(total, i + n)
                parts.append((f"{stem}_p{i+1}-{end}.pdf", list(range(i, end))))
        elif mode == "bookmarks":
            toc = doc.get_toc()
            top = [(t[1], max(1, t[2]) - 1) for t in toc if t[0] == 1]
            if not top:
                raise ValueError("No top-level bookmarks found in this PDF. Try splitting by range or every N pages.")
            for i, (label, start) in enumerate(top):
                end = top[i + 1][1] if i + 1 < len(top) else total
                if end > start:
                    safe = re.sub(r"[^A-Za-z0-9_\-]+", "_", label).strip("_")[:40] or f"section_{i+1}"
                    parts.append((f"{i+1:02d}_{safe}.pdf", list(range(start, end))))
        elif mode == "each":
            for i in range(total):
                parts.append((f"{stem}_page_{i+1:03d}.pdf", [i]))
        else:  # ranges -> multiple PDFs inside a ZIP
            groups = parse_split_groups(ranges, total)
            if not groups:
                # Default: split into individual pages
                groups = [[i] for i in range(total)]
            for i, grp in enumerate(groups):
                lbl = f"p{grp[0]+1}-{grp[-1]+1}" if len(grp) > 1 else f"p{grp[0]+1}"
                parts.append((f"{stem}_part{i+1:02d}_{lbl}.pdf", grp))

        if len(parts) == 1:
            out = fitz.open()
            for idx in parts[0][1]:
                out.insert_pdf(doc, from_page=idx, to_page=idx)
            out.save(str(output_path), garbage=4, deflate=True)
            out.close()
            return {"mode": mode, "parts": 1, "pages": len(parts[0][1]), "is_zip": False}

        zip_path = output_path.with_suffix(".zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, idxs in parts:
                sub = fitz.open()
                for idx in idxs:
                    sub.insert_pdf(doc, from_page=idx, to_page=idx)
                buf = sub.tobytes(garbage=3, deflate=True)
                sub.close()
                zf.writestr(fname, buf)
        if zip_path != output_path:
            shutil.move(str(zip_path), str(output_path))
        return {"mode": mode, "parts": len(parts), "total_source_pages": total, "is_zip": True}
    finally:
        doc.close()


# ─── 3. ORGANIZE PAGES (Reorder, Rotate, Delete, Duplicate, Insert Blank) ────
def organize_pdf(
    input_path: Path,
    output_path: Path,
    operations: List[Dict[str, Any]],
    password: Optional[str] = None,
) -> Dict[str, Any]:
    """
    operations: list of items in final page order:
      {"type": "page", "index": 0, "rotate": 90}
      {"type": "blank", "size": "a4", "width": 595, "height": 842}
    """
    src = open_pdf(input_path, password)
    out = fitz.open()
    try:
        if not operations:
            raise ValueError("Resulting document must contain at least one page.")
        ref_w, ref_h = (src[0].rect.width, src[0].rect.height) if src.page_count > 0 else PAGE_SIZES_PT["a4"]
        for op in operations:
            if op.get("type") == "blank":
                sz = (op.get("size") or "match").lower()
                if sz in PAGE_SIZES_PT:
                    w, h = PAGE_SIZES_PT[sz]
                else:
                    w = float(op.get("width") or ref_w)
                    h = float(op.get("height") or ref_h)
                out.new_page(width=w, height=h)
            else:
                idx = int(op.get("index", 0))
                if 0 <= idx < src.page_count:
                    out.insert_pdf(src, from_page=idx, to_page=idx)
                    rot = int(op.get("rotate", 0)) % 360
                    if rot:
                        pg = out[-1]
                        pg.set_rotation((pg.rotation + rot) % 360)
        if out.page_count == 0:
            raise ValueError("No valid pages remained after organization.")
        out.save(str(output_path), garbage=4, deflate=True)
        return {"pages": out.page_count, "source_pages": src.page_count}
    finally:
        out.close()
        src.close()


# ─── 4. INTERLEAVE / ALTERNATE MIX (Duplex Scan Helper) ──────────────────────
def interleave_pdfs(
    path_a: Path,
    path_b: Path,
    output_path: Path,
    reverse_b: bool = True,
    password_a: Optional[str] = None,
    password_b: Optional[str] = None,
) -> Dict[str, Any]:
    a = open_pdf(path_a, password_a)
    b = open_pdf(path_b, password_b)
    out = fitz.open()
    try:
        b_indices = list(reversed(range(b.page_count))) if reverse_b else list(range(b.page_count))
        max_len = max(a.page_count, len(b_indices))
        for i in range(max_len):
            if i < a.page_count:
                out.insert_pdf(a, from_page=i, to_page=i)
            if i < len(b_indices):
                bi = b_indices[i]
                out.insert_pdf(b, from_page=bi, to_page=bi)
        out.save(str(output_path), garbage=4, deflate=True)
        return {"pages": out.page_count, "reversed_second": reverse_b}
    finally:
        out.close()
        a.close()
        b.close()


# ─── 5. COMPRESS PDF (Presets + Exact Target KB/MB Mode!) ───────────────────
def _gs_compress(
    src: Path,
    dst: Path,
    preset: str = "/ebook",
    dpi: int = 150,
    grayscale: bool = False,
    jpeg_quality: Optional[int] = None,
) -> bool:
    if not shutil.which("gs"):
        return False
    cmd = [
        "gs",
        "-dSAFER",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.5",
        f"-dPDFSETTINGS={preset}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        "-dDetectDuplicateImages=true",
        "-dCompressFonts=true",
        "-dSubsetFonts=true",
        "-dDownsampleColorImages=true",
        "-dColorImageDownsampleType=/Bicubic",
        f"-dColorImageResolution={dpi}",
        "-dDownsampleGrayImages=true",
        "-dGrayImageDownsampleType=/Bicubic",
        f"-dGrayImageResolution={dpi}",
        "-dDownsampleMonoImages=true",
        f"-dMonoImageResolution={max(dpi * 2, 150)}",
    ]
    if grayscale:
        cmd += ["-sColorConversionStrategy=Gray", "-dProcessColorModel=/DeviceGray"]
    if jpeg_quality is not None:
        cmd += [
            "-dAutoFilterColorImages=false",
            "-dColorImageFilter=/DCTEncode",
            "-dAutoFilterGrayImages=false",
            "-dGrayImageFilter=/DCTEncode",
            f"-dJPEGQ={jpeg_quality}",
        ]
    cmd += [f"-sOutputFile={dst}", "--", str(src)]
    proc = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env=safe_subprocess_env(),
    )
    return proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0


def _fitz_recompress(src: Path, dst: Path, dpi: int = 110, quality: int = 55, grayscale: bool = False) -> None:
    """Raster fallback for ultra-aggressive target size reduction."""
    doc = fitz.open(str(src))
    out = fitz.open()
    try:
        zoom = dpi / 72.0
        mat = fitz.Matrix(zoom, zoom)
        cs = fitz.csGRAY if grayscale else fitz.csRGB
        for page in doc:
            pix = page.get_pixmap(matrix=mat, colorspace=cs, alpha=False)
            img = Image.frombytes("L" if grayscale else "RGB", (pix.width, pix.height), pix.samples)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            np = out.new_page(width=page.rect.width, height=page.rect.height)
            np.insert_image(np.rect, stream=buf.getvalue())
        out.save(str(dst), garbage=4, deflate=True)
    finally:
        out.close()
        doc.close()


def compress_pdf(
    input_path: Path,
    output_path: Path,
    work_dir: Path,
    level: str = "balanced",
    target_kb: Optional[int] = None,
    grayscale: bool = False,
    strip_metadata: bool = False,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    src = input_path
    if password:
        dec = work_dir / "decrypted.pdf"
        d = open_pdf(input_path, password)
        d.save(str(dec), garbage=3, deflate=True)
        d.close()
        src = dec

    orig_size = input_path.stat().st_size
    preset_map = {
        "lossless": ("/prepress", 300, None),
        "quality": ("/printer", 220, 82),
        "balanced": ("/ebook", 144, 68),
        "extreme": ("/screen", 72, 42),
    }

    best_path = work_dir / "best.pdf"
    used_mode = level

    if target_kb and target_kb > 10:
        target_bytes = int(target_kb) * 1024
        used_mode = f"target_{target_kb}kb"
        candidates: List[Tuple[str, int, Optional[int]]] = [
            ("/ebook", 150, 75),
            ("/ebook", 120, 60),
            ("/screen", 96, 50),
            ("/screen", 72, 40),
            ("/screen", 60, 30),
        ]
        found = False
        smallest: Optional[Path] = None
        smallest_sz = float("inf")
        for idx, (pr, dpi, q) in enumerate(candidates):
            cand = work_dir / f"cand_{idx}.pdf"
            if _gs_compress(src, cand, pr, dpi, grayscale=grayscale, jpeg_quality=q):
                sz = cand.stat().st_size
                if sz < smallest_sz:
                    smallest_sz = sz
                    smallest = cand
                if sz <= target_bytes:
                    shutil.copy2(cand, best_path)
                    found = True
                    break
        if not found:
            # Aggressive raster sweep to hit tiny target sizes
            for dpi, q in [(110, 48), (90, 38), (72, 30), (60, 22), (48, 18)]:
                cand = work_dir / f"rast_{dpi}_{q}.pdf"
                _fitz_recompress(src, cand, dpi=dpi, quality=q, grayscale=grayscale)
                sz = cand.stat().st_size
                if sz < smallest_sz:
                    smallest_sz = sz
                    smallest = cand
                if sz <= target_bytes:
                    shutil.copy2(cand, best_path)
                    found = True
                    break
        if not found and smallest:
            shutil.copy2(smallest, best_path)
    else:
        pr, dpi, q = preset_map.get(level, preset_map["balanced"])
        if level == "lossless":
            doc = fitz.open(str(src))
            if strip_metadata:
                doc.set_metadata({})
                doc.del_xml_metadata()
            doc.save(str(best_path), garbage=4, deflate=True, clean=True)
            doc.close()
        else:
            ok = _gs_compress(src, best_path, pr, dpi, grayscale=grayscale, jpeg_quality=q)
            if not ok:
                _fitz_recompress(src, best_path, dpi=dpi, quality=q or 65, grayscale=grayscale)

    if strip_metadata and best_path.exists():
        doc = fitz.open(str(best_path))
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:
            pass
        tmp = work_dir / "stripped.pdf"
        doc.save(str(tmp), garbage=4, deflate=True)
        doc.close()
        shutil.move(str(tmp), str(best_path))

    # If not targeting grayscale/strip and result grew larger, keep original (cleanly saved)
    new_size = best_path.stat().st_size if best_path.exists() else orig_size
    kept_original = False
    if not grayscale and not strip_metadata and not target_kb and new_size >= orig_size:
        shutil.copy2(src, output_path)
        new_size = output_path.stat().st_size
        kept_original = True
    else:
        shutil.copy2(best_path, output_path)

    saved_pct = round((1 - new_size / max(1, orig_size)) * 100, 1)
    return {
        "mode": used_mode,
        "original_bytes": orig_size,
        "compressed_bytes": new_size,
        "saved_percent": saved_pct,
        "target_kb": target_kb,
        "kept_original": kept_original,
    }


# ─── 6. REPAIR & LINEARIZE ───────────────────────────────────────────────────
def repair_pdf(input_path: Path, output_path: Path, work_dir: Path, linearize: bool = True) -> Dict[str, Any]:
    repaired = False
    engine = "none"
    if shutil.which("qpdf"):
        args = ["qpdf", "--linearize" if linearize else "--qdf", "--", str(input_path), str(output_path)]
        proc = subprocess.run(
            args, capture_output=True, text=True,
            timeout=SUBPROCESS_TIMEOUT_SECONDS,
            env=safe_subprocess_env(),
        )
        if output_path.exists() and output_path.stat().st_size > 0:
            repaired = True
            engine = "qpdf"
    if not repaired:
        try:
            import pikepdf
            with pikepdf.open(str(input_path), allow_overwriting_input=True) as pdf:
                pdf.save(str(output_path), linearize=linearize, fix_metadata_version=True)
            repaired = True
            engine = "pikepdf"
        except Exception:
            pass
    if not repaired and shutil.which("gs"):
        ok = _gs_compress(input_path, output_path, "/printer", 300)
        if ok:
            repaired = True
            engine = "ghostscript"
    if not repaired:
        doc = fitz.open(str(input_path))
        doc.save(str(output_path), garbage=4, deflate=True, clean=True)
        doc.close()
        engine = "pymupdf"

    d = fitz.open(str(output_path))
    pages = d.page_count
    d.close()
    return {"engine": engine, "linearized": linearize, "pages": pages}


# ─── 7. GRAYSCALE / BLACK & WHITE ────────────────────────────────────────────
def convert_pdf_color(
    input_path: Path,
    output_path: Path,
    mode: str = "grayscale",
    threshold: int = 160,
    dpi: int = 180,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    if mode == "grayscale" and shutil.which("gs") and not password:
        ok = _gs_compress(input_path, output_path, "/printer", dpi, grayscale=True)
        if ok:
            d = fitz.open(str(output_path))
            pc = d.page_count
            d.close()
            return {"mode": "grayscale", "pages": pc, "engine": "ghostscript"}

    doc = open_pdf(input_path, password)
    out = fitz.open()
    try:
        zoom = dpi / 72.0
        mat = fitz.Matrix(zoom, zoom)
        for page in doc:
            pix = page.get_pixmap(matrix=mat, colorspace=fitz.csGRAY, alpha=False)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            if mode == "bw":
                img = img.point(lambda x: 255 if x > threshold else 0, mode="1")
                buf = io.BytesIO()
                img.save(buf, format="PNG", optimize=True)
            else:
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=82, optimize=True)
            np = out.new_page(width=page.rect.width, height=page.rect.height)
            np.insert_image(np.rect, stream=buf.getvalue())
        out.save(str(output_path), garbage=4, deflate=True)
        return {"mode": mode, "pages": out.page_count, "engine": "pymupdf"}
    finally:
        out.close()
        doc.close()


# ─── 8. WATERMARK (Text Single/Tiled OR Image Logo) ──────────────────────────
def watermark_pdf(
    input_path: Path,
    output_path: Path,
    text: str = "CONFIDENTIAL",
    color: str = "#D63B25",
    opacity: float = 0.22,
    font_size: float = 48.0,
    rotation: float = 45.0,
    tiled: bool = False,
    page_range: str = "",
    position: str = "center",
    image_path: Optional[Path] = None,
    image_scale: float = 0.35,
    layer: str = "over",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        targets = set(parse_page_ranges(page_range, doc.page_count))
        rgb = hex_to_rgb01(color, (0.84, 0.23, 0.15))
        opacity = max(0.03, min(1.0, float(opacity)))
        overlay = layer != "under"

        if image_path and image_path.exists():
            with Image.open(image_path) as im:
                im = im.convert("RGBA")
                alpha = im.split()[3].point(lambda a: int(a * opacity))
                im.putalpha(alpha)
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                iw, ih = im.size
            for i in targets:
                pg = doc[i]
                pw, ph = pg.rect.width, pg.rect.height
                tw = pw * max(0.05, min(1.0, image_scale))
                th = tw * (ih / max(1, iw))
                rect = fitz.Rect((pw - tw) / 2, (ph - th) / 2, (pw + tw) / 2, (ph + th) / 2)
                pg.insert_image(rect, stream=img_bytes, overlay=overlay)
        else:
            wm_text = (text or "CONFIDENTIAL").strip()
            for i in targets:
                pg = doc[i]
                pw, ph = pg.rect.width, pg.rect.height
                if tiled:
                    step_x = max(140.0, len(wm_text) * font_size * 0.62 + 80)
                    step_y = max(120.0, font_size * 2.8)
                    for y in range(-int(ph * 0.2), int(ph * 1.25), int(step_y)):
                        for x in range(-int(pw * 0.2), int(pw * 1.25), int(step_x)):
                            _draw_rotated_text(pg, x, y, wm_text, font_size, rgb, opacity, rotation, overlay)
                else:
                    cx, cy = pw / 2.0, ph / 2.0
                    if position == "top":
                        cy = ph * 0.16
                    elif position == "bottom":
                        cy = ph * 0.84
                    _draw_rotated_text(pg, cx, cy, wm_text, font_size, rgb, opacity, rotation, overlay)

        doc.save(str(output_path), garbage=4, deflate=True)
        return {"pages_watermarked": len(targets), "tiled": tiled}
    finally:
        doc.close()


def _draw_rotated_text(
    page: fitz.Page,
    cx: float,
    cy: float,
    text: str,
    font_size: float,
    rgb: Tuple[float, float, float],
    opacity: float,
    angle_deg: float,
    overlay: bool,
) -> None:
    tw = fitz.get_text_length(text, fontname="helv", fontsize=font_size)
    p = fitz.Point(cx - tw / 2.0, cy + font_size * 0.35)
    pivot = fitz.Point(cx, cy)
    mat = fitz.Matrix(angle_deg)
    page.insert_text(
        p,
        text,
        fontsize=font_size,
        fontname="helv",
        color=rgb,
        fill_opacity=opacity,
        stroke_opacity=opacity,
        morph=(pivot, mat),
        overlay=overlay,
    )


# ─── 9. PAGE NUMBERS & BATES STAMPING ────────────────────────────────────────
def add_page_numbers(
    input_path: Path,
    output_path: Path,
    fmt: str = "{n} / {total}",
    position: str = "bottom-center",
    font_size: float = 9.5,
    color: str = "#37373F",
    margin: float = 28.0,
    start_num: int = 1,
    skip_first: bool = False,
    bates_prefix: str = "",
    bates_digits: int = 5,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        rgb = hex_to_rgb01(color, (0.2, 0.2, 0.25))
        total = doc.page_count
        stamped = 0
        for i, pg in enumerate(doc):
            if skip_first and i == 0:
                continue
            n = start_num + (i - (1 if skip_first else 0))
            if bates_prefix:
                label = f"{bates_prefix}{str(n).zfill(max(1, int(bates_digits)))}"
            else:
                label = fmt.replace("{n}", str(n)).replace("{total}", str(total - (1 if skip_first else 0) + start_num - 1))
            pw, ph = pg.rect.width, pg.rect.height
            tw = fitz.get_text_length(label, fontname="helv", fontsize=font_size)
            if "left" in position:
                x = margin
            elif "right" in position:
                x = pw - margin - tw
            else:
                x = (pw - tw) / 2.0
            y = (margin + font_size) if "top" in position else (ph - margin)
            pg.insert_text(fitz.Point(x, y), label, fontsize=font_size, fontname="helv", color=rgb, overlay=True)
            stamped += 1
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"pages_stamped": stamped}
    finally:
        doc.close()


# ─── 10. HEADER & FOOTER ─────────────────────────────────────────────────────
def add_header_footer(
    input_path: Path,
    output_path: Path,
    header_left: str = "",
    header_center: str = "",
    header_right: str = "",
    footer_left: str = "",
    footer_center: str = "",
    footer_right: str = "",
    font_size: float = 8.5,
    color: str = "#4A4A54",
    margin: float = 26.0,
    skip_first: bool = False,
    filename: str = "document.pdf",
    divider_line: bool = True,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    from datetime import date
    doc = open_pdf(input_path, password)
    try:
        rgb = hex_to_rgb01(color, (0.29, 0.29, 0.33))
        today = date.today().isoformat()
        total = doc.page_count
        title = (doc.metadata or {}).get("title") or Path(filename).stem

        def resolve(s: str, n: int) -> str:
            return (
                (s or "")
                .replace("{n}", str(n))
                .replace("{total}", str(total))
                .replace("{date}", today)
                .replace("{title}", title)
                .replace("{filename}", filename)
            )

        for i, pg in enumerate(doc):
            if skip_first and i == 0:
                continue
            pw, ph = pg.rect.width, pg.rect.height
            has_h = any((header_left, header_center, header_right))
            has_f = any((footer_left, footer_center, footer_right))
            if has_h:
                hy = margin + font_size
                for text, align in ((header_left, "l"), (header_center, "c"), (header_right, "r")):
                    txt = resolve(text, i + 1)
                    if not txt:
                        continue
                    tw = fitz.get_text_length(txt, fontname="helv", fontsize=font_size)
                    x = margin if align == "l" else (pw - margin - tw if align == "r" else (pw - tw) / 2)
                    pg.insert_text(fitz.Point(x, hy), txt, fontsize=font_size, fontname="helv", color=rgb)
                if divider_line:
                    pg.draw_line(fitz.Point(margin, hy + 5), fitz.Point(pw - margin, hy + 5), color=(0.82, 0.82, 0.85), width=0.5)
            if has_f:
                fy = ph - margin
                if divider_line:
                    pg.draw_line(fitz.Point(margin, fy - font_size - 4), fitz.Point(pw - margin, fy - font_size - 4), color=(0.82, 0.82, 0.85), width=0.5)
                for text, align in ((footer_left, "l"), (footer_center, "c"), (footer_right, "r")):
                    txt = resolve(text, i + 1)
                    if not txt:
                        continue
                    tw = fitz.get_text_length(txt, fontname="helv", fontsize=font_size)
                    x = margin if align == "l" else (pw - margin - tw if align == "r" else (pw - tw) / 2)
                    pg.insert_text(fitz.Point(x, fy), txt, fontsize=font_size, fontname="helv", color=rgb)
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"pages": total}
    finally:
        doc.close()


# ─── 11. SIGN & ANNOTATE PDF (Overlay placement items) ───────────────────────
def apply_overlays(
    input_path: Path,
    output_path: Path,
    items: List[Dict[str, Any]],
    password: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Apply interactive placements (coordinates normalized 0..1 relative to page rect):
      - image / signature: {type: 'image', page: 0|'all', x, y, w, h, data_url}
      - text: {type: 'text', page, x, y, text, font_size, color}
      - stamp: {type: 'stamp', page, x, y, w, h, label, color}
      - rect / highlight: {type: 'highlight'|'rect', page, x, y, w, h, color, opacity}
    """
    doc = open_pdf(input_path, password)
    try:
        applied = 0
        for item in items:
            t = item.get("type")
            pg_spec = item.get("page", 0)
            target_pages = list(range(doc.page_count)) if pg_spec == "all" else [int(pg_spec)]
            for pi in target_pages:
                if not (0 <= pi < doc.page_count):
                    continue
                pg = doc[pi]
                pw, ph = pg.rect.width, pg.rect.height
                x = float(item.get("x", 0.1)) * pw
                y = float(item.get("y", 0.1)) * ph
                w = float(item.get("w", 0.25)) * pw
                h = float(item.get("h", 0.08)) * ph
                rect = fitz.Rect(x, y, x + w, y + h)
                rgb = hex_to_rgb01(item.get("color", "#D63B25"))

                if t == "image":
                    data_url = item.get("data_url", "")
                    if "," in data_url:
                        b64 = data_url.split(",", 1)[1]
                        img_bytes = base64.b64decode(b64)
                        pg.insert_image(rect, stream=img_bytes, keep_proportion=True, overlay=True)
                        applied += 1
                elif t == "text":
                    txt = str(item.get("text", "")).strip()
                    if txt:
                        fs = max(6.0, float(item.get("font_size", 13.0)))
                        pg.insert_textbox(rect, txt, fontsize=fs, fontname="helv", color=rgb, overlay=True)
                        applied += 1
                elif t == "stamp":
                    label = str(item.get("label", "APPROVED")).upper()
                    pg.draw_rect(rect, color=rgb, width=2.2, overlay=True)
                    inner = fitz.Rect(rect.x0 + 3, rect.y0 + 3, rect.x1 - 3, rect.y1 - 3)
                    pg.draw_rect(inner, color=rgb, width=0.7, overlay=True)
                    fs = min(rect.height * 0.48, rect.width / max(4, len(label)) * 1.35)
                    tw = fitz.get_text_length(label, fontname="hebo", fontsize=fs)
                    pg.insert_text(
                        fitz.Point(rect.x0 + (rect.width - tw) / 2, rect.y0 + rect.height / 2 + fs * 0.35),
                        label,
                        fontsize=fs,
                        fontname="hebo",
                        color=rgb,
                        overlay=True,
                    )
                    applied += 1
                elif t in ("highlight", "rect"):
                    op = float(item.get("opacity", 0.28 if t == "highlight" else 1.0))
                    if t == "highlight":
                        pg.draw_rect(rect, color=None, fill=rgb, fill_opacity=op, overlay=True)
                    else:
                        pg.draw_rect(rect, color=rgb, width=float(item.get("stroke_width", 2.0)), fill=None, overlay=True)
                    applied += 1
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"applied": applied, "pages": doc.page_count}
    finally:
        doc.close()


# ─── 12. TRUE PERMANENT REDACTION (Destroys underlying text/graphics!) ────────
def redact_pdf(
    input_path: Path,
    output_path: Path,
    boxes: List[Dict[str, Any]],
    keywords: Optional[List[str]] = None,
    patterns: Optional[List[str]] = None,
    custom_regex: str = "",
    fill_color: str = "#000000",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        rgb = hex_to_rgb01(fill_color, (0.0, 0.0, 0.0))
        redaction_count = 0

        # Manual normalized boxes
        for b in boxes or []:
            pi = int(b.get("page", 0))
            if not (0 <= pi < doc.page_count):
                continue
            pg = doc[pi]
            pw, ph = pg.rect.width, pg.rect.height
            rect = fitz.Rect(
                float(b["x"]) * pw,
                float(b["y"]) * ph,
                (float(b["x"]) + float(b["w"])) * pw,
                (float(b["y"]) + float(b["h"])) * ph,
            )
            pg.add_redact_annot(rect, fill=rgb)
            redaction_count += 1

        # Keyword search redaction
        kw_list = [k.strip() for k in (keywords or []) if k and k.strip()]
        if kw_list:
            for pg in doc:
                for kw in kw_list:
                    hits = pg.search_for(kw)
                    for r in hits:
                        pg.add_redact_annot(r, fill=rgb)
                        redaction_count += 1

        # Regex pattern auto-redaction
        compiled: List[re.Pattern] = []
        for pkey in patterns or []:
            if pkey in REDACTION_PATTERNS:
                compiled.append(re.compile(REDACTION_PATTERNS[pkey], re.IGNORECASE))
        if custom_regex and custom_regex.strip():
            compiled.append(validate_safe_regex(custom_regex))

        if compiled:
            for pg in doc:
                text = (pg.get_text("text") or "")[:100_000]
                matched_strings = set()
                for rx in compiled:
                    for m in rx.finditer(text):
                        s = m.group(0).strip()
                        if len(s) >= 2:
                            matched_strings.add(s)
                for s in matched_strings:
                    for r in pg.search_for(s):
                        pg.add_redact_annot(r, fill=rgb)
                        redaction_count += 1

        # Apply true permanent redaction (scrubs underlying text & overlapping image pixels)
        for pg in doc:
            pg.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)

        doc.save(str(output_path), garbage=4, deflate=True, clean=True)
        return {"redactions_applied": redaction_count, "pages": doc.page_count}
    finally:
        doc.close()


# ─── 13. CROP & AUTO-TRIM WHITESPACE ─────────────────────────────────────────
def crop_pdf(
    input_path: Path,
    output_path: Path,
    mode: str = "box",
    box: Optional[Dict[str, float]] = None,
    margin_mm: float = 0.0,
    page_range: str = "",
    apply_parity: str = "all",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        targets = set(parse_page_ranges(page_range, doc.page_count))
        cropped = 0
        for i in targets:
            if apply_parity == "odd" and (i + 1) % 2 == 0:
                continue
            if apply_parity == "even" and (i + 1) % 2 == 1:
                continue
            pg = doc[i]
            r = pg.rect
            if mode == "auto":
                # Render low-res to find tight content bounding box
                pix = pg.get_pixmap(dpi=72, alpha=False, colorspace=fitz.csGRAY)
                img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                bg = Image.new("L", img.size, 250)
                diff = ImageChops.difference(img, bg)
                bbox = diff.point(lambda x: 255 if x > 14 else 0).getbbox()
                if bbox:
                    pad = margin_mm * 72.0 / 25.4
                    sx = r.width / max(1, pix.width)
                    sy = r.height / max(1, pix.height)
                    new_rect = fitz.Rect(
                        max(r.x0, r.x0 + bbox[0] * sx - pad),
                        max(r.y0, r.y0 + bbox[1] * sy - pad),
                        min(r.x1, r.x0 + bbox[2] * sx + pad),
                        min(r.y1, r.y0 + bbox[3] * sy + pad),
                    )
                    if new_rect.width > 12 and new_rect.height > 12:
                        pg.set_cropbox(new_rect)
                        cropped += 1
            elif mode == "margins":
                pad = margin_mm * 72.0 / 25.4
                new_rect = fitz.Rect(r.x0 + pad, r.y0 + pad, r.x1 - pad, r.y1 - pad)
                if new_rect.width > 12 and new_rect.height > 12:
                    pg.set_cropbox(new_rect)
                    cropped += 1
            elif box:
                nx = float(box.get("x", 0.0))
                ny = float(box.get("y", 0.0))
                nw = float(box.get("w", 1.0))
                nh = float(box.get("h", 1.0))
                new_rect = fitz.Rect(
                    r.x0 + nx * r.width,
                    r.y0 + ny * r.height,
                    r.x0 + (nx + nw) * r.width,
                    r.y0 + (ny + nh) * r.height,
                )
                if new_rect.width > 12 and new_rect.height > 12:
                    pg.set_cropbox(new_rect)
                    cropped += 1
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"pages_cropped": cropped, "mode": mode}
    finally:
        doc.close()


# ─── 14. RESIZE / NORMALIZE PAGE SIZE ────────────────────────────────────────
def resize_pdf_pages(
    input_path: Path,
    output_path: Path,
    size: str = "a4",
    orientation: str = "auto",
    custom_w_mm: float = 210.0,
    custom_h_mm: float = 297.0,
    fit_mode: str = "contain",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    src = open_pdf(input_path, password)
    out = fitz.open()
    try:
        if size.lower() == "custom":
            base_w = custom_w_mm * 72.0 / 25.4
            base_h = custom_h_mm * 72.0 / 25.4
        else:
            base_w, base_h = PAGE_SIZES_PT.get(size.lower(), PAGE_SIZES_PT["a4"])

        for pg in src:
            is_land = pg.rect.width > pg.rect.height
            if orientation == "landscape":
                tw, th = max(base_w, base_h), min(base_w, base_h)
            elif orientation == "portrait":
                tw, th = min(base_w, base_h), max(base_w, base_h)
            else:
                tw, th = (max(base_w, base_h), min(base_w, base_h)) if is_land else (min(base_w, base_h), max(base_w, base_h))
            np = out.new_page(width=tw, height=th)
            np.show_pdf_page(np.rect, src, pg.number, keep_proportion=(fit_mode != "stretch"))
        out.save(str(output_path), garbage=4, deflate=True)
        return {"pages": out.page_count, "size": size}
    finally:
        out.close()
        src.close()


# ─── 15. N-UP & BOOKLET IMPOSITION ───────────────────────────────────────────
def nup_pdf(
    input_path: Path,
    output_path: Path,
    n: int = 2,
    sheet_size: str = "a4",
    margin_pt: float = 18.0,
    gap_pt: float = 10.0,
    draw_border: bool = True,
    booklet: bool = False,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    src = open_pdf(input_path, password)
    out = fitz.open()
    try:
        bw, bh = PAGE_SIZES_PT.get(sheet_size.lower(), PAGE_SIZES_PT["a4"])
        if booklet:
            # Saddle-stitch booklet imposition (4-page signatures, 2-up landscape sheets)
            sw, sh = max(bw, bh), min(bw, bh)
            total = src.page_count
            padded = int(math.ceil(total / 4.0) * 4)
            order = list(range(padded))
            cell_w = (sw - 2 * margin_pt - gap_pt) / 2.0
            cell_h = sh - 2 * margin_pt
            left_i, right_i = 0, padded - 1
            front = True
            while left_i < right_i:
                sheet = out.new_page(width=sw, height=sh)
                pair = (order[right_i], order[left_i]) if front else (order[left_i], order[right_i])
                for col, idx in enumerate(pair):
                    x0 = margin_pt + col * (cell_w + gap_pt)
                    rect = fitz.Rect(x0, margin_pt, x0 + cell_w, margin_pt + cell_h)
                    if idx < total:
                        sheet.show_pdf_page(rect, src, idx, keep_proportion=True)
                    if draw_border:
                        sheet.draw_rect(rect, color=(0.8, 0.8, 0.83), width=0.5)
                left_i += 1
                right_i -= 1
                front = not front
            out.save(str(output_path), garbage=4, deflate=True)
            return {"mode": "booklet", "sheets": out.page_count, "padded_pages": padded}

        grid_map = {2: (2, 1, True), 4: (2, 2, False), 6: (3, 2, True), 9: (3, 3, False), 16: (4, 4, False)}
        cols, rows, land = grid_map.get(int(n), (2, 1, True))
        sw, sh = (max(bw, bh), min(bw, bh)) if land else (min(bw, bh), max(bw, bh))
        cell_w = (sw - 2 * margin_pt - (cols - 1) * gap_pt) / cols
        cell_h = (sh - 2 * margin_pt - (rows - 1) * gap_pt) / rows
        per_sheet = cols * rows

        for i in range(0, src.page_count, per_sheet):
            sheet = out.new_page(width=sw, height=sh)
            for j in range(per_sheet):
                idx = i + j
                if idx >= src.page_count:
                    break
                r, c = divmod(j, cols)
                x0 = margin_pt + c * (cell_w + gap_pt)
                y0 = margin_pt + r * (cell_h + gap_pt)
                rect = fitz.Rect(x0, y0, x0 + cell_w, y0 + cell_h)
                sheet.show_pdf_page(rect, src, idx, keep_proportion=True)
                if draw_border:
                    sheet.draw_rect(rect, color=(0.78, 0.78, 0.82), width=0.5)

        out.save(str(output_path), garbage=4, deflate=True)
        return {"mode": f"{n}-up", "sheets": out.page_count, "source_pages": src.page_count}
    finally:
        out.close()
        src.close()


# ─── 16. PROTECT (AES-256) & UNLOCK ──────────────────────────────────────────
def protect_pdf(
    input_path: Path,
    output_path: Path,
    user_password: str,
    owner_password: str = "",
    allow_print: bool = True,
    allow_copy: bool = False,
    allow_modify: bool = False,
    allow_annotate: bool = False,
    allow_forms: bool = True,
) -> Dict[str, Any]:
    if not user_password:
        raise ValueError("Please enter a password to protect this PDF.")
    owner = owner_password or user_password + "_owner"
    try:
        import pikepdf
        perms = pikepdf.Permissions(
            print_lowres=allow_print,
            print_highres=allow_print,
            extract=allow_copy,
            modify_assembly=allow_modify,
            modify_other=allow_modify,
            modify_annotation=allow_annotate,
            modify_form=allow_forms,
            accessibility=True,
        )
        with pikepdf.open(str(input_path)) as pdf:
            pdf.save(
                str(output_path),
                encryption=pikepdf.Encryption(user=user_password, owner=owner, R=6, allow=perms),
            )
        return {"encryption": "AES-256", "engine": "pikepdf"}
    except Exception:
        perm = 0
        if allow_print:
            perm |= fitz.PDF_PERM_PRINT | fitz.PDF_PERM_PRINT_HQ
        if allow_copy:
            perm |= fitz.PDF_PERM_COPY
        if allow_modify:
            perm |= fitz.PDF_PERM_MODIFY
        if allow_annotate:
            perm |= fitz.PDF_PERM_ANNOTATE
        if allow_forms:
            perm |= fitz.PDF_PERM_FORM
        doc = fitz.open(str(input_path))
        doc.save(
            str(output_path),
            encryption=fitz.PDF_ENCRYPT_AES_256,
            user_pw=user_password,
            owner_pw=owner,
            permissions=perm,
        )
        doc.close()
        return {"encryption": "AES-256", "engine": "pymupdf"}


def unlock_pdf(input_path: Path, output_path: Path, password: str) -> Dict[str, Any]:
    try:
        import pikepdf
        with pikepdf.open(str(input_path), password=password or "") as pdf:
            pdf.save(str(output_path))
        return {"unlocked": True, "engine": "pikepdf"}
    except Exception:
        doc = open_pdf(input_path, password)
        doc.save(str(output_path), encryption=fitz.PDF_ENCRYPT_NONE, garbage=3, deflate=True)
        doc.close()
        return {"unlocked": True, "engine": "pymupdf"}


# ─── 17. SANITIZE / SCRUB METADATA & FLATTEN ─────────────────────────────────
def sanitize_pdf(input_path: Path, output_path: Path, password: Optional[str] = None) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    removed_items = 0
    try:
        if doc.metadata:
            removed_items += sum(1 for v in doc.metadata.values() if v)
        doc.set_metadata({"title": "", "author": "", "subject": "", "keywords": "", "creator": "", "producer": ""})
        try:
            doc.del_xml_metadata()
            removed_items += 1
        except Exception:
            pass
        # Remove embedded files
        try:
            for name in list(doc.embfile_names()):
                doc.embfile_del(name)
                removed_items += 1
        except Exception:
            pass
        # Remove annotations & scripts
        for pg in doc:
            for annot in list(pg.annots() or []):
                pg.delete_annot(annot)
                removed_items += 1
            for link in list(pg.get_links() or []):
                if link.get("kind") == fitz.LINK_LAUNCH:
                    pg.delete_link(link)
                    removed_items += 1
        # Scrub document catalog JS / OpenAction
        try:
            doc.xref_set_key(doc.pdf_catalog(), "OpenAction", "null")
            doc.xref_set_key(doc.pdf_catalog(), "AA", "null")
            doc.xref_set_key(doc.pdf_catalog(), "Names", "null")
        except Exception:
            pass
        doc.save(str(output_path), garbage=4, deflate=True, clean=True)
        return {"removed_items": removed_items, "pages": doc.page_count}
    finally:
        doc.close()


def flatten_pdf(
    input_path: Path,
    output_path: Path,
    mode: str = "annotations",
    dpi: int = 200,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        if mode == "rasterize":
            out = fitz.open()
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            for pg in doc:
                pix = pg.get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=88, optimize=True)
                np = out.new_page(width=pg.rect.width, height=pg.rect.height)
                np.insert_image(np.rect, stream=buf.getvalue())
            out.save(str(output_path), garbage=4, deflate=True)
            pages = out.page_count
            out.close()
            return {"mode": "rasterize", "dpi": dpi, "pages": pages}
        else:
            doc.bake(annots=True, widgets=True)
            doc.save(str(output_path), garbage=4, deflate=True)
            return {"mode": "annotations", "pages": doc.page_count}
    finally:
        doc.close()


# ─── 18. METADATA & BOOKMARKS EDITOR ─────────────────────────────────────────
def get_pdf_info_full(input_path: Path, password: Optional[str] = None) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        fonts = set()
        img_count = 0
        annots_count = 0
        widgets = []
        pages_info = []
        for pg in doc:
            r = pg.rect
            pages_info.append({
                "page": pg.number + 1,
                "width_pt": round(r.width, 1),
                "height_pt": round(r.height, 1),
                "width_mm": round(r.width * 25.4 / 72.0, 1),
                "height_mm": round(r.height * 25.4 / 72.0, 1),
                "rotation": pg.rotation,
                "images": len(pg.get_images(full=False)),
                "chars": len(pg.get_text("text") or ""),
            })
            for f in pg.get_fonts(full=False):
                fonts.add(f[3] or f[4] or "Unknown")
            img_count += len(pg.get_images(full=False))
            annots_count += sum(1 for _ in (pg.annots() or []))
            for w in (pg.widgets() or []):
                widgets.append({
                    "name": w.field_name,
                    "type": w.field_type_string,
                    "value": w.field_value,
                    "page": pg.number + 1,
                    "choices": w.choice_values or [],
                })
        return {
            "page_count": doc.page_count,
            "encrypted": bool(doc.is_encrypted),
            "metadata": doc.metadata or {},
            "toc": [{"level": t[0], "title": t[1], "page": t[2]} for t in (doc.get_toc() or [])],
            "fonts": sorted(list(fonts))[:60],
            "total_images": img_count,
            "total_annotations": annots_count,
            "embedded_files": list(doc.embfile_names()),
            "form_fields": widgets,
            "pages": pages_info[:200],
            "pdf_version": (doc.metadata or {}).get("format", "PDF"),
        }
    finally:
        doc.close()


def update_metadata_and_toc(
    input_path: Path,
    output_path: Path,
    metadata: Optional[Dict[str, str]] = None,
    toc: Optional[List[Dict[str, Any]]] = None,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        if metadata is not None:
            cur = dict(doc.metadata or {})
            for k in ("title", "author", "subject", "keywords", "creator", "producer"):
                if k in metadata:
                    cur[k] = str(metadata[k])
            doc.set_metadata(cur)
        if toc is not None:
            clean_toc = []
            for item in toc:
                lvl = max(1, min(6, int(item.get("level", 1))))
                title = str(item.get("title", "")).strip()
                pg = max(1, min(doc.page_count, int(item.get("page", 1))))
                if title:
                    clean_toc.append([lvl, title, pg])
            doc.set_toc(clean_toc)
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"pages": doc.page_count, "bookmarks": len(toc) if toc is not None else len(doc.get_toc())}
    finally:
        doc.close()


# ─── 19. FORM FILLER ─────────────────────────────────────────────────────────
def fill_pdf_form(
    input_path: Path,
    output_path: Path,
    values: Dict[str, Any],
    flatten: bool = False,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        filled = 0
        for pg in doc:
            for w in (pg.widgets() or []):
                if w.field_name in values:
                    val = values[w.field_name]
                    if w.field_type_string == "CheckBox":
                        w.field_value = bool(val)
                    else:
                        w.field_value = str(val)
                    w.update()
                    filled += 1
        if flatten:
            doc.bake(annots=False, widgets=True)
        doc.save(str(output_path), garbage=4, deflate=True)
        return {"fields_filled": filled, "flattened": flatten}
    finally:
        doc.close()


# ─── 20. OCR (Tesseract searchable PDF + text/markdown!) ─────────────────────
def ocr_pdf(
    input_path: Path,
    output_path: Path,
    work_dir: Path,
    lang: str = "eng",
    dpi: int = 220,
    output_mode: str = "pdf",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    if not shutil.which("tesseract"):
        raise RuntimeError("Tesseract OCR is not installed on this server.")
    lang = validate_tesseract_lang(lang, get_tesseract_langs())
    dpi = max(72, min(400, int(dpi)))
    ext = detect_extension(input_path.name)
    cat = get_category(ext)
    env = safe_subprocess_env()

    if output_mode == "txt":
        texts: List[str] = []
        if cat == "image":
            proc = subprocess.run(
                ["tesseract", str(input_path), "stdout", "-l", lang],
                capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS, env=env,
            )
            texts.append((proc.stdout or "").strip())
        else:
            doc = open_pdf(input_path, password)
            try:
                if doc.page_count > MAX_OCR_PAGES:
                    raise ValueError(f"OCR is limited to {MAX_OCR_PAGES} pages per job (document has {doc.page_count} pages). Split it first.")
                for i, pg in enumerate(doc):
                    pix = pg.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
                    img_p = work_dir / f"ocr_{i}.png"
                    pix.save(str(img_p))
                    proc = subprocess.run(
                        ["tesseract", str(img_p), "stdout", "-l", lang],
                        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS, env=env,
                    )
                    texts.append(f"## Page {i + 1}\n\n{(proc.stdout or '').strip()}")
            finally:
                doc.close()
        full = "\n\n".join(texts)
        output_path.write_text(full, encoding="utf-8")
        return {"mode": "txt", "chars": len(full), "lang": lang}

    # Searchable PDF via Tesseract pdf renderer merged into output PDF
    out = fitz.open()
    total_pages = 0
    if cat == "image":
        base = work_dir / "ocr_img"
        subprocess.run(
            ["tesseract", str(input_path), str(base), "-l", lang, "pdf"],
            capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS, check=True, env=env,
        )
        part = fitz.open(str(base.with_suffix(".pdf")))
        out.insert_pdf(part)
        part.close()
        total_pages = 1
    else:
        doc = open_pdf(input_path, password)
        try:
            if doc.page_count > MAX_OCR_PAGES:
                raise ValueError(f"OCR is limited to {MAX_OCR_PAGES} pages per job (document has {doc.page_count} pages). Split it first.")
            for i, pg in enumerate(doc):
                pix = pg.get_pixmap(dpi=dpi, alpha=False)
                img_p = work_dir / f"pg_{i}.png"
                pix.save(str(img_p))
                base = work_dir / f"pg_ocr_{i}"
                subprocess.run(
                    ["tesseract", str(img_p), str(base), "-l", lang, "pdf"],
                    capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS, check=True, env=env,
                )
                part = fitz.open(str(base.with_suffix(".pdf")))
                out.insert_pdf(part)
                part.close()
                total_pages += 1
        finally:
            doc.close()
    out.save(str(output_path), garbage=4, deflate=True)
    out.close()
    return {"mode": "searchable_pdf", "pages": total_pages, "lang": lang}


# ─── 21. EXTRACT IMAGES / TEXT / MARKDOWN / TABLES ───────────────────────────
def extract_images_zip(input_path: Path, output_path: Path, password: Optional[str] = None) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    seen_xrefs = set()
    count = 0
    try:
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for pi, pg in enumerate(doc):
                for ii, img in enumerate(pg.get_images(full=True)):
                    xref = img[0]
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    base = doc.extract_image(xref)
                    if not base:
                        continue
                    ext = base.get("ext", "png")
                    data = base.get("image", b"")
                    if data:
                        count += 1
                        zf.writestr(f"p{pi+1:03d}_img{ii+1:02d}_{base.get('width')}x{base.get('height')}.{ext}", data)
        if count == 0:
            raise ValueError("No embedded raster images found in this PDF.")
        return {"images_extracted": count}
    finally:
        doc.close()


def pdf_to_images_zip(
    input_path: Path,
    output_path: Path,
    fmt: str = "png",
    dpi: int = 180,
    page_range: str = "",
    quality: int = 90,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    try:
        idxs = parse_page_ranges(page_range, doc.page_count)
        if len(idxs) > MAX_PDF_IMAGE_PAGES:
            raise ValueError(f"Rendering is limited to {MAX_PDF_IMAGE_PAGES} pages per job (selected {len(idxs)}). Specify a page range.")
        fmt_l = fmt.lower().lstrip(".")
        if fmt_l == "jpeg":
            fmt_l = "jpg"
        zoom = max(0.5, min(4.5, dpi / 72.0))
        mat = fitz.Matrix(zoom, zoom)

        if fmt_l in ("tiff", "tif") and len(idxs) > 1:
            frames = []
            for idx in idxs:
                pix = doc[idx].get_pixmap(matrix=mat, alpha=False)
                frames.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            frames[0].save(output_path, format="TIFF", save_all=True, append_images=frames[1:], compression="tiff_deflate")
            return {"pages": len(idxs), "format": "tiff", "is_zip": False}

        if len(idxs) == 1 and fmt_l != "svg":
            pix = doc[idxs[0]].get_pixmap(matrix=mat, alpha=False)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            pil_fmt = "JPEG" if fmt_l == "jpg" else fmt_l.upper()
            save_kw = {"quality": quality} if pil_fmt in ("JPEG", "WEBP") else {}
            im.save(output_path, format=pil_fmt, **save_kw)
            return {"pages": 1, "format": fmt_l, "is_zip": False}

        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx in idxs:
                pg = doc[idx]
                if fmt_l == "svg":
                    svg = pg.get_svg_image()
                    zf.writestr(f"page_{idx+1:03d}.svg", svg.encode("utf-8"))
                else:
                    pix = pg.get_pixmap(matrix=mat, alpha=False)
                    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    buf = io.BytesIO()
                    pil_fmt = "JPEG" if fmt_l == "jpg" else fmt_l.upper()
                    save_kw = {"quality": quality} if pil_fmt in ("JPEG", "WEBP") else {}
                    im.save(buf, format=pil_fmt, **save_kw)
                    zf.writestr(f"page_{idx+1:03d}.{fmt_l}", buf.getvalue())
        return {"pages": len(idxs), "format": fmt_l, "is_zip": True}
    finally:
        doc.close()


def extract_tables(
    input_path: Path,
    output_path: Path,
    fmt: str = "xlsx",
    password: Optional[str] = None,
) -> Dict[str, Any]:
    doc = open_pdf(input_path, password)
    tables_found: List[Tuple[int, List[List[str]]]] = []
    try:
        for pi, pg in enumerate(doc):
            if hasattr(pg, "find_tables"):
                res = pg.find_tables()
                for tbl in (res.tables or []):
                    rows = [[("" if c is None else str(c).strip()) for c in row] for row in tbl.extract()]
                    if rows:
                        tables_found.append((pi + 1, rows))
        if not tables_found:
            # Fallback: parse whitespace/tab aligned lines
            raise ValueError("No structured tables detected in this PDF. Try 'PDF to Text / Markdown' or OCR first.")

        fmt_l = fmt.lower()
        if fmt_l == "xlsx":
            import openpyxl
            wb = openpyxl.Workbook()
            wb.remove(wb.active)
            for idx, (pgno, rows) in enumerate(tables_found, 1):
                ws = wb.create_sheet(title=f"P{pgno}_T{idx}"[:31])
                for r in rows:
                    ws.append(r)
            wb.save(str(output_path))
        elif fmt_l == "csv":
            import csv
            with open(output_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                for idx, (pgno, rows) in enumerate(tables_found, 1):
                    if idx > 1:
                        w.writerow([])
                        w.writerow([f"--- Page {pgno} Table {idx} ---"])
                    w.writerows(rows)
        elif fmt_l == "json":
            payload = [{"page": pgno, "rows": rows} for pgno, rows in tables_found]
            output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return {"tables_found": len(tables_found), "format": fmt_l}
    finally:
        doc.close()


def pdf_to_markdown(input_path: Path, password: Optional[str] = None) -> str:
    doc = open_pdf(input_path, password)
    out: List[str] = []
    try:
        for pi, pg in enumerate(doc):
            if doc.page_count > 1:
                out.append(f"\n---\n<!-- Page {pi + 1} -->\n")
            blocks = pg.get_text("dict").get("blocks", [])
            sizes: List[float] = []
            for b in blocks:
                for ln in b.get("lines", []):
                    for sp in ln.get("spans", []):
                        if sp.get("text", "").strip():
                            sizes.append(round(float(sp.get("size", 11)), 1))
            body_size = sorted(sizes)[len(sizes) // 2] if sizes else 11.0
            for b in blocks:
                if b.get("type") != 0:
                    continue
                para_parts = []
                max_sz = 0.0
                for ln in b.get("lines", []):
                    txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    if txt:
                        para_parts.append(txt)
                        for sp in ln.get("spans", []):
                            max_sz = max(max_sz, float(sp.get("size", 0)))
                text = " ".join(para_parts).strip()
                if not text:
                    continue
                if max_sz >= body_size * 1.65:
                    out.append(f"# {text}\n")
                elif max_sz >= body_size * 1.32:
                    out.append(f"## {text}\n")
                elif max_sz >= body_size * 1.15 and len(text) < 120:
                    out.append(f"### {text}\n")
                else:
                    out.append(f"{text}\n")
        return "\n".join(out).strip() + "\n"
    finally:
        doc.close()


# ─── 22. COMPARE TWO PDFs (Visual Diff Overlay + Text Diff!) ─────────────────
def compare_pdfs(
    path_a: Path,
    path_b: Path,
    output_path: Path,
    password_a: Optional[str] = None,
    password_b: Optional[str] = None,
) -> Dict[str, Any]:
    import difflib

    doc_a = open_pdf(path_a, password_a)
    doc_b = open_pdf(path_b, password_b)
    out = fitz.open()
    try:
        max_pages = max(doc_a.page_count, doc_b.page_count)
        if max_pages > MAX_COMPARE_PAGES:
            raise ValueError(f"Comparison is limited to {MAX_COMPARE_PAGES} pages (max provided: {max_pages}).")
        changed_pages = 0
        text_a_all = []
        text_b_all = []

        for i in range(max_pages):
            has_a = i < doc_a.page_count
            has_b = i < doc_b.page_count
            if has_a:
                text_a_all.append(f"--- Page {i+1} ---\n" + (doc_a[i].get_text("text") or ""))
            if has_b:
                text_b_all.append(f"--- Page {i+1} ---\n" + (doc_b[i].get_text("text") or ""))

            if has_a and has_b:
                pa = doc_a[i].get_pixmap(dpi=120, alpha=False)
                pb = doc_b[i].get_pixmap(dpi=120, alpha=False)
                ia = Image.frombytes("RGB", (pa.width, pa.height), pa.samples)
                ib = Image.frombytes("RGB", (pb.width, pb.height), pb.samples)
                w, h = max(ia.width, ib.width), max(ia.height, ib.height)
                ca = Image.new("RGB", (w, h), (255, 255, 255))
                cb = Image.new("RGB", (w, h), (255, 255, 255))
                ca.paste(ia, (0, 0))
                cb.paste(ib, (0, 0))
                diff = ImageChops.difference(ca, cb)
                is_diff = diff.getbbox() is not None
                if is_diff:
                    changed_pages += 1
                # Tint changed pixels vermilion against faded document B
                gray_b = ImageOps.grayscale(cb).convert("RGB")
                faded = Image.blend(gray_b, Image.new("RGB", (w, h), (255, 255, 255)), 0.35)
                mask = ImageOps.grayscale(diff).point(lambda x: 220 if x > 18 else 0)
                highlight = Image.new("RGB", (w, h), (214, 59, 37))
                overlay = Image.composite(highlight, faded, mask)
                # Side-by-side: original B vs highlighted diff
                buf = io.BytesIO()
                overlay.save(buf, format="PNG")
                np = out.new_page(width=max(doc_a[i].rect.width, doc_b[i].rect.width), height=max(doc_a[i].rect.height, doc_b[i].rect.height))
                np.insert_image(np.rect, stream=buf.getvalue())
            elif has_b:
                changed_pages += 1
                out.insert_pdf(doc_b, from_page=i, to_page=i)
            else:
                changed_pages += 1
                out.insert_pdf(doc_a, from_page=i, to_page=i)

        out.save(str(output_path), garbage=4, deflate=True)

        udiff = list(
            difflib.unified_diff(
                "\n".join(text_a_all).splitlines(),
                "\n".join(text_b_all).splitlines(),
                fromfile=path_a.name,
                tofile=path_b.name,
                lineterm="",
                n=2,
            )
        )
        return {
            "pages_a": doc_a.page_count,
            "pages_b": doc_b.page_count,
            "changed_pages": changed_pages,
            "text_diff_lines": udiff[:250],
            "identical": changed_pages == 0 and len(udiff) == 0,
        }
    finally:
        out.close()
        doc_a.close()
        doc_b.close()


# ─── 23. IMAGES TO PDF ───────────────────────────────────────────────────────
def images_to_pdf(
    image_paths: List[Path],
    output_path: Path,
    page_size: str = "a4",
    orientation: str = "auto",
    margin_mm: float = 8.0,
    quality: int = 88,
    fit_mode: str = "contain",
) -> Dict[str, Any]:
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass

    out = fitz.open()
    pad = margin_mm * 72.0 / 25.4
    try:
        for p in image_paths:
            ext = detect_extension(p.name)
            if ext == "svg":
                import cairosvg
                svg_bytes = sanitize_svg_bytes(p.read_bytes())
                pdf_bytes = cairosvg.svg2pdf(bytestring=svg_bytes, unsafe=False)
                sub = fitz.open(stream=pdf_bytes, filetype="pdf")
                out.insert_pdf(sub)
                sub.close()
                continue
            with Image.open(p) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    rgba = im.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                else:
                    im = im.convert("RGB")
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=quality, optimize=True)
                img_bytes = buf.getvalue()
                iw, ih = im.size

            if page_size.lower() == "fit":
                # Native page size matching image aspect ratio (150 dpi baseline)
                pw, ph = iw * 72.0 / 150.0 + 2 * pad, ih * 72.0 / 150.0 + 2 * pad
            else:
                bw, bh = PAGE_SIZES_PT.get(page_size.lower(), PAGE_SIZES_PT["a4"])
                if orientation == "landscape":
                    pw, ph = max(bw, bh), min(bw, bh)
                elif orientation == "portrait":
                    pw, ph = min(bw, bh), max(bw, bh)
                else:
                    pw, ph = (max(bw, bh), min(bw, bh)) if iw > ih else (min(bw, bh), max(bw, bh))

            pg = out.new_page(width=pw, height=ph)
            rect = fitz.Rect(pad, pad, max(pad + 1, pw - pad), max(pad + 1, ph - pad))
            pg.insert_image(rect, stream=img_bytes, keep_proportion=(fit_mode != "stretch"))

        out.save(str(output_path), garbage=4, deflate=True)
        return {"pages": out.page_count}
    finally:
        out.close()


# ─── 24. MARKDOWN / HTML TO STYLED PDF ───────────────────────────────────────
def markup_to_pdf(
    content: str,
    output_path: Path,
    work_dir: Path,
    source_type: str = "markdown",
    page_size: str = "a4",
) -> Dict[str, Any]:
    if source_type == "markdown":
        import markdown as md_lib
        body_html = md_lib.markdown(
            content,
            extensions=["tables", "fenced_code", "toc", "sane_lists"],
        )
        html_doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
        body {{ font-family: 'Liberation Sans', 'DejaVu Sans', sans-serif; line-height: 1.55; color: #18181c; max-width: 720px; margin: 28px auto; padding: 0 20px; font-size: 13px; }}
        h1, h2, h3 {{ font-weight: 700; margin-top: 1.3em; margin-bottom: 0.4em; letter-spacing: -0.02em; }}
        h1 {{ font-size: 24px; border-bottom: 1px solid #dedede; padding-bottom: 6px; }}
        h2 {{ font-size: 18px; }}
        code, pre {{ font-family: 'DejaVu Sans Mono', monospace; background: #f3f2ee; border-radius: 4px; }}
        code {{ padding: 1px 5px; font-size: 0.92em; }}
        pre {{ padding: 12px; overflow-x: auto; border: 1px solid #e4e2da; }}
        table {{ border-collapse: collapse; width: 100%; margin: 12px 0; }}
        th, td {{ border: 1px solid #dcdad3; padding: 6px 10px; text-align: left; }}
        th {{ background: #f3f2ee; }}
        blockquote {{ border-left: 3px solid #d63b25; margin: 12px 0; padding: 4px 14px; color: #52525c; }}
        </style></head><body>{body_html}</body></html>"""
    else:
        html_doc = content if "<html" in content.lower() else f"<!doctype html><html><head><meta charset='utf-8'></head><body>{content}</body></html>"

    # Strip scripts, embeds, event handlers, and all external/file URLs (blocks IMDS SSRF & LFI)
    html_doc = sanitize_html_for_render(html_doc)

    html_file = work_dir / "input.html"
    html_file.write_text(html_doc, encoding="utf-8")

    lo = find_libreoffice_bin()
    if lo:
        out_dir = work_dir / "lo_out"
        out_dir.mkdir(exist_ok=True)
        lo_prof = work_dir / "lo_prof_html"
        write_safe_lo_profile(lo_prof)
        subprocess.run(
            [
                lo, f"-env:UserInstallation=file://{lo_prof}",
                "--headless", "--norestore", "--nolockcheck",
                "--convert-to", "pdf", "--outdir", str(out_dir), str(html_file),
            ],
            capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
            env=safe_subprocess_env(),
        )
        produced = out_dir / "input.pdf"
        if produced.exists():
            shutil.copy2(produced, output_path)
            d = fitz.open(str(output_path))
            pc = d.page_count
            d.close()
            return {"pages": pc, "engine": "libreoffice"}

    # Fallback: PyMuPDF Story renderer
    pw, ph = PAGE_SIZES_PT.get(page_size.lower(), PAGE_SIZES_PT["a4"])
    mediabox = fitz.Rect(0, 0, pw, ph)
    where = mediabox + (42, 42, -42, -42)
    story = fitz.Story(html=html_doc)
    writer = fitz.DocumentWriter(str(output_path))
    more = True
    pages = 0
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        pages += 1
        if pages >= 200:
            break
    writer.close()
    return {"pages": pages, "engine": "pymupdf-story"}

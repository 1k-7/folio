from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional


@dataclass
class EngineStatus:
    name: str
    available: bool
    version: str = ""
    binary: str = ""
    role: str = ""


def _probe_cmd(binary: str, args: List[str]) -> str:
    path = shutil.which(binary)
    if not path:
        return ""
    try:
        proc = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=5,
        )
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return out[0][:120] if out else "available"
    except Exception:
        return "available"


def _probe_python(mod_name: str, attr: str = "__version__") -> tuple[bool, str]:
    try:
        mod = __import__(mod_name)
        ver = getattr(mod, attr, "")
        if not ver and mod_name == "fitz":
            ver = getattr(mod, "VersionBind", "")
        return True, str(ver or "installed")
    except Exception:
        return False, ""


def detect_engines() -> Dict[str, dict]:
    engines: List[EngineStatus] = []

    # System binaries
    bin_specs = [
        ("libreoffice", ["libreoffice", "soffice"], ["--version"], "Office / OpenDocument / RTF / HTML / PDF conversion"),
        ("ghostscript", ["gs"], ["--version"], "PDF compression, optimization, repair & PDF/A prep"),
        ("tesseract", ["tesseract"], ["--version"], "OCR text recognition & searchable PDFs"),
        ("ffmpeg", ["ffmpeg"], ["-version"], "Audio & video transcoding, extraction, animated GIF"),
        ("pandoc", ["pandoc"], ["--version"], "Universal markup (MD, HTML, RST, LaTeX, EPUB, DOCX)"),
        ("qpdf", ["qpdf"], ["--version"], "Structural PDF repair, linearization & inspection"),
        ("poppler", ["pdftoppm"], ["-v"], "High-fidelity PDF rasterization & text tools"),
        ("imagemagick", ["magick", "convert"], ["-version"], "Fallback image decoding (PSD, XCF, BMP, RAW, etc.)"),
        ("p7zip", ["7z"], [], "7Z, RAR, ZIP, TAR, ISO archive operations"),
    ]
    for name, candidates, args, role in bin_specs:
        found = ""
        ver = ""
        for cand in candidates:
            p = shutil.which(cand)
            if p:
                found = cand
                ver = _probe_cmd(cand, args) if args else "installed"
                break
        engines.append(EngineStatus(name=name, available=bool(found), version=ver, binary=found, role=role))

    # Python engines
    py_specs = [
        ("pymupdf", "fitz", "__doc__", "Fast PDF rendering, redaction, signing, tables, inspection"),
        ("pikepdf", "pikepdf", "__version__", "AES-256 encryption, QPDF repair, metadata & xref control"),
        ("pypdf", "pypdf", "__version__", "PDF merging, forms, bookmarks & structural ops"),
        ("pillow", "PIL", "__version__", "Raster image processing, resizing, EXIF & format conversion"),
        ("pillow_heif", "pillow_heif", "__version__", "Apple HEIC / HEIF & AVIF image support"),
        ("pdf2docx", "pdf2docx", "__version__", "Layout-aware PDF to DOCX conversion"),
        ("cairosvg", "cairosvg", "__version__", "SVG vector to PNG / PDF / PS rendering"),
        ("pandas", "pandas", "__version__", "Spreadsheet & structured data (CSV/XLSX/JSON/YAML/SQL)"),
        ("py7zr", "py7zr", "__version__", "Pure-Python 7z archive support"),
    ]
    for name, mod, attr, role in py_specs:
        ok, ver = _probe_python(mod, attr)
        if name == "pymupdf" and ok:
            try:
                import fitz
                ver = f"PyMuPDF {fitz.pymupdf_version}" if hasattr(fitz, "pymupdf_version") else getattr(fitz, "VersionBind", "installed")
            except Exception:
                ver = "installed"
        engines.append(EngineStatus(name=name, available=ok, version=str(ver)[:80], binary="python", role=role))

    return {e.name: asdict(e) for e in engines}


def get_tesseract_langs() -> List[str]:
    if not shutil.which("tesseract"):
        return []
    try:
        proc = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=5)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return [ln for ln in lines if not ln.startswith("List of") and ln != "osd"]
    except Exception:
        return ["eng"]


def find_libreoffice_bin() -> Optional[str]:
    for c in ("libreoffice", "soffice"):
        p = shutil.which(c)
        if p:
            return p
    return None


def find_magick_bin() -> Optional[str]:
    for c in ("magick", "convert"):
        p = shutil.which(c)
        if p:
            return p
    return None


# Canonical format catalog — maps extension -> category
FORMAT_CATEGORIES: Dict[str, str] = {
    # PDF
    "pdf": "pdf",
    # Documents & Markup
    "docx": "document", "doc": "document", "odt": "document", "rtf": "document",
    "txt": "document", "md": "document", "markdown": "document", "html": "document",
    "htm": "document", "epub": "document", "tex": "document", "latex": "document",
    "rst": "document", "org": "document", "fb2": "document", "xml": "document",
    "wps": "document", "sxw": "document",
    # Spreadsheets & Data
    "xlsx": "spreadsheet", "xls": "spreadsheet", "ods": "spreadsheet",
    "csv": "data", "tsv": "data", "json": "data", "jsonl": "data",
    "yaml": "data", "yml": "data", "sql": "data", "parquet": "data",
    # Presentations
    "pptx": "presentation", "ppt": "presentation", "odp": "presentation",
    # Images
    "png": "image", "jpg": "image", "jpeg": "image", "webp": "image",
    "avif": "image", "heic": "image", "heif": "image", "gif": "image",
    "tiff": "image", "tif": "image", "bmp": "image", "ico": "image",
    "svg": "image", "ppm": "image", "pgm": "image", "pbm": "image",
    "tga": "image", "psd": "image", "xcf": "image", "eps": "image",
    "jp2": "image", "jxl": "image", "jfif": "image",
    # Audio
    "mp3": "audio", "wav": "audio", "flac": "audio", "aac": "audio",
    "m4a": "audio", "ogg": "audio", "opus": "audio", "wma": "audio",
    "aiff": "audio", "ac3": "audio", "amr": "audio",
    # Video
    "mp4": "video", "mkv": "video", "webm": "video", "mov": "video",
    "avi": "video", "flv": "video", "wmv": "video", "m4v": "video",
    "mpg": "video", "mpeg": "video", "3gp": "video", "ts": "video",
    # Archives
    "zip": "archive", "tar": "archive", "gz": "archive", "tgz": "archive",
    "bz2": "archive", "tbz2": "archive", "xz": "archive", "txz": "archive",
    "7z": "archive", "rar": "archive",
    # Code / plain text fallback
    "py": "text", "js": "text", "css": "text", "sh": "text", "log": "text",
    "ini": "text", "toml": "text", "cfg": "text", "env": "text", "srt": "text", "vtt": "text",
}

TARGET_FORMATS_BY_CATEGORY: Dict[str, List[dict]] = {
    "pdf": [
        {"ext": "docx", "label": "DOCX (Word)", "group": "Documents"},
        {"ext": "odt", "label": "ODT (OpenDocument)", "group": "Documents"},
        {"ext": "rtf", "label": "RTF (Rich Text)", "group": "Documents"},
        {"ext": "txt", "label": "TXT (Plain Text)", "group": "Documents"},
        {"ext": "md", "label": "Markdown (.md)", "group": "Documents"},
        {"ext": "html", "label": "HTML (Web Page)", "group": "Documents"},
        {"ext": "epub", "label": "EPUB (E-book)", "group": "Documents"},
        {"ext": "xlsx", "label": "XLSX (Tables to Excel)", "group": "Data"},
        {"ext": "csv", "label": "CSV (Tables)", "group": "Data"},
        {"ext": "json", "label": "JSON (Structured)", "group": "Data"},
        {"ext": "png", "label": "PNG (Pages as ZIP)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Pages as ZIP)", "group": "Images"},
        {"ext": "webp", "label": "WEBP (Pages as ZIP)", "group": "Images"},
        {"ext": "tiff", "label": "TIFF (Multi-page)", "group": "Images"},
        {"ext": "svg", "label": "SVG (Pages as ZIP)", "group": "Images"},
    ],
    "document": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "docx", "label": "DOCX (Word)", "group": "Documents"},
        {"ext": "odt", "label": "ODT (OpenDocument)", "group": "Documents"},
        {"ext": "rtf", "label": "RTF (Rich Text)", "group": "Documents"},
        {"ext": "html", "label": "HTML (Web Page)", "group": "Documents"},
        {"ext": "md", "label": "Markdown (.md)", "group": "Documents"},
        {"ext": "txt", "label": "TXT (Plain Text)", "group": "Documents"},
        {"ext": "epub", "label": "EPUB (E-book)", "group": "Documents"},
        {"ext": "rst", "label": "reStructuredText", "group": "Documents"},
        {"ext": "tex", "label": "LaTeX (.tex)", "group": "Documents"},
        {"ext": "png", "label": "PNG (Rendered Pages)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Rendered Pages)", "group": "Images"},
    ],
    "spreadsheet": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "xlsx", "label": "XLSX (Excel)", "group": "Spreadsheets"},
        {"ext": "ods", "label": "ODS (OpenDocument)", "group": "Spreadsheets"},
        {"ext": "csv", "label": "CSV", "group": "Data"},
        {"ext": "tsv", "label": "TSV", "group": "Data"},
        {"ext": "json", "label": "JSON", "group": "Data"},
        {"ext": "jsonl", "label": "JSONL", "group": "Data"},
        {"ext": "yaml", "label": "YAML", "group": "Data"},
        {"ext": "xml", "label": "XML", "group": "Data"},
        {"ext": "html", "label": "HTML Table", "group": "Documents"},
        {"ext": "md", "label": "Markdown Table", "group": "Documents"},
        {"ext": "sql", "label": "SQL Insert Script", "group": "Data"},
    ],
    "data": [
        {"ext": "pdf", "label": "PDF Table", "group": "PDF"},
        {"ext": "xlsx", "label": "XLSX (Excel)", "group": "Spreadsheets"},
        {"ext": "ods", "label": "ODS", "group": "Spreadsheets"},
        {"ext": "csv", "label": "CSV", "group": "Data"},
        {"ext": "tsv", "label": "TSV", "group": "Data"},
        {"ext": "json", "label": "JSON", "group": "Data"},
        {"ext": "jsonl", "label": "JSONL", "group": "Data"},
        {"ext": "yaml", "label": "YAML", "group": "Data"},
        {"ext": "xml", "label": "XML", "group": "Data"},
        {"ext": "html", "label": "HTML Table", "group": "Documents"},
        {"ext": "md", "label": "Markdown Table", "group": "Documents"},
        {"ext": "sql", "label": "SQL Insert Script", "group": "Data"},
        {"ext": "txt", "label": "TXT", "group": "Documents"},
    ],
    "presentation": [
        {"ext": "pdf", "label": "PDF Slides", "group": "PDF"},
        {"ext": "pptx", "label": "PPTX (PowerPoint)", "group": "Presentations"},
        {"ext": "odp", "label": "ODP (OpenDocument)", "group": "Presentations"},
        {"ext": "png", "label": "PNG (Slides as ZIP)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Slides as ZIP)", "group": "Images"},
        {"ext": "txt", "label": "TXT (Slide Notes/Text)", "group": "Documents"},
    ],
    "image": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "png", "label": "PNG", "group": "Images"},
        {"ext": "jpg", "label": "JPG", "group": "Images"},
        {"ext": "webp", "label": "WEBP", "group": "Images"},
        {"ext": "avif", "label": "AVIF", "group": "Images"},
        {"ext": "heic", "label": "HEIC", "group": "Images"},
        {"ext": "gif", "label": "GIF", "group": "Images"},
        {"ext": "tiff", "label": "TIFF", "group": "Images"},
        {"ext": "bmp", "label": "BMP", "group": "Images"},
        {"ext": "ico", "label": "ICO (Favicon)", "group": "Images"},
        {"ext": "tga", "label": "TGA", "group": "Images"},
        {"ext": "txt", "label": "TXT (OCR Extract)", "group": "Documents"},
        {"ext": "docx", "label": "DOCX (OCR Document)", "group": "Documents"},
    ],
    "audio": [
        {"ext": "mp3", "label": "MP3", "group": "Audio"},
        {"ext": "wav", "label": "WAV (Lossless)", "group": "Audio"},
        {"ext": "flac", "label": "FLAC (Lossless)", "group": "Audio"},
        {"ext": "m4a", "label": "M4A / AAC", "group": "Audio"},
        {"ext": "ogg", "label": "OGG (Vorbis)", "group": "Audio"},
        {"ext": "opus", "label": "OPUS", "group": "Audio"},
        {"ext": "aiff", "label": "AIFF", "group": "Audio"},
        {"ext": "ac3", "label": "AC3", "group": "Audio"},
    ],
    "video": [
        {"ext": "mp4", "label": "MP4 (H.264)", "group": "Video"},
        {"ext": "webm", "label": "WEBM (VP9)", "group": "Video"},
        {"ext": "mkv", "label": "MKV", "group": "Video"},
        {"ext": "mov", "label": "MOV", "group": "Video"},
        {"ext": "avi", "label": "AVI", "group": "Video"},
        {"ext": "flv", "label": "FLV", "group": "Video"},
        {"ext": "wmv", "label": "WMV", "group": "Video"},
        {"ext": "gif", "label": "GIF (Animated)", "group": "Images"},
        {"ext": "png", "label": "PNG (Thumbnail Frame)", "group": "Images"},
        {"ext": "mp3", "label": "MP3 (Audio Only)", "group": "Audio"},
        {"ext": "m4a", "label": "M4A (Audio Only)", "group": "Audio"},
        {"ext": "wav", "label": "WAV (Audio Only)", "group": "Audio"},
        {"ext": "flac", "label": "FLAC (Audio Only)", "group": "Audio"},
        {"ext": "opus", "label": "OPUS (Audio Only)", "group": "Audio"},
        {"ext": "ogg", "label": "OGG (Audio Only)", "group": "Audio"},
    ],
    "archive": [
        {"ext": "zip", "label": "ZIP", "group": "Archives"},
        {"ext": "tar.gz", "label": "TAR.GZ", "group": "Archives"},
        {"ext": "tar.bz2", "label": "TAR.BZ2", "group": "Archives"},
        {"ext": "tar.xz", "label": "TAR.XZ", "group": "Archives"},
        {"ext": "tar", "label": "TAR", "group": "Archives"},
        {"ext": "7z", "label": "7Z", "group": "Archives"},
        {"ext": "extract", "label": "Extract Contents (ZIP)", "group": "Archives"},
    ],
    "text": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "html", "label": "HTML", "group": "Documents"},
        {"ext": "docx", "label": "DOCX", "group": "Documents"},
        {"ext": "md", "label": "Markdown", "group": "Documents"},
        {"ext": "txt", "label": "TXT", "group": "Documents"},
        {"ext": "vtt", "label": "VTT (Subtitles)", "group": "Subtitles"},
        {"ext": "srt", "label": "SRT (Subtitles)", "group": "Subtitles"},
    ],
}


def detect_extension(filename: str) -> str:
    lower = filename.lower().strip()
    for compound in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if lower.endswith(compound):
            return compound.lstrip(".")
    if "." in lower:
        return lower.rsplit(".", 1)[-1]
    return ""


def get_category(ext: str) -> str:
    ext = ext.lower().lstrip(".")
    if ext in ("tar.gz", "tar.bz2", "tar.xz"):
        return "archive"
    return FORMAT_CATEGORIES.get(ext, "other")


def get_targets_for_ext(ext: str) -> List[dict]:
    cat = get_category(ext)
    targets = TARGET_FORMATS_BY_CATEGORY.get(cat, [])
    norm = ext.lower().lstrip(".")
    # Include PDF & ZIP as universal fallbacks for unknown formats
    out = [t for t in targets if t["ext"] != norm]
    if cat == "other":
        out = [
            {"ext": "zip", "label": "ZIP Archive", "group": "Archives"},
            {"ext": "tar.gz", "label": "TAR.GZ Archive", "group": "Archives"},
            {"ext": "7z", "label": "7Z Archive", "group": "Archives"},
        ]
    return out

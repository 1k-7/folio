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
        ("pandas", "pandas", "__version__", "Spreadsheet & structured data (CSV/XLSX/JSON/YAML/TOML/SQL)"),
        ("py7zr", "py7zr", "__version__", "Pure-Python 7z archive support"),
        ("fonttools", "fontTools", "version", "Webfont conversion (TTF / OTF / WOFF / WOFF2)"),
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
    # Documents, Technical Docs & Notebooks
    "docx": "document", "doc": "document", "odt": "document", "rtf": "document",
    "txt": "document", "md": "document", "markdown": "document", "html": "document",
    "htm": "document", "tex": "document", "latex": "document", "rst": "document",
    "org": "document", "adoc": "document", "asciidoc": "document", "mediawiki": "document",
    "textile": "document", "docbook": "document", "ipynb": "document", "typ": "document",
    "opml": "document", "man": "document", "bib": "document", "bibtex": "document",
    "wps": "document", "sxw": "document", "xml": "document", "fodt": "document",
    # Ebooks & Comics
    "epub": "ebook", "fb2": "ebook", "mobi": "ebook", "azw3": "ebook",
    "cbz": "ebook", "xps": "ebook", "oxps": "ebook",
    # Spreadsheets & Tabular Data
    "xlsx": "spreadsheet", "xlsm": "spreadsheet", "xls": "spreadsheet",
    "ods": "spreadsheet", "fods": "spreadsheet",
    "csv": "data", "tsv": "data", "json": "data", "jsonl": "data",
    "ndjson": "data", "yaml": "data", "yml": "data", "toml": "data",
    "ini": "data", "sql": "data",
    # Presentations
    "pptx": "presentation", "ppsx": "presentation", "ppt": "presentation",
    "odp": "presentation", "fodp": "presentation",
    # Images (Standard, Vector, Design, Game & RAW)
    "png": "image", "jpg": "image", "jpeg": "image", "jfif": "image",
    "webp": "image", "avif": "image", "heic": "image", "heif": "image",
    "gif": "image", "apng": "image", "tiff": "image", "tif": "image",
    "bmp": "image", "ico": "image", "icns": "image", "cur": "image",
    "svg": "image", "ppm": "image", "pgm": "image", "pbm": "image",
    "pnm": "image", "tga": "image", "psd": "image", "xcf": "image",
    "eps": "image", "ps": "image", "jp2": "image", "j2k": "image",
    "pcx": "image", "dds": "image", "hdr": "image", "wbmp": "image",
    "xbm": "image", "xpm": "image", "sgi": "image", "dpx": "image",
    "fits": "image", "miff": "image", "jxl": "image",
    "cr2": "image", "cr3": "image", "nef": "image", "arw": "image",
    "dng": "image", "raf": "image", "orf": "image", "rw2": "image",
    # Audio
    "mp3": "audio", "wav": "audio", "flac": "audio", "aac": "audio",
    "m4a": "audio", "ogg": "audio", "opus": "audio", "wma": "audio",
    "aiff": "audio", "aif": "audio", "ac3": "audio", "eac3": "audio",
    "mp2": "audio", "au": "audio", "caf": "audio", "mka": "audio",
    "voc": "audio", "amr": "audio", "alac": "audio",
    # Video
    "mp4": "video", "mkv": "video", "webm": "video", "mov": "video",
    "avi": "video", "flv": "video", "wmv": "video", "m4v": "video",
    "mpg": "video", "mpeg": "video", "ogv": "video", "3gp": "video",
    "3g2": "video", "ts": "video", "mts": "video", "m2ts": "video",
    "vob": "video", "asf": "video", "f4v": "video", "mxf": "video",
    # Subtitles
    "srt": "subtitle", "vtt": "subtitle", "ass": "subtitle",
    "ssa": "subtitle", "lrc": "subtitle", "sub": "subtitle", "sbv": "subtitle",
    # Fonts
    "ttf": "font", "otf": "font", "woff": "font", "woff2": "font",
    # Archives & Packages
    "zip": "archive", "tar": "archive", "gz": "archive", "tgz": "archive",
    "bz2": "archive", "tbz2": "archive", "xz": "archive", "txz": "archive",
    "7z": "archive", "rar": "archive", "iso": "archive", "cab": "archive",
    "cpio": "archive", "lzh": "archive", "arj": "archive",
    # Code / Plain Text
    "py": "text", "js": "text", "jsx": "text", "tsx": "text", "css": "text",
    "scss": "text", "sh": "text", "bash": "text", "log": "text", "cfg": "text",
    "env": "text", "go": "text", "rs": "text", "java": "text", "c": "text",
    "cpp": "text", "h": "text", "rb": "text", "php": "text", "swift": "text", "kt": "text",
}

TARGET_FORMATS_BY_CATEGORY: Dict[str, List[dict]] = {
    "pdf": [
        {"ext": "docx", "label": "DOCX (Word)", "group": "Documents"},
        {"ext": "odt", "label": "ODT (OpenDocument)", "group": "Documents"},
        {"ext": "rtf", "label": "RTF (Rich Text)", "group": "Documents"},
        {"ext": "txt", "label": "TXT (Plain Text)", "group": "Documents"},
        {"ext": "md", "label": "Markdown (.md)", "group": "Documents"},
        {"ext": "html", "label": "HTML (Web Page)", "group": "Documents"},
        {"ext": "rst", "label": "reStructuredText", "group": "Documents"},
        {"ext": "tex", "label": "LaTeX (.tex)", "group": "Documents"},
        {"ext": "adoc", "label": "AsciiDoc (.adoc)", "group": "Documents"},
        {"ext": "org", "label": "Org-Mode (.org)", "group": "Documents"},
        {"ext": "typ", "label": "Typst (.typ)", "group": "Documents"},
        {"ext": "pptx", "label": "PPTX (Slides)", "group": "Presentations"},
        {"ext": "epub", "label": "EPUB (E-book)", "group": "Ebooks"},
        {"ext": "fb2", "label": "FB2 (E-book)", "group": "Ebooks"},
        {"ext": "cbz", "label": "CBZ (Comic Book)", "group": "Ebooks"},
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
        {"ext": "rst", "label": "reStructuredText", "group": "Documents"},
        {"ext": "tex", "label": "LaTeX (.tex)", "group": "Documents"},
        {"ext": "adoc", "label": "AsciiDoc (.adoc)", "group": "Documents"},
        {"ext": "org", "label": "Org-Mode (.org)", "group": "Documents"},
        {"ext": "typ", "label": "Typst (.typ)", "group": "Documents"},
        {"ext": "mediawiki", "label": "MediaWiki", "group": "Documents"},
        {"ext": "textile", "label": "Textile", "group": "Documents"},
        {"ext": "docbook", "label": "DocBook XML", "group": "Documents"},
        {"ext": "man", "label": "Man Page (.man)", "group": "Documents"},
        {"ext": "ipynb", "label": "Jupyter Notebook", "group": "Documents"},
        {"ext": "epub", "label": "EPUB (E-book)", "group": "Ebooks"},
        {"ext": "fb2", "label": "FB2 (E-book)", "group": "Ebooks"},
        {"ext": "pptx", "label": "PPTX (Slides)", "group": "Presentations"},
        {"ext": "png", "label": "PNG (Rendered Pages)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Rendered Pages)", "group": "Images"},
    ],
    "ebook": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "epub", "label": "EPUB (E-book)", "group": "Ebooks"},
        {"ext": "fb2", "label": "FB2 (E-book)", "group": "Ebooks"},
        {"ext": "cbz", "label": "CBZ (Comic Book)", "group": "Ebooks"},
        {"ext": "docx", "label": "DOCX (Word)", "group": "Documents"},
        {"ext": "odt", "label": "ODT (OpenDocument)", "group": "Documents"},
        {"ext": "rtf", "label": "RTF (Rich Text)", "group": "Documents"},
        {"ext": "html", "label": "HTML (Web Page)", "group": "Documents"},
        {"ext": "md", "label": "Markdown (.md)", "group": "Documents"},
        {"ext": "txt", "label": "TXT (Plain Text)", "group": "Documents"},
        {"ext": "tex", "label": "LaTeX (.tex)", "group": "Documents"},
        {"ext": "png", "label": "PNG (Pages as ZIP)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Pages as ZIP)", "group": "Images"},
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
        {"ext": "toml", "label": "TOML", "group": "Data"},
        {"ext": "ini", "label": "INI", "group": "Data"},
        {"ext": "xml", "label": "XML", "group": "Data"},
        {"ext": "html", "label": "HTML Table", "group": "Documents"},
        {"ext": "md", "label": "Markdown Table", "group": "Documents"},
        {"ext": "sql", "label": "SQL Insert Script", "group": "Data"},
        {"ext": "txt", "label": "TXT", "group": "Documents"},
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
        {"ext": "toml", "label": "TOML", "group": "Data"},
        {"ext": "ini", "label": "INI", "group": "Data"},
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
        {"ext": "webp", "label": "WEBP (Slides as ZIP)", "group": "Images"},
        {"ext": "cbz", "label": "CBZ (Slide Pack)", "group": "Ebooks"},
        {"ext": "txt", "label": "TXT (Slide Text)", "group": "Documents"},
    ],
    "image": [
        {"ext": "pdf", "label": "PDF Document", "group": "PDF"},
        {"ext": "png", "label": "PNG", "group": "Images"},
        {"ext": "jpg", "label": "JPG", "group": "Images"},
        {"ext": "webp", "label": "WEBP", "group": "Images"},
        {"ext": "avif", "label": "AVIF", "group": "Images"},
        {"ext": "heic", "label": "HEIC", "group": "Images"},
        {"ext": "gif", "label": "GIF", "group": "Images"},
        {"ext": "apng", "label": "APNG", "group": "Images"},
        {"ext": "tiff", "label": "TIFF", "group": "Images"},
        {"ext": "bmp", "label": "BMP", "group": "Images"},
        {"ext": "ico", "label": "ICO (Favicon)", "group": "Images"},
        {"ext": "icns", "label": "ICNS (macOS Icon)", "group": "Images"},
        {"ext": "cur", "label": "CUR (Cursor)", "group": "Images"},
        {"ext": "tga", "label": "TGA", "group": "Images"},
        {"ext": "jp2", "label": "JP2 (JPEG 2000)", "group": "Images"},
        {"ext": "pcx", "label": "PCX", "group": "Images"},
        {"ext": "ppm", "label": "PPM", "group": "Images"},
        {"ext": "pgm", "label": "PGM (Grayscale)", "group": "Images"},
        {"ext": "pbm", "label": "PBM (Bitmap)", "group": "Images"},
        {"ext": "dds", "label": "DDS (Texture)", "group": "Images"},
        {"ext": "hdr", "label": "HDR (Radiance)", "group": "Images"},
        {"ext": "psd", "label": "PSD (Photoshop)", "group": "Images"},
        {"ext": "wbmp", "label": "WBMP", "group": "Images"},
        {"ext": "xbm", "label": "XBM", "group": "Images"},
        {"ext": "xpm", "label": "XPM", "group": "Images"},
        {"ext": "eps", "label": "EPS (PostScript)", "group": "Images"},
        {"ext": "txt", "label": "TXT (OCR Extract)", "group": "Documents"},
        {"ext": "docx", "label": "DOCX (OCR Document)", "group": "Documents"},
    ],
    "audio": [
        {"ext": "mp3", "label": "MP3", "group": "Audio"},
        {"ext": "wav", "label": "WAV (Lossless)", "group": "Audio"},
        {"ext": "flac", "label": "FLAC (Lossless)", "group": "Audio"},
        {"ext": "m4a", "label": "M4A / AAC", "group": "Audio"},
        {"ext": "aac", "label": "AAC (ADTS)", "group": "Audio"},
        {"ext": "alac", "label": "ALAC (Apple Lossless M4A)", "group": "Audio"},
        {"ext": "ogg", "label": "OGG (Vorbis)", "group": "Audio"},
        {"ext": "opus", "label": "OPUS", "group": "Audio"},
        {"ext": "wma", "label": "WMA", "group": "Audio"},
        {"ext": "aiff", "label": "AIFF (Lossless)", "group": "Audio"},
        {"ext": "ac3", "label": "AC3 (Dolby Digital)", "group": "Audio"},
        {"ext": "eac3", "label": "EAC3 (Dolby Digital+)", "group": "Audio"},
        {"ext": "mp2", "label": "MP2", "group": "Audio"},
        {"ext": "au", "label": "AU", "group": "Audio"},
        {"ext": "caf", "label": "CAF (Core Audio)", "group": "Audio"},
        {"ext": "mka", "label": "MKA (Matroska Audio)", "group": "Audio"},
        {"ext": "voc", "label": "VOC", "group": "Audio"},
    ],
    "video": [
        {"ext": "mp4", "label": "MP4 (H.264)", "group": "Video"},
        {"ext": "webm", "label": "WEBM (VP9)", "group": "Video"},
        {"ext": "mkv", "label": "MKV", "group": "Video"},
        {"ext": "mov", "label": "MOV", "group": "Video"},
        {"ext": "avi", "label": "AVI", "group": "Video"},
        {"ext": "flv", "label": "FLV", "group": "Video"},
        {"ext": "wmv", "label": "WMV", "group": "Video"},
        {"ext": "m4v", "label": "M4V", "group": "Video"},
        {"ext": "mpg", "label": "MPG (MPEG-2)", "group": "Video"},
        {"ext": "ogv", "label": "OGV (Theora)", "group": "Video"},
        {"ext": "3gp", "label": "3GP (Mobile)", "group": "Video"},
        {"ext": "ts", "label": "TS (MPEG-TS)", "group": "Video"},
        {"ext": "vob", "label": "VOB (DVD)", "group": "Video"},
        {"ext": "asf", "label": "ASF", "group": "Video"},
        {"ext": "mxf", "label": "MXF (Broadcast)", "group": "Video"},
        {"ext": "gif", "label": "GIF (Animated)", "group": "Images"},
        {"ext": "webp", "label": "WEBP (Animated)", "group": "Images"},
        {"ext": "apng", "label": "APNG (Animated)", "group": "Images"},
        {"ext": "png", "label": "PNG (Thumbnail Frame)", "group": "Images"},
        {"ext": "jpg", "label": "JPG (Thumbnail Frame)", "group": "Images"},
        {"ext": "mp3", "label": "MP3 (Audio Only)", "group": "Audio"},
        {"ext": "m4a", "label": "M4A (Audio Only)", "group": "Audio"},
        {"ext": "aac", "label": "AAC (Audio Only)", "group": "Audio"},
        {"ext": "wav", "label": "WAV (Audio Only)", "group": "Audio"},
        {"ext": "flac", "label": "FLAC (Audio Only)", "group": "Audio"},
        {"ext": "opus", "label": "OPUS (Audio Only)", "group": "Audio"},
        {"ext": "ogg", "label": "OGG (Audio Only)", "group": "Audio"},
        {"ext": "wma", "label": "WMA (Audio Only)", "group": "Audio"},
        {"ext": "ac3", "label": "AC3 (Audio Only)", "group": "Audio"},
    ],
    "subtitle": [
        {"ext": "srt", "label": "SRT (SubRip)", "group": "Subtitles"},
        {"ext": "vtt", "label": "VTT (WebVTT)", "group": "Subtitles"},
        {"ext": "ass", "label": "ASS (SubStation Alpha)", "group": "Subtitles"},
        {"ext": "ssa", "label": "SSA", "group": "Subtitles"},
        {"ext": "lrc", "label": "LRC (Lyrics)", "group": "Subtitles"},
        {"ext": "txt", "label": "TXT (Transcript)", "group": "Documents"},
    ],
    "font": [
        {"ext": "woff2", "label": "WOFF2 (Webfont)", "group": "Fonts"},
        {"ext": "woff", "label": "WOFF (Webfont)", "group": "Fonts"},
        {"ext": "ttf", "label": "TTF (TrueType)", "group": "Fonts"},
        {"ext": "otf", "label": "OTF (OpenType)", "group": "Fonts"},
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
        {"ext": "epub", "label": "EPUB", "group": "Ebooks"},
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
    out = [t for t in targets if t["ext"] != norm]
    if cat == "other":
        out = [
            {"ext": "zip", "label": "ZIP Archive", "group": "Archives"},
            {"ext": "tar.gz", "label": "TAR.GZ Archive", "group": "Archives"},
            {"ext": "7z", "label": "7Z Archive", "group": "Archives"},
        ]
    return out

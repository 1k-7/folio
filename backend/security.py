"""
Defensive security & resource-safety helpers for Convert (Folio).
Designed for open public self-hosting on strict cloud hosts (e.g. Oracle Cloud Free Tier):
blocks SSRF (incl. 169.254.169.254 IMDS), local file inclusion, XXE, ReDoS,
archive bombs, symlink escapes, argument injection, and unbounded disk/CPU usage.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import config

# Limits for archive extraction & processing
MAX_ARCHIVE_FILES = int(getattr(config, "MAX_ARCHIVE_FILES", 1000))
MAX_ARCHIVE_UNCOMPRESSED_BYTES = int(getattr(config, "MAX_ARCHIVE_UNCOMPRESSED_MB", 500)) * 1024 * 1024
MAX_ARCHIVE_RATIO = 50.0
MAX_BATCH_FILES = 50
MAX_PIPELINE_STEPS = 10
MAX_OCR_PAGES = 50
MAX_PDF_IMAGE_PAGES = 100
MAX_COMPARE_PAGES = 80
MAX_DATA_URL_BYTES = 5 * 1024 * 1024  # 5 MB decoded image overlay cap

# Allowed formats for explicit validation
SAFE_AUDIO_BITRATES = re.compile(r"^\d{2,3}k$")
SAFE_TIME_RE = re.compile(r"^\d{1,3}(:\d{1,2}){0,2}(\.\d{1,3})?$")
SAFE_SAMPLE_RATES = {8000, 11025, 16000, 22050, 24000, 32000, 44100, 48000, 96000}
SAFE_TESS_LANG_RE = re.compile(r"^[a-z]{3}(_[a-z]+)?(\+[a-z]{3}(_[a-z]+)?)*$")

# Active content extensions that must never be served inline from the app origin
ACTIVE_INLINE_EXTS = {"html", "htm", "xhtml", "svg", "svgz", "xml", "xsl", "js", "mjs", "css", "swf"}

# Strip dangerous HTML tags and external resource references before LibreOffice/PyMuPDF rendering
_DANGEROUS_TAG_RE = re.compile(
    r"<\s*(script|iframe|frame|frameset|object|embed|applet|base|form|input|button|textarea|select)\b[^>]*>.*?<\s*/\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_DANGEROUS_SELF_TAG_RE = re.compile(
    r"<\s*(script|iframe|frame|object|embed|applet|base|link|meta)\b[^>]*/?\s*>",
    re.IGNORECASE | re.DOTALL,
)
_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_EXT_ATTR_URL_RE = re.compile(
    r"""(\b(?:src|href|xlink:href|action|formaction|poster|data|background)\s*=\s*)(["']?)\s*(?:https?|ftp|file|php|expect|gopher|jar|dict|ldap|javascript|vbscript)\s*:[^"'\s>]*\2""",
    re.IGNORECASE,
)
_CSS_EXT_URL_RE = re.compile(
    r"""url\(\s*["']?\s*(?:https?|ftp|file|php|expect|gopher|jar|dict|ldap)\s*:[^)]*\)""",
    re.IGNORECASE,
)
_CSS_IMPORT_RE = re.compile(r"@import\b[^;]*;", re.IGNORECASE)

# XML / SVG entity bomb / external DTD blocker
_XML_DOCTYPE_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b[^>]*(\[.*?\])?\s*>", re.IGNORECASE | re.DOTALL)

# Nested quantifier heuristic to block obvious ReDoS patterns in user-supplied regexes
_REDOS_HEURISTIC_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")

# Server path redactor for error messages
_PATH_SCRUB_RE = re.compile(r"/(?:data|app|tmp|home|root|etc|var|usr|opt)/[^\s:'\",;]+")


def sanitize_html_for_render(html: str) -> str:
    """Neutralize scripts, embeds, event handlers, and all external/file URLs before PDF rendering."""
    if not html:
        return ""
    out = _DANGEROUS_TAG_RE.sub("", html)
    out = _DANGEROUS_SELF_TAG_RE.sub("", out)
    out = _EVENT_ATTR_RE.sub("", out)
    out = _CSS_IMPORT_RE.sub("", out)
    out = _CSS_EXT_URL_RE.sub("none", out)
    out = _EXT_ATTR_URL_RE.sub(r'\1""', out)
    return out


def sanitize_svg_bytes(raw: bytes) -> bytes:
    """Strip DOCTYPE/ENTITY declarations, scripts, event handlers, and external URLs from SVG."""
    text = raw.decode("utf-8", errors="replace")
    text = _XML_DOCTYPE_RE.sub("", text)
    text = _DANGEROUS_TAG_RE.sub("", text)
    text = _DANGEROUS_SELF_TAG_RE.sub("", text)
    text = _EVENT_ATTR_RE.sub("", text)
    text = _CSS_IMPORT_RE.sub("", text)
    text = _CSS_EXT_URL_RE.sub("none", text)
    text = _EXT_ATTR_URL_RE.sub(r'\1""', text)
    return text.encode("utf-8")


def write_safe_lo_profile(profile_dir: Path) -> Path:
    """Create an isolated LibreOffice profile that disables macros and automatic external links."""
    user_dir = profile_dir / "user"
    user_dir.mkdir(parents=True, exist_ok=True)
    xcu = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  </item>
  <item oor:path="/org.openoffice.Office.Calc/Content/Update">
    <prop oor:name="Link" oor:op="fuse"><value>1</value></prop>
  </item>
  <item oor:path="/org.openoffice.Office.Writer/Content/Update">
    <prop oor:name="Link" oor:op="fuse"><value>1</value></prop>
  </item>
  <item oor:path="/org.openoffice.Office.Common/Cache">
    <prop oor:name="DrawingEngine" oor:op="fuse"><value>0</value></prop>
  </item>
</oor:items>
"""
    (user_dir / "registrymodifications.xcu").write_text(xcu, encoding="utf-8")
    return profile_dir


def safe_parse_xml_to_df(src: Path):
    """Parse XML safely without external entity expansion, DTD loading, or network access."""
    import lxml.etree as ET
    import pandas as pd

    if src.stat().st_size > 25 * 1024 * 1024:
        raise ValueError("XML file exceeds the 25 MB structured parsing limit.")
    raw = src.read_bytes()
    if b"<!ENTITY" in raw.upper() or b"<!DOCTYPE" in raw.upper():
        raise ValueError("XML containing DOCTYPE/ENTITY declarations is blocked for security.")
    parser = ET.XMLParser(
        resolve_entities=False,
        no_network=True,
        dtd_validation=False,
        load_dtd=False,
        huge_tree=False,
    )
    root = ET.fromstring(raw, parser=parser)
    rows: List[Dict[str, str]] = []
    children = list(root)
    if not children:
        rows.append({root.tag.split("}")[-1]: (root.text or "").strip()})
    else:
        for child in children[:25000]:
            sub = list(child)
            if sub:
                row = {}
                for k, v in child.attrib.items():
                    row[k.split("}")[-1]] = v
                for s in sub:
                    row[s.tag.split("}")[-1]] = (s.text or "").strip()
                rows.append(row)
            else:
                row = {k.split("}")[-1]: v for k, v in child.attrib.items()}
                row[child.tag.split("}")[-1]] = (child.text or "").strip()
                rows.append(row)
    return pd.DataFrame(rows or [{"value": ""}])


def validate_safe_regex(pattern: str) -> re.Pattern:
    """Validate user-supplied redaction regex against obvious ReDoS patterns."""
    pat = (pattern or "").strip()
    if len(pat) > 120:
        raise ValueError("Custom regex must be 120 characters or fewer.")
    if _REDOS_HEURISTIC_RE.search(pat):
        raise ValueError("Custom regex contains nested quantifiers and was rejected for safety.")
    try:
        return re.compile(pat, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"Invalid regular expression: {exc}")


def validate_media_options(options: Dict[str, Any]) -> Dict[str, Any]:
    """Validate FFmpeg option values to prevent flag or filtergraph injection."""
    clean: Dict[str, Any] = {}
    if options.get("start_time"):
        s = str(options["start_time"]).strip()
        if not SAFE_TIME_RE.match(s):
            raise ValueError("Invalid start_time format (use SS or HH:MM:SS).")
        clean["start_time"] = s
    if options.get("end_time"):
        s = str(options["end_time"]).strip()
        if not SAFE_TIME_RE.match(s):
            raise ValueError("Invalid end_time format (use SS or HH:MM:SS).")
        clean["end_time"] = s
    if options.get("audio_bitrate"):
        br = str(options["audio_bitrate"]).strip().lower()
        if not SAFE_AUDIO_BITRATES.match(br):
            br = "192k"
        br_num = max(32, min(512, int(br[:-1])))
        clean["audio_bitrate"] = f"{br_num}k"
    else:
        clean["audio_bitrate"] = "192k"
    if options.get("sample_rate"):
        try:
            sr = int(options["sample_rate"])
            if sr in SAFE_SAMPLE_RATES:
                clean["sample_rate"] = sr
        except (TypeError, ValueError):
            pass
    if options.get("fps") not in (None, ""):
        clean["fps"] = max(1, min(30, int(options["fps"])))
    else:
        clean["fps"] = 12
    if options.get("max_width") not in (None, ""):
        clean["max_width"] = max(16, min(3840, int(options["max_width"])))
    else:
        clean["max_width"] = None
    if options.get("crf") not in (None, ""):
        clean["crf"] = max(16, min(45, int(options["crf"])))
    else:
        clean["crf"] = 24
    return clean


def validate_tesseract_lang(lang: str, installed: Iterable[str]) -> str:
    raw = (lang or "eng").strip().lower()
    if not SAFE_TESS_LANG_RE.match(raw):
        raise ValueError("Invalid OCR language code.")
    inst_set = set(installed or ["eng"])
    parts = raw.split("+")
    for p in parts:
        if p not in inst_set:
            raise ValueError(f"OCR language '{p}' is not installed on this server.")
    return "+".join(parts)


def is_safe_subpath(root: Path, candidate: Path) -> bool:
    try:
        return candidate.resolve().is_relative_to(root.resolve())
    except Exception:
        return False


def scrub_error_message(msg: str, max_len: int = 320) -> str:
    cleaned = _PATH_SCRUB_RE.sub("[path]", str(msg or "Internal processing error"))
    cleaned = " ".join(cleaned.splitlines()).strip()
    return cleaned[:max_len] or "Internal processing error"


def get_dir_size_bytes(directory: Path) -> int:
    total = 0
    try:
        for entry in directory.rglob("*"):
            if entry.is_file() and not entry.is_symlink():
                try:
                    total += entry.stat().st_size
                except OSError:
                    pass
    except Exception:
        pass
    return total


def check_storage_quota(additional_bytes: int = 0) -> None:
    """Prevent unbounded disk exhaustion on the VPS storage volume."""
    max_mb = int(getattr(config, "MAX_TOTAL_STORAGE_MB", 4096))
    if max_mb <= 0:
        return
    used = get_dir_size_bytes(config.STORAGE_ROOT)
    if used + additional_bytes > max_mb * 1024 * 1024:
        raise RuntimeError(
            "Server temporary storage quota is currently full. Please retry shortly as old files auto-delete."
        )
    # Also ensure at least 1 GB free on the underlying filesystem
    try:
        free = shutil.disk_usage(config.STORAGE_ROOT).free
        if free < 1024 * 1024 * 1024:
            raise RuntimeError("Server disk space is temporarily low. Please retry shortly.")
    except OSError:
        pass


def safe_subprocess_env() -> Dict[str, str]:
    """Minimal clean env passed to untrusted file conversion subprocesses."""
    import os
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": str(config.TMP_DIR),
        "MAGICK_TIME_LIMIT": "45",
        "MAGICK_MEMORY_LIMIT": "256MiB",
        "MAGICK_DISK_LIMIT": "512MiB",
    }
    return env

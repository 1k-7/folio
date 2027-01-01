from __future__ import annotations

import json
import mimetypes
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CACHE_DIR, FILE_TTL_SECONDS, OUTPUT_DIR, TMP_DIR, UPLOAD_DIR
from .engines import detect_extension, get_category, get_targets_for_ext

try:
    import magic as _magic  # type: ignore
except Exception:
    _magic = None

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_filename(name: str, fallback: str = "file") -> str:
    base = Path(name or fallback).name
    base = _SAFE_NAME_RE.sub("_", base).strip(" ._-")
    if not base:
        base = fallback
    if len(base) > 160:
        ext = detect_extension(base)
        stem = base[: 150 - len(ext)]
        base = f"{stem}.{ext}" if ext else stem
    return base


def detect_mime(path: Path, filename: str) -> str:
    if _magic is not None:
        try:
            m = _magic.from_file(str(path), mime=True)
            if m and m != "application/octet-stream":
                return m
        except Exception:
            pass
    guess, _ = mimetypes.guess_type(filename)
    return guess or "application/octet-stream"


def _meta_path(file_id: str, kind: str = "upload") -> Path:
    root = UPLOAD_DIR if kind == "upload" else OUTPUT_DIR
    return root / f"{file_id}.meta.json"


def _validate_id(file_id: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{16,32}", file_id):
        raise ValueError("Invalid file identifier")
    return file_id


def inspect_file_metadata(path: Path, ext: str, category: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    if category == "pdf":
        try:
            import fitz

            doc = fitz.open(str(path))
            info["encrypted"] = bool(doc.is_encrypted)
            info["needs_pass"] = bool(doc.needs_pass)
            if not doc.needs_pass:
                info["page_count"] = doc.page_count
                if doc.page_count > 0:
                    rect = doc[0].rect
                    info["width_pt"] = round(rect.width, 1)
                    info["height_pt"] = round(rect.height, 1)
                    info["width_mm"] = round(rect.width * 25.4 / 72.0, 1)
                    info["height_mm"] = round(rect.height * 25.4 / 72.0, 1)
                meta = doc.metadata or {}
                if meta.get("title"):
                    info["title"] = meta["title"]
                if meta.get("author"):
                    info["author"] = meta["author"]
                toc = doc.get_toc() or []
                info["bookmark_count"] = len(toc)
                try:
                    info["form_fields"] = sum(1 for p in doc for _ in (p.widgets() or []))
                except Exception:
                    info["form_fields"] = 0
            doc.close()
        except Exception as exc:
            info["inspect_error"] = str(exc)[:200]

    elif category == "image":
        try:
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = 40_000_000
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except Exception:
                pass
            with Image.open(path) as img:
                info["width"] = img.width
                info["height"] = img.height
                info["mode"] = img.mode
                info["frames"] = getattr(img, "n_frames", 1)
        except Exception:
            pass

    elif category == "spreadsheet" or ext in ("csv", "tsv"):
        try:
            if ext == "xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                info["sheets"] = wb.sheetnames[:25]
                wb.close()
            elif ext in ("csv", "tsv"):
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = sum(1 for _ in f)
                info["rows"] = max(0, lines - 1)
        except Exception:
            pass

    elif category == "document" and ext == "docx":
        try:
            from docx import Document
            doc = Document(str(path))
            info["paragraphs"] = len(doc.paragraphs)
            info["tables"] = len(doc.tables)
        except Exception:
            pass

    elif category == "presentation" and ext == "pptx":
        try:
            from pptx import Presentation
            prs = Presentation(str(path))
            info["slides"] = len(prs.slides)
        except Exception:
            pass

    elif category == "archive":
        try:
            if ext == "zip" and zipfile.is_zipfile(path):
                with zipfile.ZipFile(path, "r") as zf:
                    names = zf.namelist()
                    info["entries"] = len(names)
                    info["sample_entries"] = names[:8]
        except Exception:
            pass

    elif category in ("audio", "video"):
        if shutil.which("ffprobe"):
            import subprocess
            from .security import safe_subprocess_env
            try:
                proc = subprocess.run(
                    [
                        "ffprobe", "-v", "quiet",
                        "-protocol_whitelist", "file,pipe",
                        "-print_format", "json",
                        "-show_format", "-show_streams", str(path),
                    ],
                    capture_output=True, text=True, timeout=6,
                    env=safe_subprocess_env(),
                )
                if proc.returncode == 0:
                    data = json.loads(proc.stdout or "{}")
                    fmt = data.get("format", {})
                    if fmt.get("duration"):
                        info["duration_s"] = round(float(fmt["duration"]), 2)
                    if fmt.get("bit_rate"):
                        info["bitrate_kbps"] = round(int(fmt["bit_rate"]) / 1000)
                    for st in data.get("streams", []):
                        if st.get("codec_type") == "video" and not info.get("width"):
                            info["width"] = st.get("width")
                            info["height"] = st.get("height")
                            info["video_codec"] = st.get("codec_name")
                        elif st.get("codec_type") == "audio" and not info.get("audio_codec"):
                            info["audio_codec"] = st.get("codec_name")
                            info["sample_rate"] = st.get("sample_rate")
            except Exception:
                pass

    return info


def register_file(
    src_path: Path,
    original_name: str,
    kind: str = "upload",
    extra: Optional[Dict[str, Any]] = None,
    move: bool = False,
) -> Dict[str, Any]:
    file_id = uuid.uuid4().hex[:24]
    clean_name = sanitize_filename(original_name, fallback="document")
    ext = detect_extension(clean_name)
    category = get_category(ext)
    root = UPLOAD_DIR if kind == "upload" else OUTPUT_DIR
    dest = root / f"{file_id}{('.' + ext) if ext else ''}"
    if move:
        shutil.move(str(src_path), str(dest))
    else:
        shutil.copy2(str(src_path), str(dest))

    size = dest.stat().st_size
    mime = detect_mime(dest, clean_name)
    meta_info = inspect_file_metadata(dest, ext, category)

    record: Dict[str, Any] = {
        "id": file_id,
        "kind": kind,
        "name": clean_name,
        "ext": ext,
        "category": category,
        "mime": mime,
        "size": size,
        "path": str(dest),
        "created_at": time.time(),
        "meta": meta_info,
        "targets": get_targets_for_ext(ext),
    }
    if extra:
        record.update(extra)

    _meta_path(file_id, kind).write_text(json.dumps(record), encoding="utf-8")
    return public_record(record)


def get_record(file_id: str, kind: Optional[str] = None) -> Dict[str, Any]:
    fid = _validate_id(file_id)
    candidates = [kind] if kind else ["upload", "output"]
    for k in candidates:
        mp = _meta_path(fid, k)
        if mp.exists():
            data = json.loads(mp.read_text(encoding="utf-8"))
            if Path(data["path"]).exists():
                return data
    raise FileNotFoundError(f"File {fid} not found or expired")


def refresh_record_metadata(file_id: str, password: Optional[str] = None) -> Dict[str, Any]:
    rec = get_record(file_id)
    return rec


def public_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in rec.items() if k != "path"}


def list_records(kind: str = "output", limit: int = 50) -> List[Dict[str, Any]]:
    root = UPLOAD_DIR if kind == "upload" else OUTPUT_DIR
    out: List[Dict[str, Any]] = []
    for mp in sorted(root.glob("*.meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            if Path(data["path"]).exists():
                out.append(public_record(data))
            if len(out) >= limit:
                break
        except Exception:
            continue
    return out


def delete_record(file_id: str) -> bool:
    from .security import is_safe_subpath
    fid = _validate_id(file_id)
    deleted = False
    for k, root in (("upload", UPLOAD_DIR), ("output", OUTPUT_DIR)):
        mp = _meta_path(fid, k)
        if mp.exists():
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
                p = Path(data.get("path", ""))
                if p.exists() and is_safe_subpath(root, p):
                    p.unlink(missing_ok=True)
            except Exception:
                pass
            mp.unlink(missing_ok=True)
            deleted = True
    # Remove cached renders
    cache_sub = CACHE_DIR / fid
    if cache_sub.exists() and is_safe_subpath(CACHE_DIR, cache_sub):
        shutil.rmtree(cache_sub, ignore_errors=True)
    return deleted


def create_temp_work_dir(prefix: str = "job_") -> Path:
    d = TMP_DIR / f"{prefix}{uuid.uuid4().hex[:12]}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_expired_files(ttl_seconds: int = FILE_TTL_SECONDS) -> int:
    from .security import is_safe_subpath
    now = time.time()
    removed = 0
    for root in (UPLOAD_DIR, OUTPUT_DIR):
        for mp in root.glob("*.meta.json"):
            try:
                if now - mp.stat().st_mtime > ttl_seconds:
                    data = json.loads(mp.read_text(encoding="utf-8"))
                    p = Path(data.get("path", ""))
                    if p.exists() and is_safe_subpath(root, p):
                        p.unlink(missing_ok=True)
                    mp.unlink(missing_ok=True)
                    removed += 1
                    cache_sub = CACHE_DIR / data.get("id", "_none_")
                    if cache_sub.exists() and is_safe_subpath(CACHE_DIR, cache_sub):
                        shutil.rmtree(cache_sub, ignore_errors=True)
            except Exception:
                continue
    for d in TMP_DIR.iterdir():
        try:
            if d.is_dir() and not d.is_symlink() and now - d.stat().st_mtime > 1800:
                shutil.rmtree(d, ignore_errors=True)
        except Exception:
            continue
    for d in CACHE_DIR.iterdir():
        try:
            if d.is_dir() and not d.is_symlink() and now - d.stat().st_mtime > ttl_seconds:
                shutil.rmtree(d, ignore_errors=True)
        except Exception:
            continue
    return removed

from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import shutil
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .convert_ops import convert_universal, pack_directory_to_archive
from .engines import (
    FORMAT_CATEGORIES,
    TARGET_FORMATS_BY_CATEGORY,
    detect_engines,
    detect_extension,
    get_category,
    get_tesseract_langs,
)
from .pdf_ops import (
    REDACTION_PATTERNS,
    add_header_footer,
    add_page_numbers,
    apply_overlays,
    compare_pdfs,
    compress_pdf,
    convert_pdf_color,
    crop_pdf,
    extract_images_zip,
    extract_tables,
    fill_pdf_form,
    flatten_pdf,
    get_pdf_info_full,
    images_to_pdf,
    interleave_pdfs,
    markup_to_pdf,
    merge_pdfs,
    nup_pdf,
    ocr_pdf,
    organize_pdf,
    pdf_to_images_zip,
    pdf_to_markdown,
    protect_pdf,
    redact_pdf,
    repair_pdf,
    render_page_png,
    resize_pdf_pages,
    sanitize_pdf,
    split_pdf,
    unlock_pdf,
    update_metadata_and_toc,
    watermark_pdf,
)
from .pipeline import execute_pipeline
from .sample_gen import generate_sample_pdf
from .security import (
    ACTIVE_INLINE_EXTS,
    MAX_BATCH_FILES,
    MAX_DATA_URL_BYTES,
    check_storage_quota,
    scrub_error_message,
)
from .storage import (
    cleanup_expired_files,
    create_temp_work_dir,
    delete_record,
    get_record,
    list_records,
    register_file,
    sanitize_filename,
)

security = HTTPBasic(auto_error=False)


def _check_auth(credentials: Optional[HTTPBasicCredentials] = Depends(security)) -> None:
    if not config.ENABLE_AUTH:
        return
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Convert"'},
        )
    ok_user = secrets.compare_digest(credentials.username, config.BASIC_USER)
    ok_pass = secrets.compare_digest(credentials.password, config.BASIC_PASS)
    if not (ok_user and ok_pass):
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": 'Basic realm="Convert"'},
        )


async def _cleanup_loop() -> None:
    while True:
        try:
            cleanup_expired_files()
        except Exception:
            pass
        await asyncio.sleep(config.CLEANUP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(
    title=config.APP_NAME,
    description="Self-hosted PDF & Universal File Workbench",
    version="1.0.0",
    lifespan=lifespan,
    dependencies=[Depends(_check_auth)],
)

from .ratelimit import rate_limit_middleware

app.middleware("http")(rate_limit_middleware)


@app.middleware("http")
async def _security_and_cache_middleware(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    return response


def _wrap_output(
    out_path: Path,
    download_name: str,
    started_at: float,
    operation: str,
    source_bytes: int,
    details: Dict[str, Any],
) -> Dict[str, Any]:
    rec = register_file(
        out_path,
        download_name,
        kind="output",
        extra={
            "operation": operation,
            "source_bytes": source_bytes,
            "elapsed_ms": round((time.perf_counter() - started_at) * 1000),
            "details": details,
        },
        move=True,
    )
    out_sz = rec["size"]
    rec["delta_bytes"] = out_sz - source_bytes
    rec["delta_pct"] = round((1 - out_sz / max(1, source_bytes)) * 100, 1) if source_bytes > 0 else 0.0
    rec["download_url"] = f"/api/download/{rec['id']}"
    return rec


def _handle_err(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=scrub_error_message(str(exc)))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=scrub_error_message(str(exc)))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=scrub_error_message(str(exc)))
    import sys
    print(f"[convert-error] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return HTTPException(status_code=500, detail=scrub_error_message(str(exc)))


# ─── System & Capabilities ────────────────────────────────────────────────────
@app.get("/api/health")
def health():
    return {"status": "ok", "app": config.APP_NAME}


@app.get("/api/capabilities")
def capabilities():
    cats: Dict[str, List[str]] = {}
    for ext, cat in FORMAT_CATEGORIES.items():
        cats.setdefault(cat, []).append(ext)
    return {
        "app_name": config.APP_NAME,
        "max_upload_mb": config.MAX_UPLOAD_MB,
        "upload_chunk_mb": config.UPLOAD_CHUNK_MB,
        "file_ttl_seconds": config.FILE_TTL_SECONDS,
        "public_history": config.PUBLIC_HISTORY,
        "rate_limits": {
            "enabled": config.RATE_LIMIT_ENABLED,
            "jobs_per_min": config.RATE_LIMIT_JOBS_PER_MIN,
            "uploads_per_min": config.RATE_LIMIT_UPLOADS_PER_MIN,
            "chunks_per_min": config.RATE_LIMIT_CHUNKS_PER_MIN,
            "max_concurrent_per_ip": config.MAX_CONCURRENT_JOBS_PER_IP,
            "max_concurrent_global": config.MAX_CONCURRENT_JOBS_GLOBAL,
        },
        "engines": detect_engines(),
        "ocr_languages": get_tesseract_langs(),
        "redaction_patterns": list(REDACTION_PATTERNS.keys()),
        "supported_input_formats": {k: sorted(v) for k, v in cats.items()},
        "target_formats": TARGET_FORMATS_BY_CATEGORY,
        "total_extensions": len(FORMAT_CATEGORIES),
    }


# ─── Upload / Chunked Upload / Sample / Render / Download / History ──────────
_CHUNK_ID_RE = re.compile(r"^[a-f0-9]{16,32}$")


def _chunk_dir(upload_id: str) -> Path:
    if not _CHUNK_ID_RE.match(upload_id):
        raise HTTPException(status_code=400, detail="Invalid upload identifier.")
    return config.TMP_DIR / f"chunk_{upload_id}"


@app.post("/api/upload")
async def upload_files(files: List[UploadFile] = File(...)):
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(status_code=400, detail=f"Too many files at once (max {MAX_BATCH_FILES}).")
    try:
        check_storage_quota()
    except RuntimeError as exc:
        raise HTTPException(status_code=507, detail=str(exc))
    results = []
    for uf in files:
        work = create_temp_work_dir("up_")
        try:
            name = sanitize_filename(uf.filename or "upload.bin")
            tmp_dest = work / name
            total = 0
            with open(tmp_dest, "wb") as f:
                while True:
                    chunk = await uf.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > config.MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"{name} exceeds the {config.MAX_UPLOAD_MB} MB upload limit.",
                        )
                    f.write(chunk)
            rec = register_file(tmp_dest, name, kind="upload", move=True)
            results.append(rec)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return {"files": results}


@app.post("/api/upload/init")
async def upload_init(payload: Dict[str, Any]):
    filename = sanitize_filename(payload.get("filename") or "upload.bin")
    try:
        size = int(payload.get("size") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid file size.")
    if size < 0:
        raise HTTPException(status_code=400, detail="Invalid file size.")
    if size > config.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"{filename} exceeds the {config.MAX_UPLOAD_MB} MB upload limit.",
        )
    try:
        check_storage_quota(size)
    except RuntimeError as exc:
        raise HTTPException(status_code=507, detail=str(exc))
    upload_id = uuid.uuid4().hex[:24]
    cdir = _chunk_dir(upload_id)
    cdir.mkdir(parents=True, exist_ok=True)
    meta = {
        "upload_id": upload_id,
        "filename": filename,
        "size": size,
        "chunk_size": config.UPLOAD_CHUNK_BYTES,
        "created_at": time.time(),
    }
    (cdir / "session.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


@app.post("/api/upload/chunk/{upload_id}")
async def upload_chunk(
    upload_id: str,
    index: int = Query(..., ge=0, le=50000),
    chunk: UploadFile = File(...),
):
    cdir = _chunk_dir(upload_id)
    meta_p = cdir / "session.json"
    if not meta_p.exists():
        raise HTTPException(status_code=404, detail="Upload session not found or expired.")
    part_path = cdir / f"part_{index:06d}"
    max_chunk = min(config.MAX_UPLOAD_BYTES, 80 * 1024 * 1024)
    written = 0
    with open(part_path, "wb") as f:
        while True:
            buf = await chunk.read(1024 * 1024)
            if not buf:
                break
            written += len(buf)
            if written > max_chunk:
                part_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="Chunk exceeds maximum allowed chunk size.")
            f.write(buf)
    # Guard cumulative uploaded bytes
    total_so_far = sum(p.stat().st_size for p in cdir.glob("part_*"))
    if total_so_far > config.MAX_UPLOAD_BYTES:
        shutil.rmtree(cdir, ignore_errors=True)
        raise HTTPException(status_code=413, detail=f"Total upload exceeds {config.MAX_UPLOAD_MB} MB limit.")
    return {"upload_id": upload_id, "index": index, "received": written}


@app.post("/api/upload/complete/{upload_id}")
async def upload_complete(upload_id: str):
    cdir = _chunk_dir(upload_id)
    meta_p = cdir / "session.json"
    if not meta_p.exists():
        raise HTTPException(status_code=404, detail="Upload session not found or expired.")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    parts = sorted(cdir.glob("part_*"))
    if not parts:
        raise HTTPException(status_code=400, detail="No chunks received for this upload.")
    work = create_temp_work_dir("assemble_")
    try:
        dest = work / meta["filename"]
        total = 0
        with open(dest, "wb") as out:
            for p in parts:
                with open(p, "rb") as src:
                    shutil.copyfileobj(src, out, length=1024 * 1024)
                total += p.stat().st_size
        if total > config.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"File exceeds {config.MAX_UPLOAD_MB} MB limit.")
        if meta["size"] > 0 and total != meta["size"]:
            raise HTTPException(
                status_code=400,
                detail=f"Upload incomplete: received {total} of {meta['size']} bytes.",
            )
        rec = register_file(dest, meta["filename"], kind="upload", move=True)
        return {"file": rec}
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)


@app.delete("/api/upload/{upload_id}")
def upload_abort(upload_id: str):
    cdir = _chunk_dir(upload_id)
    if cdir.exists():
        shutil.rmtree(cdir, ignore_errors=True)
        return {"aborted": True}
    return {"aborted": False}


@app.post("/api/sample")
def create_sample(variant: str = Query("report")):
    work = create_temp_work_dir("sample_")
    try:
        fname = "Q4_Architecture_Review_RevB.pdf" if variant == "alt" else "Q4_Architecture_Review.pdf"
        out_p = work / fname
        generate_sample_pdf(out_p, variant=variant)
        rec = register_file(out_p, fname, kind="upload", move=True)
        return {"file": rec}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/promote/{file_id}")
def promote_output_to_input(file_id: str):
    """Chain an output file directly back into the workspace without re-uploading."""
    try:
        rec = get_record(file_id)
        new_rec = register_file(Path(rec["path"]), rec["name"], kind="upload", move=False)
        return {"file": new_rec}
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/files")
def list_history(kind: str = Query("output"), limit: int = Query(30, ge=1, le=100)):
    if not config.PUBLIC_HISTORY:
        return {"files": []}
    return {"files": list_records(kind=kind, limit=limit)}


@app.get("/api/files/{file_id}")
def get_file_meta(file_id: str):
    try:
        rec = get_record(file_id)
        return {k: v for k, v in rec.items() if k != "path"}
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/files/{file_id}")
def remove_file(file_id: str):
    try:
        ok = delete_record(file_id)
        return {"deleted": ok}
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/render/{file_id}/page/{page_index}")
def render_page(
    file_id: str,
    page_index: int,
    width: int = Query(360, ge=80, le=2200),
    rotate: int = Query(0),
    password: Optional[str] = Query(None),
):
    try:
        rec = get_record(file_id)
        png = render_page_png(Path(rec["path"]), file_id, page_index, width=width, password=password, rotation_override=rotate)
        return FileResponse(png, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/download/{file_id}")
def download_file(file_id: str, inline: bool = Query(False)):
    try:
        rec = get_record(file_id)
        ext = (rec.get("ext") or "").lower().lstrip(".")
        force_attach = ext in ACTIVE_INLINE_EXTS
        disposition = "attachment" if (force_attach or not inline) else "inline"
        media_type = "application/octet-stream" if (force_attach and inline) else (rec.get("mime") or "application/octet-stream")
        headers = {
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "X-Content-Type-Options": "nosniff",
        }
        return FileResponse(
            Path(rec["path"]),
            media_type=media_type,
            filename=rec["name"],
            content_disposition_type=disposition,
            headers=headers,
        )
    except Exception as exc:
        raise _handle_err(exc)


# ─── PDF Operations ───────────────────────────────────────────────────────────
@app.post("/api/pdf/inspect/{file_id}")
async def api_inspect_pdf(file_id: str, request: Request):
    try:
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        rec = get_record(file_id)
        info = get_pdf_info_full(Path(rec["path"]), password=body.get("password"))
        info["file_size"] = rec["size"]
        info["filename"] = rec["name"]
        return info
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/pdf/merge")
def api_merge(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("merge_")
    try:
        items = payload.get("files") or []
        if len(items) < 2:
            raise ValueError("Select at least 2 files to merge.")
        inputs = []
        src_bytes = 0
        for it in items:
            fid = it["id"] if isinstance(it, dict) else it
            pwd = it.get("password") if isinstance(it, dict) else None
            rec = get_record(fid)
            inputs.append((Path(rec["path"]), rec["name"], pwd))
            src_bytes += rec["size"]
        out_name = sanitize_filename(payload.get("output_name") or "merged.pdf")
        if not out_name.lower().endswith(".pdf"):
            out_name += ".pdf"
        out_p = work / out_name
        detail = merge_pdfs(
            inputs, out_p, work,
            add_bookmarks=bool(payload.get("add_bookmarks", True)),
            normalize_size=payload.get("normalize_size", ""),
        )
        return _wrap_output(out_p, out_name, t0, "merge", src_bytes, detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/split")
def api_split(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("split_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_split.pdf"
        detail = split_pdf(
            Path(rec["path"]), out_p, work,
            mode=payload.get("mode", "ranges"),
            ranges=payload.get("ranges", ""),
            every_n=int(payload.get("every_n", 1)),
            password=payload.get("password"),
        )
        ext = "zip" if detail.get("is_zip") else "pdf"
        return _wrap_output(out_p, f"{stem}_split.{ext}", t0, "split", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/organize")
def api_organize(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("org_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_organized.pdf"
        detail = organize_pdf(
            Path(rec["path"]), out_p,
            operations=payload.get("operations") or [],
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "organize", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/interleave")
def api_interleave(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("ilv_")
    try:
        ra = get_record(payload["file_a"])
        rb = get_record(payload["file_b"])
        out_p = work / "interleaved_duplex.pdf"
        detail = interleave_pdfs(
            Path(ra["path"]), Path(rb["path"]), out_p,
            reverse_b=bool(payload.get("reverse_b", True)),
            password_a=payload.get("password_a"),
            password_b=payload.get("password_b"),
        )
        return _wrap_output(out_p, out_p.name, t0, "interleave", ra["size"] + rb["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/compress")
def api_compress(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("cmp_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_compressed.pdf"
        tkb = payload.get("target_kb")
        detail = compress_pdf(
            Path(rec["path"]), out_p, work,
            level=payload.get("level", "balanced"),
            target_kb=int(tkb) if tkb not in (None, "", 0, "0") else None,
            grayscale=bool(payload.get("grayscale", False)),
            strip_metadata=bool(payload.get("strip_metadata", False)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "compress", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/repair")
def api_repair(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("rep_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_repaired.pdf"
        detail = repair_pdf(Path(rec["path"]), out_p, work, linearize=bool(payload.get("linearize", True)))
        return _wrap_output(out_p, out_p.name, t0, "repair", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/color")
def api_color(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("clr_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        mode = payload.get("mode", "grayscale")
        out_p = work / f"{stem}_{mode}.pdf"
        detail = convert_pdf_color(
            Path(rec["path"]), out_p,
            mode=mode,
            threshold=int(payload.get("threshold", 160)),
            dpi=int(payload.get("dpi", 180)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "color", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/watermark")
def api_watermark(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("wm_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_watermarked.pdf"
        img_p: Optional[Path] = None
        if payload.get("image_data_url") and "," in str(payload["image_data_url"]):
            b64_part = str(payload["image_data_url"]).split(",", 1)[1]
            if len(b64_part) > int(MAX_DATA_URL_BYTES * 1.4):
                raise ValueError("Watermark image exceeds 5 MB limit.")
            raw = base64.b64decode(b64_part)
            if len(raw) > MAX_DATA_URL_BYTES:
                raise ValueError("Watermark image exceeds 5 MB limit.")
            img_p = work / "wm_logo.png"
            img_p.write_bytes(raw)
        detail = watermark_pdf(
            Path(rec["path"]), out_p,
            text=payload.get("text", "CONFIDENTIAL"),
            color=payload.get("color", "#D63B25"),
            opacity=float(payload.get("opacity", 0.22)),
            font_size=float(payload.get("font_size", 48)),
            rotation=float(payload.get("rotation", 45)),
            tiled=bool(payload.get("tiled", False)),
            page_range=payload.get("page_range", ""),
            position=payload.get("position", "center"),
            image_path=img_p,
            image_scale=float(payload.get("image_scale", 0.35)),
            layer=payload.get("layer", "over"),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "watermark", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/page-numbers")
def api_page_numbers(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("num_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_numbered.pdf"
        detail = add_page_numbers(
            Path(rec["path"]), out_p,
            fmt=payload.get("fmt", "{n} / {total}"),
            position=payload.get("position", "bottom-center"),
            font_size=float(payload.get("font_size", 9.5)),
            color=payload.get("color", "#37373F"),
            margin=float(payload.get("margin", 28)),
            start_num=int(payload.get("start_num", 1)),
            skip_first=bool(payload.get("skip_first", False)),
            bates_prefix=payload.get("bates_prefix", ""),
            bates_digits=int(payload.get("bates_digits", 5)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "page_numbers", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/header-footer")
def api_header_footer(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("hf_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_headers.pdf"
        detail = add_header_footer(
            Path(rec["path"]), out_p,
            header_left=payload.get("header_left", ""),
            header_center=payload.get("header_center", ""),
            header_right=payload.get("header_right", ""),
            footer_left=payload.get("footer_left", ""),
            footer_center=payload.get("footer_center", ""),
            footer_right=payload.get("footer_right", ""),
            font_size=float(payload.get("font_size", 8.5)),
            color=payload.get("color", "#4A4A54"),
            margin=float(payload.get("margin", 26)),
            skip_first=bool(payload.get("skip_first", False)),
            filename=rec["name"],
            divider_line=bool(payload.get("divider_line", True)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "header_footer", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/sign-annotate")
def api_sign_annotate(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("sig_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_signed.pdf"
        detail = apply_overlays(
            Path(rec["path"]), out_p,
            items=payload.get("items") or [],
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "sign_annotate", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/redact")
def api_redact(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("red_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_redacted.pdf"
        kws = payload.get("keywords") or []
        if isinstance(kws, str):
            kws = [k.strip() for k in kws.split(",") if k.strip()]
        detail = redact_pdf(
            Path(rec["path"]), out_p,
            boxes=payload.get("boxes") or [],
            keywords=kws,
            patterns=payload.get("patterns") or [],
            custom_regex=payload.get("custom_regex", ""),
            fill_color=payload.get("fill_color", "#000000"),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "redact", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/crop")
def api_crop(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("crp_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_cropped.pdf"
        detail = crop_pdf(
            Path(rec["path"]), out_p,
            mode=payload.get("mode", "box"),
            box=payload.get("box"),
            margin_mm=float(payload.get("margin_mm", 0)),
            page_range=payload.get("page_range", ""),
            apply_parity=payload.get("apply_parity", "all"),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "crop", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/resize")
def api_resize(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("rsz_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_{payload.get('size', 'a4')}.pdf"
        detail = resize_pdf_pages(
            Path(rec["path"]), out_p,
            size=payload.get("size", "a4"),
            orientation=payload.get("orientation", "auto"),
            custom_w_mm=float(payload.get("custom_w_mm", 210)),
            custom_h_mm=float(payload.get("custom_h_mm", 297)),
            fit_mode=payload.get("fit_mode", "contain"),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "resize", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/nup")
def api_nup(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("nup_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        is_bk = bool(payload.get("booklet", False))
        out_p = work / f"{stem}_{'booklet' if is_bk else str(payload.get('n', 2)) + 'up'}.pdf"
        detail = nup_pdf(
            Path(rec["path"]), out_p,
            n=int(payload.get("n", 2)),
            sheet_size=payload.get("sheet_size", "a4"),
            margin_pt=float(payload.get("margin_pt", 18)),
            gap_pt=float(payload.get("gap_pt", 10)),
            draw_border=bool(payload.get("draw_border", True)),
            booklet=is_bk,
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "nup", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/protect")
def api_protect(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("enc_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_protected.pdf"
        detail = protect_pdf(
            Path(rec["path"]), out_p,
            user_password=payload.get("password", ""),
            owner_password=payload.get("owner_password", ""),
            allow_print=bool(payload.get("allow_print", True)),
            allow_copy=bool(payload.get("allow_copy", False)),
            allow_modify=bool(payload.get("allow_modify", False)),
            allow_annotate=bool(payload.get("allow_annotate", False)),
            allow_forms=bool(payload.get("allow_forms", True)),
        )
        return _wrap_output(out_p, out_p.name, t0, "protect", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/unlock")
def api_unlock(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("dec_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_unlocked.pdf"
        detail = unlock_pdf(Path(rec["path"]), out_p, password=payload.get("password", ""))
        return _wrap_output(out_p, out_p.name, t0, "unlock", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/sanitize")
def api_sanitize(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("san_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_sanitized.pdf"
        detail = sanitize_pdf(Path(rec["path"]), out_p, password=payload.get("password"))
        return _wrap_output(out_p, out_p.name, t0, "sanitize", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/flatten")
def api_flatten(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("flt_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_flattened.pdf"
        detail = flatten_pdf(
            Path(rec["path"]), out_p,
            mode=payload.get("mode", "annotations"),
            dpi=int(payload.get("dpi", 200)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "flatten", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/metadata")
def api_metadata(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("meta_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_updated.pdf"
        detail = update_metadata_and_toc(
            Path(rec["path"]), out_p,
            metadata=payload.get("metadata"),
            toc=payload.get("toc"),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "metadata", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/form-fill")
def api_form_fill(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("frm_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_filled.pdf"
        detail = fill_pdf_form(
            Path(rec["path"]), out_p,
            values=payload.get("values") or {},
            flatten=bool(payload.get("flatten", False)),
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "form_fill", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/ocr")
def api_ocr(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("ocr_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_mode = payload.get("output_mode", "pdf")
        ext = "txt" if out_mode == "txt" else "pdf"
        out_p = work / f"{stem}_ocr.{ext}"
        detail = ocr_pdf(
            Path(rec["path"]), out_p, work,
            lang=payload.get("lang", "eng"),
            dpi=int(payload.get("dpi", 220)),
            output_mode=out_mode,
            password=payload.get("password"),
        )
        return _wrap_output(out_p, out_p.name, t0, "ocr", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/extract-images")
def api_extract_images(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("exi_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        out_p = work / f"{stem}_images.zip"
        detail = extract_images_zip(Path(rec["path"]), out_p, password=payload.get("password"))
        return _wrap_output(out_p, out_p.name, t0, "extract_images", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/to-images")
def api_pdf_to_images(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("p2i_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        fmt = (payload.get("fmt") or "png").lower()
        out_p = work / f"{stem}_pages.zip"
        detail = pdf_to_images_zip(
            Path(rec["path"]), out_p,
            fmt=fmt,
            dpi=int(payload.get("dpi", 180)),
            page_range=payload.get("page_range", ""),
            quality=int(payload.get("quality", 90)),
            password=payload.get("password"),
        )
        if not detail.get("is_zip"):
            ext = detail.get("format", fmt)
            final_name = f"{stem}_page.{ext}"
        else:
            final_name = f"{stem}_{fmt}.zip"
        return _wrap_output(out_p, final_name, t0, "pdf_to_images", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/extract-tables")
def api_extract_tables(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("tbl_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        fmt = (payload.get("fmt") or "xlsx").lower()
        out_p = work / f"{stem}_tables.{fmt}"
        detail = extract_tables(Path(rec["path"]), out_p, fmt=fmt, password=payload.get("password"))
        return _wrap_output(out_p, out_p.name, t0, "extract_tables", rec["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/to-markdown")
def api_pdf_to_md(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("p2m_")
    try:
        rec = get_record(payload["file_id"])
        stem = Path(rec["name"]).stem
        md = pdf_to_markdown(Path(rec["path"]), password=payload.get("password"))
        out_p = work / f"{stem}.md"
        out_p.write_text(md, encoding="utf-8")
        res = _wrap_output(out_p, out_p.name, t0, "pdf_to_markdown", rec["size"], {"chars": len(md)})
        res["preview_text"] = md[:12000]
        return res
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/pdf/compare")
def api_compare(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("diff_")
    try:
        ra = get_record(payload["file_a"])
        rb = get_record(payload["file_b"])
        out_p = work / "visual_diff.pdf"
        detail = compare_pdfs(
            Path(ra["path"]), Path(rb["path"]), out_p,
            password_a=payload.get("password_a"),
            password_b=payload.get("password_b"),
        )
        return _wrap_output(out_p, "comparison_diff.pdf", t0, "compare", ra["size"] + rb["size"], detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/images/to-pdf")
def api_images_to_pdf(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("i2p_")
    try:
        ids = payload.get("file_ids") or []
        if not ids:
            raise ValueError("Upload at least one image.")
        paths = []
        src_bytes = 0
        for fid in ids:
            rec = get_record(fid)
            paths.append(Path(rec["path"]))
            src_bytes += rec["size"]
        out_name = sanitize_filename(payload.get("output_name") or "images.pdf")
        if not out_name.lower().endswith(".pdf"):
            out_name += ".pdf"
        out_p = work / out_name
        detail = images_to_pdf(
            paths, out_p,
            page_size=payload.get("page_size", "a4"),
            orientation=payload.get("orientation", "auto"),
            margin_mm=float(payload.get("margin_mm", 8)),
            quality=int(payload.get("quality", 88)),
            fit_mode=payload.get("fit_mode", "contain"),
        )
        return _wrap_output(out_p, out_name, t0, "images_to_pdf", src_bytes, detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/markup/to-pdf")
def api_markup_to_pdf(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("m2p_")
    try:
        content = str(payload.get("content") or "").strip()
        if not content:
            raise ValueError("Enter some Markdown or HTML content first.")
        src_type = payload.get("source_type", "markdown")
        out_name = sanitize_filename(payload.get("output_name") or "document.pdf")
        if not out_name.lower().endswith(".pdf"):
            out_name += ".pdf"
        out_p = work / out_name
        detail = markup_to_pdf(content, out_p, work, source_type=src_type, page_size=payload.get("page_size", "a4"))
        return _wrap_output(out_p, out_name, t0, "markup_to_pdf", len(content.encode("utf-8")), detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ─── Universal Converter (Batch Any -> Any!) ─────────────────────────────────
_SAFE_EXT_RE = re.compile(r"^[a-z0-9][a-z0-9.]{0,11}$")
_SAFE_ARCHIVE_FMTS = {"zip", "tar", "tar.gz", "tgz", "tar.bz2", "tar.xz", "7z"}


@app.post("/api/convert")
def api_convert(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("conv_")
    try:
        check_storage_quota()
        file_ids = payload.get("file_ids") or ([payload["file_id"]] if payload.get("file_id") else [])
        target_ext = (payload.get("target_ext") or "").strip().lower().lstrip(".")
        opts = payload.get("options") or {}
        if not file_ids:
            raise ValueError("No files specified.")
        if len(file_ids) > MAX_BATCH_FILES:
            raise ValueError(f"Batch limit is {MAX_BATCH_FILES} files per request.")
        if not target_ext or not _SAFE_EXT_RE.match(target_ext):
            raise ValueError("Select a valid target format.")

        results = []
        total_src = 0
        for fid in file_ids:
            rec = get_record(fid)
            total_src += rec["size"]
            src_work = work / fid
            src_work.mkdir(exist_ok=True)
            # Copy with original clean filename so stem/extension match user expectation
            staged = src_work / rec["name"]
            shutil.copy2(rec["path"], staged)
            out_p, dl_name, detail = convert_universal(staged, target_ext, src_work, opts)
            results.append((out_p, dl_name, detail, rec["size"]))

        if len(results) == 1:
            out_p, dl_name, detail, sz = results[0]
            return _wrap_output(out_p, dl_name, t0, f"convert→{target_ext}", sz, detail)

        # Bundle multiple converted outputs into a clean ZIP
        zip_p = work / f"converted_to_{target_ext}.zip"
        used_names: Dict[str, int] = {}
        with zipfile.ZipFile(zip_p, "w", zipfile.ZIP_DEFLATED) as zf:
            for out_p, dl_name, _, _ in results:
                name = dl_name
                if name in used_names:
                    used_names[name] += 1
                    p_obj = Path(name)
                    name = f"{p_obj.stem}_{used_names[name]}{p_obj.suffix}"
                else:
                    used_names[name] = 0
                zf.write(out_p, arcname=name)
        return _wrap_output(
            zip_p, zip_p.name, t0, f"batch_convert→{target_ext}", total_src,
            {"count": len(results), "target_ext": target_ext},
        )
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ─── Pack Any Files into Archive ─────────────────────────────────────────────
@app.post("/api/archive/pack")
def api_pack(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("pack_")
    try:
        check_storage_quota()
        ids = payload.get("file_ids") or []
        if not ids:
            raise ValueError("Select at least one file to archive.")
        if len(ids) > MAX_BATCH_FILES:
            raise ValueError(f"Archive limit is {MAX_BATCH_FILES} files per request.")
        fmt = (payload.get("format") or "zip").lower().lstrip(".")
        if fmt not in _SAFE_ARCHIVE_FMTS:
            raise ValueError(f"Unsupported archive format: .{fmt}")
        stage = work / "bundle"
        stage.mkdir()
        total_src = 0
        for fid in ids:
            rec = get_record(fid)
            total_src += rec["size"]
            dest = stage / rec["name"]
            if dest.exists():
                p_obj = Path(rec["name"])
                dest = stage / f"{p_obj.stem}_{fid[:6]}{p_obj.suffix}"
            shutil.copy2(rec["path"], dest)
        out_name = f"archive.{fmt}"
        out_p = work / out_name
        detail = pack_directory_to_archive(stage, out_p, fmt)
        return _wrap_output(out_p, out_name, t0, f"archive→{fmt}", total_src, detail)
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ─── Multi-Step Workflow Pipeline ─────────────────────────────────────────────
@app.post("/api/pipeline/run")
def api_pipeline_run(payload: Dict[str, Any]):
    t0 = time.perf_counter()
    work = create_temp_work_dir("pipe_")
    try:
        check_storage_quota()
        file_ids = payload.get("file_ids") or []
        steps = payload.get("steps") or []
        if not file_ids:
            raise ValueError("Upload at least one file to run the pipeline.")
        if len(file_ids) > MAX_BATCH_FILES:
            raise ValueError(f"Pipeline limit is {MAX_BATCH_FILES} files per request.")
        if not steps:
            raise ValueError("Add at least one step to the pipeline.")

        outputs = []
        total_src = 0
        all_logs = []
        for fid in file_ids:
            rec = get_record(fid)
            total_src += rec["size"]
            sub = work / fid
            sub.mkdir(exist_ok=True)
            out_p, out_name, logs = execute_pipeline(Path(rec["path"]), rec["name"], steps, sub)
            outputs.append((out_p, out_name))
            all_logs.append({"file": rec["name"], "steps": logs})

        if len(outputs) == 1:
            out_p, out_name = outputs[0]
            return _wrap_output(out_p, out_name, t0, "pipeline", total_src, {"steps_count": len(steps), "logs": all_logs})

        zip_p = work / "pipeline_results.zip"
        with zipfile.ZipFile(zip_p, "w", zipfile.ZIP_DEFLATED) as zf:
            for out_p, out_name in outputs:
                zf.write(out_p, arcname=out_name)
        return _wrap_output(zip_p, zip_p.name, t0, "pipeline_batch", total_src, {"files": len(outputs), "steps_count": len(steps), "logs": all_logs})
    except Exception as exc:
        raise _handle_err(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ─── Static Frontend Serving ──────────────────────────────────────────────────
app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(config.STATIC_DIR / "index.html")

"""
Multi-step workflow pipeline executor for Folio.
Chains multiple operations seamlessly (e.g. Convert -> OCR -> Compress -> Watermark -> Protect).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List

from .convert_ops import convert_file_to_pdf
from .engines import detect_extension
from .pdf_ops import (
    add_header_footer,
    add_page_numbers,
    compress_pdf,
    convert_pdf_color,
    crop_pdf,
    flatten_pdf,
    nup_pdf,
    ocr_pdf,
    protect_pdf,
    redact_pdf,
    repair_pdf,
    resize_pdf_pages,
    sanitize_pdf,
    watermark_pdf,
)


def execute_pipeline(
    input_path: Path,
    original_name: str,
    steps: List[Dict[str, Any]],
    work_dir: Path,
) -> tuple[Path, str, List[Dict[str, Any]]]:
    if not steps:
        raise ValueError("Pipeline must have at least one step.")
    from .security import MAX_PIPELINE_STEPS
    from .storage import sanitize_filename
    if len(steps) > MAX_PIPELINE_STEPS:
        raise ValueError(f"Pipeline cannot exceed {MAX_PIPELINE_STEPS} steps.")

    safe_name = sanitize_filename(original_name, fallback="document.pdf")
    current_path = work_dir / f"step_0_{safe_name}"
    shutil.copy2(input_path, current_path)
    stem = Path(safe_name).stem
    logs: List[Dict[str, Any]] = []

    for idx, step in enumerate(steps, 1):
        op = step.get("op", "")
        params = step.get("params") or {}
        next_path = work_dir / f"step_{idx}_{stem}.pdf"

        # Auto-convert non-PDF input to PDF for PDF operations
        if detect_extension(current_path.name) != "pdf" and op != "convert_to_pdf":
            mid = work_dir / f"prepdf_{idx}.pdf"
            convert_file_to_pdf(current_path, mid, work_dir)
            current_path = mid

        before_sz = current_path.stat().st_size
        detail: Dict[str, Any] = {}

        if op == "convert_to_pdf":
            detail = convert_file_to_pdf(current_path, next_path, work_dir)
        elif op == "compress":
            detail = compress_pdf(
                current_path, next_path, work_dir,
                level=params.get("level", "balanced"),
                target_kb=int(params["target_kb"]) if params.get("target_kb") else None,
                grayscale=bool(params.get("grayscale", False)),
                strip_metadata=bool(params.get("strip_metadata", False)),
            )
        elif op == "ocr":
            detail = ocr_pdf(
                current_path, next_path, work_dir,
                lang=params.get("lang", "eng"),
                dpi=int(params.get("dpi", 200)),
                output_mode="pdf",
            )
        elif op == "watermark":
            detail = watermark_pdf(
                current_path, next_path,
                text=params.get("text", "CONFIDENTIAL"),
                color=params.get("color", "#D63B25"),
                opacity=float(params.get("opacity", 0.22)),
                font_size=float(params.get("font_size", 46)),
                rotation=float(params.get("rotation", 45)),
                tiled=bool(params.get("tiled", False)),
            )
        elif op == "page_numbers":
            detail = add_page_numbers(
                current_path, next_path,
                fmt=params.get("fmt", "{n} / {total}"),
                position=params.get("position", "bottom-center"),
                skip_first=bool(params.get("skip_first", False)),
                bates_prefix=params.get("bates_prefix", ""),
            )
        elif op == "header_footer":
            detail = add_header_footer(
                current_path, next_path,
                header_left=params.get("header_left", ""),
                header_right=params.get("header_right", ""),
                footer_left=params.get("footer_left", ""),
                footer_right=params.get("footer_right", "{n} / {total}"),
                filename=original_name,
            )
        elif op == "auto_crop":
            detail = crop_pdf(current_path, next_path, mode="auto", margin_mm=float(params.get("margin_mm", 4)))
        elif op == "resize":
            detail = resize_pdf_pages(current_path, next_path, size=params.get("size", "a4"))
        elif op == "grayscale":
            detail = convert_pdf_color(current_path, next_path, mode=params.get("mode", "grayscale"))
        elif op == "redact_patterns":
            kws = [k.strip() for k in str(params.get("keywords", "")).split(",") if k.strip()]
            detail = redact_pdf(
                current_path, next_path,
                boxes=[],
                keywords=kws,
                patterns=params.get("patterns") or ["email", "phone"],
            )
        elif op == "sanitize":
            detail = sanitize_pdf(current_path, next_path)
        elif op == "flatten":
            detail = flatten_pdf(current_path, next_path, mode=params.get("mode", "annotations"))
        elif op == "repair":
            detail = repair_pdf(current_path, next_path, work_dir, linearize=True)
        elif op == "nup":
            detail = nup_pdf(current_path, next_path, n=int(params.get("n", 2)), booklet=bool(params.get("booklet", False)))
        elif op == "protect":
            detail = protect_pdf(
                current_path, next_path,
                user_password=params.get("password", "secret"),
                allow_print=bool(params.get("allow_print", True)),
                allow_copy=bool(params.get("allow_copy", False)),
            )
        else:
            raise ValueError(f"Unknown pipeline operation: {op}")

        after_sz = next_path.stat().st_size
        logs.append({
            "step": idx,
            "op": op,
            "before_bytes": before_sz,
            "after_bytes": after_sz,
            "detail": detail,
        })
        current_path = next_path

    return current_path, f"{stem}_pipeline.pdf", logs

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

STORAGE_ROOT = Path(os.getenv("FOLIO_STORAGE_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = STORAGE_ROOT / "uploads"
OUTPUT_DIR = STORAGE_ROOT / "outputs"
CACHE_DIR = STORAGE_ROOT / "cache"
TMP_DIR = STORAGE_ROOT / "tmp"

MAX_UPLOAD_MB = int(os.getenv("FOLIO_MAX_UPLOAD_MB", "500"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
UPLOAD_CHUNK_MB = int(os.getenv("FOLIO_UPLOAD_CHUNK_MB", "16"))
UPLOAD_CHUNK_BYTES = max(1, min(64, UPLOAD_CHUNK_MB)) * 1024 * 1024
FILE_TTL_SECONDS = int(os.getenv("FOLIO_FILE_TTL_SECONDS", "7200"))  # 2 hours default
CLEANUP_INTERVAL_SECONDS = int(os.getenv("FOLIO_CLEANUP_INTERVAL_SECONDS", "300"))
SUBPROCESS_TIMEOUT_SECONDS = int(os.getenv("FOLIO_TIMEOUT_SECONDS", "180"))
APP_NAME = os.getenv("FOLIO_APP_NAME", "Convert")
PUBLIC_BASE_URL = os.getenv("FOLIO_PUBLIC_URL", "")
ENABLE_AUTH = os.getenv("FOLIO_BASIC_USER", "") != "" and os.getenv("FOLIO_BASIC_PASS", "") != ""
BASIC_USER = os.getenv("FOLIO_BASIC_USER", "")
BASIC_PASS = os.getenv("FOLIO_BASIC_PASS", "")

# Rate limiting & abuse protection (for open public instances)
RATE_LIMIT_ENABLED = os.getenv("FOLIO_RATE_LIMIT_ENABLED", "true").lower() not in ("0", "false", "no")
TRUST_PROXY_HEADERS = os.getenv("FOLIO_TRUST_PROXY_HEADERS", "true").lower() not in ("0", "false", "no")
RATE_LIMIT_JOBS_PER_MIN = int(os.getenv("FOLIO_RATE_LIMIT_JOBS_PER_MIN", "20"))
RATE_LIMIT_UPLOADS_PER_MIN = int(os.getenv("FOLIO_RATE_LIMIT_UPLOADS_PER_MIN", "30"))
RATE_LIMIT_CHUNKS_PER_MIN = int(os.getenv("FOLIO_RATE_LIMIT_CHUNKS_PER_MIN", "150"))
RATE_LIMIT_READS_PER_MIN = int(os.getenv("FOLIO_RATE_LIMIT_READS_PER_MIN", "240"))
MAX_CONCURRENT_JOBS_PER_IP = int(os.getenv("FOLIO_MAX_CONCURRENT_JOBS_PER_IP", "2"))
MAX_CONCURRENT_JOBS_GLOBAL = int(os.getenv("FOLIO_MAX_CONCURRENT_JOBS_GLOBAL", "4"))

# Privacy: disable global shared /api/files listing on public (no-auth) instances
PUBLIC_HISTORY = os.getenv("FOLIO_PUBLIC_HISTORY", "true" if ENABLE_AUTH else "false").lower() in ("1", "true", "yes")

# Storage & archive safety caps (protects VPS disk & memory)
MAX_TOTAL_STORAGE_MB = int(os.getenv("FOLIO_MAX_TOTAL_STORAGE_MB", "4096"))  # 4 GB total temp storage cap
MAX_ARCHIVE_FILES = int(os.getenv("FOLIO_MAX_ARCHIVE_FILES", "1000"))
MAX_ARCHIVE_UNCOMPRESSED_MB = int(os.getenv("FOLIO_MAX_ARCHIVE_UNCOMPRESSED_MB", "500"))

for _d in (STORAGE_ROOT, UPLOAD_DIR, OUTPUT_DIR, CACHE_DIR, TMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

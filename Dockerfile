FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    FOLIO_STORAGE_DIR=/data

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    libreoffice-calc \
    libreoffice-impress \
    libreoffice-core \
    ghostscript \
    poppler-utils \
    qpdf \
    tesseract-ocr \
    tesseract-ocr-eng \
    ffmpeg \
    pandoc \
    imagemagick \
    libmagic1 \
    p7zip-full \
    fonts-liberation \
    fonts-dejavu-core \
    fonts-noto-core \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    libxml2 \
    libxslt1.1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY security/imagemagick-policy.xml /tmp/im-policy.xml
RUN for d in /etc/ImageMagick-6 /etc/ImageMagick-7; do \
        if [ -d "$d" ]; then cp /tmp/im-policy.xml "$d/policy.xml"; fi; \
    done && rm -f /tmp/im-policy.xml

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY static/ ./static/

ENV HOME=/tmp
RUN mkdir -p /data && useradd -m -u 1000 folio && chown -R folio:folio /app /data
USER folio

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "64"]

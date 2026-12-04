FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=3 \
    SUBFORGE_DATA_DIR=/data \
    SUBFORGE_MEM_LIMIT_GB=8.0 \
    SUBFORGE_CPU_THREADS=3 \
    SUBFORGE_PORT=8866

# Install FFmpeg, Noto CJK fonts (for crisp Chinese/bilingual ASS hardsubs), Node.js (for yt-dlp JS challenges), and curl/xz
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        fonts-noto-cjk \
        fontconfig \
        nodejs \
        curl \
        xz-utils \
        ca-certificates \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

# Install biliup-rs Linux x86_64 binary for reliable Bilibili uploads
RUN set -eux; \
    URL=$(curl -fsSL https://api.github.com/repos/biliup/biliup-rs/releases/latest \
        | grep -oE 'https://[^"]+x86_64-linux\.tar\.xz' | head -n 1 || true); \
    if [ -z "$URL" ]; then \
        URL="https://github.com/biliup/biliup-rs/releases/download/v0.2.4/biliupR-v0.2.4-x86_64-linux.tar.xz"; \
    fi; \
    curl -fsSL "$URL" -o /tmp/biliup.tar.xz; \
    mkdir -p /tmp/biliup_extract; \
    tar -xf /tmp/biliup.tar.xz -C /tmp/biliup_extract; \
    BIN=$(find /tmp/biliup_extract -type f -name biliup | head -n 1); \
    chmod +x "$BIN"; \
    mv "$BIN" /usr/local/bin/biliup; \
    rm -rf /tmp/biliup.tar.xz /tmp/biliup_extract; \
    biliup --version

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app

VOLUME ["/data"]
EXPOSE 8866

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8866"]

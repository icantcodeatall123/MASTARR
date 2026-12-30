# syntax=docker/dockerfile:1

# ---- UI build ----------------------------------------------------------------------------
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Python runtime -----------------------------------------------------------------------
FROM python:3.12-slim AS runtime

# The MALLOC_ ones keep Mastarr's memory from creeping up for days. glibc gives every thread that allocates its own
# 64 MB arena, and memory Python frees there stays pinned (22 of them held over 600 MB after a week). Two arenas,
# large blocks mapped straight from and back to the system, and free space at the heap's top handed back.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MALLOC_ARENA_MAX=2 \
    MALLOC_MMAP_THRESHOLD_=131072 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MASTARR_CONFIG_DIR=/config \
    MASTARR_FRONTEND_DIST=/app/frontend/dist \
    MASTARR_PORT=5656

# MediaInfo reads the files' codecs, HDR and languages; cifs-utils and nfs-common mount NAS shares (Settings > NAS),
# through sudo and mastarr-mount only; unar unpacks RAR (1.5 to 5, volumes) and 7-Zip downloads; the fonts are the
# ones Library > Posters offers (all open licences)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmediainfo0v5 cifs-utils nfs-common sudo unar \
       fonts-bebas-neue fonts-montserrat fonts-league-spartan fonts-lato fonts-open-sans fonts-roboto-unhinted fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/mastarr ./mastarr
COPY backend/alembic.ini ./
# compiled now, so every start doesn't compile each module again (PYTHONDONTWRITEBYTECODE keeps it from saving them)
RUN pip install . && python -m compileall -q mastarr

COPY --from=ui /ui/dist /app/frontend/dist
COPY --chmod=0755 docker/start docker/mastarr-mount /usr/local/bin/
RUN echo "ALL ALL=(root) NOPASSWD: /usr/local/bin/mastarr-mount" > /etc/sudoers.d/mastarr \
    && chmod 0440 /etc/sudoers.d/mastarr \
    && mkdir -p /config /data /nas

# Starts as root to get /config ready, then runs Mastarr as PUID:PGID (docker/start).
VOLUME ["/config", "/data"]
EXPOSE 5656

HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5656/api/v1/auth/status', timeout=4).status == 200 else 1)"

CMD ["/usr/local/bin/start"]

# Installing and Running

## The Container

Mastarr is one Docker image. `docker-compose.yml` runs it on Windows, macOS or Linux with Docker Desktop or Docker Engine. Your torrent client and VPN are your own: Mastarr connects to the client's web UI, and the computer running Docker is `host.docker.internal` from inside the container.

```bash
docker compose up -d --build
docker compose logs -f mastarr
```

Mastarr is then at `http://localhost:5656` (or the port in `MASTARR_PORT`).

## The .env File

`.env` next to `docker-compose.yml` holds the container's settings:

- `APP_SECRET_KEY`: encrypts the passwords and keys Mastarr stores. Optional: left empty, Mastarr makes one on its first start and keeps it in the config volume (`.secret_key`). Set your own to keep the key apart from the data. Once secrets are stored, keep whichever key is in use: a different one makes them unreadable.
- `TMDB_API_KEY`: optional, if you don't set one in Settings › Metadata.
- `PUID` and `PGID`: the user and group Mastarr runs as, so files it writes belong to you.
- `TZ`: the time zone.
- `DATA_PATH`: a local folder mounted at `/data` for media and downloads, and `DATA_SHOWN_AS`: how `/data` is shown in the app (for example `D:\Media`).
- `MASTARR_PORT`, `MASTARR_LOG_LEVEL` and `MASTARR_SECURE_COOKIES` (on when Mastarr is behind HTTPS).
- `MASTARR_MEMORY` and `MASTARR_CPUS`: the most memory and processors the container may use (4 GB and 4 unless set). Mastarr itself needs 1-2 GB; the rest of the allowance is cache for files it has read, which Linux would otherwise keep, so on Windows and macOS Docker's VM (`vmmemWSL` in Task Manager) would grow to hold your media's cache. Mastarr also lets go of each file's cache after reading its media info or unpacking it.

## Where Things Live

- `/config` is the `mastarr_config` Docker volume: the database, image cache, logs and backups. It's a volume rather than a folder because SQLite hangs on Docker Desktop's folder mounts on Windows and macOS.
- `/data` is the local folder from `DATA_PATH`.
- NAS shares are connected by Mastarr itself (Settings › NAS) at `/nas/<letter>` and shown as that drive letter.

## Moving to Docker or Another Computer

Stop Mastarr, copy its config across, then rewrite the stored paths for the new place, for example from Windows' `M:\` to the NAS share:

```bash
docker compose run --rm mastarr python -m mastarr.relocate "M:\" /nas/M --client-host host.docker.internal --nas //192.168.1.50/media
```

`--client-host` points download clients that were on `localhost` at the computer running Docker; `--nas` adds the share in Settings › NAS.

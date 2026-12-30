# Mastarr

One app for your movies and TV: discovery and requests (like Seerr), searching your indexers (like Prowlarr),
grabbing, importing and renaming (like Radarr and Sonarr), subtitles (like Bazarr), and Plex or Jellyfin (or both) for
availability and sign-in, with Plex stats (like Tautulli). It runs as a single Docker container on Windows, macOS and
Linux.

What it doesn't run: your torrent client and your VPN. Mastarr connects to qBittorrent, Transmission or Deluge
through their web UI, wherever they run.

## Install

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows, macOS) or Docker Engine with the
compose plugin (Linux).

1. Get Mastarr: download this repository (Code › Download ZIP) and unzip it, or `git clone` it.
2. In that folder, copy `.env.example` to `.env`. Everything in it is optional; the ones you'll most likely set:
   - `TZ`: your time zone, e.g. `America/New_York`.
   - `DATA_PATH`: only if your media is on this computer. A NAS is set up inside Mastarr instead (below).
   - `APP_SECRET_KEY`: encrypts the passwords Mastarr stores. Leave it empty and Mastarr makes one on its first start
     and keeps it in its data volume; set your own (the file shows a command) to keep the key apart from the data.
3. Start it from that folder:

   ```bash
   docker compose up -d --build
   ```

4. Open http://localhost:5656, create your admin account and choose your media server: Plex, Jellyfin or both.
   For Plex you sign in with Plex and pick the server; for Jellyfin you give its address and an administrator's login
   (Mastarr makes its own API key there). The User Guide (Settings › User Guide) covers the rest.

Docker Desktop starts with your computer (Settings › General › Start Docker Desktop when you sign in), and Mastarr
starts with it.

### Your media on a NAS

Settings › NAS › Add a share. Give it the drive letter you know it by (M:, say), the NAS's address and the share's name.
Mastarr connects to it itself and shows its paths as `M:\...` everywhere, like Windows does.

- **NFS** needs no password: the NAS lets this computer in by its address. On a Synology: Control Panel › File
  Services › NFS › Enable NFS; then Control Panel › Shared Folder › your share › Edit › NFS Permissions › Create:
  this computer's IP address, Read/Write, Squash “Map all users to admin”. Use the Mount path it shows as the
  Export path.
- **SMB** uses an account on the NAS that can read and write the share. It's stored encrypted.

Test shows whether Mastarr can read, write and hardlink there. Keep downloads and the library on the same share and
imports hardlink instead of copying.

Already have the shares mapped in Windows? Settings › NAS › Add Windows drives: run `net use` on the PC, paste what it
prints, and every drive is added with its letter (using the login of a share you've set up already).

If a share drops, Mastarr pauses scans, imports and file changes on it until it's back, so nothing is marked missing or
downloaded again.

### Your media server

Settings › Plex or Settings › Jellyfin: choose the libraries to scan, and Mastarr marks titles available as the server
gets them, tells the server to scan a title's folder after each import, and lets your users sign in with their Plex or
Jellyfin account. A server on the computer Docker runs on is `host.docker.internal`, e.g.
`http://host.docker.internal:8096` for Jellyfin. If the server sees your media under other paths than Mastarr does, add
path mappings on its page. Settings › General switches either server off; Server Stats, watchlists and custom posters
need Plex.

### Your torrent client

Settings › Download Client. From inside the container, the computer Docker runs on is `host.docker.internal`: a
qBittorrent on your PC with its web UI on port 8080 is `host.docker.internal:8080`. If it saves downloads to a drive
Mastarr knows by another path, add a remote path mapping there (e.g. `M:\` → `M:\`, with M: a NAS share in Mastarr).

## Backups

System › Backups: Download a backup gets the database in one click (library, settings, users, requests, history), and
Mastarr keeps daily copies itself. Restore takes one of those or a file you saved; Mastarr restarts with it and keeps
the database it replaced. Passwords in a backup only work with the secret key they were saved with: your
`APP_SECRET_KEY`, or the `.secret_key` Mastarr made in the `mastarr_config` volume when `.env` leaves it empty.

## Updates

Mastarr is the container's image: updating means building (or pulling) a new image and starting the container from
it. Your library, settings and history live in the `mastarr_config` Docker volume, which an update never touches.
System › Updates tells you when a newer Mastarr is out, once you name the GitHub repository it's published in.

```bash
git pull                      # or download the new ZIP over the old folder
docker compose up -d --build  # builds the new image and swaps the container
```

On start Mastarr upgrades its database by itself, after saving a copy of it in the volume's `backups` folder
(it also backs the database up there every day). Going back to an older version means building that version and
putting that copy back as `mastarr.db`.

## Moving to another computer

Your data is the `mastarr_config` volume plus `.env`: copy both (the volume holds Mastarr's own `.secret_key` if
`APP_SECRET_KEY` is empty). If the library's
paths are different there, Mastarr rewrites them without touching a file:

```bash
docker compose run --rm mastarr python -m mastarr.relocate "OLD PATH" "NEW PATH"
```

## Develop

See [CLAUDE.md](CLAUDE.md): the backend is Python (FastAPI), the UI React (Vite), and tests run with pytest.

# System

## Status

System › Status shows the health checks (disk space, indexers, the download client, Plex, NAS shares and root folders) and, under About, the version and where the data lives. Each problem says what's wrong. Health checks run on the schedule in Settings › Schedules.

## Tasks

System › Tasks lists every background job with when it last ran and when it runs next. **Run now** starts one, including jobs that are switched off in Settings › Schedules.

## Backups

Mastarr backs up its database every day (Settings › Schedules), keeping the last 7 daily backups and the last 10 made with **Back up now**. A backup holds the library, settings, users, requests and history.

- **Download** saves a backup to your computer; **Download a backup** makes a fresh one and saves it.
- **Restore** puts a backup back and restarts Mastarr with it; the page comes back by itself. **Restore from a file** does the same with a backup you downloaded.
- Passwords and keys in a backup only work with the secret key they were saved with: your `APP_SECRET_KEY`, or the `.secret_key` Mastarr made in its config volume when `.env` leaves it empty. Keep a copy of it with your backups.

Mastarr also keeps a copy of the database before it upgrades it to a new version.

## Updates

**The Windows app** updates itself. It checks its GitHub repository every hour (Settings › Schedules), downloads a new version in the background and checks the download. A notice then says the update is ready: **Restart to update** closes Mastarr, installs it and opens it again in about a minute. If you don't, it's installed the next time Mastarr starts. The database is backed up before a new version changes it.

**With Docker**, System › Updates checks the GitHub repository Mastarr is published in and tells you once each time a newer version is out. Name the repository under **Where Updates Come From**. To update, in Mastarr's folder on the computer it runs on:

```bash
git pull
docker compose up -d --build
```

Docker builds the new version and swaps it in. The library, settings and history stay in the `mastarr_config` volume.

## Logs

System › Logs shows Mastarr's log. Passwords, API keys and Plex tokens are removed before anything is written. The log level is in Settings › General.

# Downloads and Activity

## How a Download Goes

1. A search (yours, RSS sync or a scheduled search) finds releases on your indexers and judges each one against the title's quality profile.
2. The best release is sent to your torrent client, tagged so Mastarr can follow it.
3. The Queue shows it downloading.
4. When it finishes, Mastarr checks the files and imports them into the title's folder: hardlinked when the download and the library are on the same drive (the torrent keeps seeding and takes no extra space), copied when they aren't. A download that comes as RAR archives (or ZIP, 7-Zip) is unpacked first: it waits in the Queue as "Unpacking", the video is imported from an `_unpacked` folder inside the download, and that folder is deleted afterwards while the archives keep seeding. A damaged archive or a missing part fails the release, which is blocklisted and replaced. Turn it off in Settings › Media Management › Unpack archives (RAR, etc.).
5. Plex is asked to scan just that folder, subtitles are fetched if the title wants them, and the request (if any) becomes available.

## Queue

Activity › Queue lists what's downloading with progress, speed, seeders and time left. Click a row for its details, files and actions: remove it, remove and blocklist it, or import it by hand.

- **Move to top** (the arrow on a row) puts a download first in the client's queue, so it gets the bandwidth next. With the queue kept smallest first (Torrent Tools), a moved download stays at the front.
- **Select** downloads with the checkboxes to move them to the top, pause or resume them together.
- **The panel above the list** shows each client's live download and upload speed, with **Pause all**, **Resume all** and **Slow mode** (the client's alternative speed limits; qBittorrent and Transmission). The speed schedule in Settings › Download Client turns slow mode on and off by itself.

**Flags** mark downloads that aren't going anywhere:

- **Stalled**: no progress, or stuck fetching metadata.
- **No seeders**: nobody in the swarm has a whole copy.
- **Stuck**: the percentage hasn't moved (one stuck at 99.9% never finishes).
- **Slow**: averaging less than the minimum speed.

How long each takes, and whether flagged downloads are removed, blocklisted and replaced by the next best release, is in Settings › Download Client › Torrent Tools. Torrents with a never-touch tag are left alone.

**Download Folder Leftovers** (qBittorrent) finds what removed torrents left in the save folders: .nfo and .txt files, images, samples, unfinished parts and empty folders. Anything a torrent still uses is never listed.

## Fake and Bad Releases

Before a download is imported its files are checked. A download is failed, blocklisted and replaced by the next best release when it has:

- dangerous or executable files (.exe, .lnk, scripts) instead of video
- password-protected archives
- a runtime far from the title's (a different movie, or a sample)
- none of the audio languages the profile wants

Each check can be turned off in Settings › Media Management › Fake and Bad Releases. Files already in the library are never checked this way.

## Failed Downloads and the Blocklist

A download that fails, errors or is removed for being stuck is blocklisted so it's never grabbed again, and Mastarr searches for another release (Settings › Download Client › Failed Download Handling).

Activity › Blocklist lists blocklisted releases. Removing one lets automatic searches and RSS sync grab it again.

## History

Activity › History records grabs, imports, upgrades, failed downloads, renames and deleted files. Filter by event type, or open a title's own History tab.

## Manual Import

Activity › Manual Import imports files Mastarr couldn't match by itself, or any folder of video files: a download, a folder of existing files or a title's own folder (subfolders are included). Pick the folder, check what Mastarr matched (title, episodes, quality, language), fix anything it got wrong, then import. Samples, extras and files already in the library are left out.

## Seeding

Hardlinked downloads keep seeding with no extra space used. Seeding goals (ratio, seeding time, inactive time) are in Settings › Download Client; when a download reaches one, the client stops it and Mastarr removes it once it's imported, if **Remove completed** is on for the client.

Downloads that had to be copied take the space twice. Settings › Media Management › Copied Downloads chooses what happens to them: keep seeding, remove right after import, or remove once they reach the seeding goals. Private trackers may count early removal against your ratio.

## When a Drive Goes Offline

If a NAS share or drive with a root folder drops, Mastarr notices before it touches anything there:

- scans skip it, so nothing is marked missing
- finished downloads wait in the queue until it's back
- renames, moves, subtitles and media info for titles on it wait
- you get an alert, and another when it's back

Things you ask for on an offline drive (deleting a file, moving a folder) are refused with a message instead of half-done.

## Download Client Gone

If the torrent client stops answering for two minutes, the admins get an alert. Mastarr can't restart a client running outside its container, so check it on the computer it runs on.

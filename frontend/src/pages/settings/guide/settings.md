# Settings

Every setting on these pages is listed with what it does in the [Settings Reference](#reference). This chapter covers how the pages fit together.

## Media Management

**Root folders** are where the movie and TV libraries live. Keep them on the same drive as your downloads so imports can hardlink. Changing a root folder's path moves the titles in it; Plex reads its own folders, so add the new folder to the Plex library and update the path mappings in Settings › Plex if they use the old one.

**Naming** builds file and folder names from tokens. The examples under the formats update as you type, and **Available tokens** lists them all.

- A separator inside the braces changes the spacing: `{Movie.CleanTitle}` gives `The.Matrix`.
- A prefix inside the braces is only added when the token has a value: `{ - Edition Tags}`.
- `{season:00}` pads to two digits; `{Episode Title:30}` cuts the title at 30 characters.
- Tokens are case-sensitive.
- Files with several episodes follow the multi-episode style.

**Importing and Files** covers hardlinks, what happens to downloads that had to be copied, reading media info from video files, extra files such as subtitles, and the free space check.

**Fake and Bad Releases** turns each import check on or off; see [Fake and Bad Releases](#activity-fake-and-bad-releases).

**Write Kodi metadata** (off) saves a `.nfo` file and the artwork (poster, fanart, season posters) next to each movie and series as it's imported, the way Kodi, Jellyfin and Emby read them, so their libraries match Mastarr's even offline. **Write Kodi metadata for the library** in System › Tasks writes them for every title at once.

**Unmonitor finished series** (on) stops monitoring a series once it has ended and every aired episode is on disk.

## Download Client

Add qBittorrent, Transmission or Deluge by its web UI address. A client on the computer running Docker is at `host.docker.internal`. **Test** connects and creates Mastarr's movie and TV categories.

- **Enabled**: grabs and the queue use this client.
- **Remove completed**: remove torrents once they're imported and have met their seeding goals.
- **Remove failed**: remove failed downloads and their files.

**Remote Path Mappings** are for a client that sees the same files under different paths, such as qBittorrent on Windows saving to `M:\Torrents` while Mastarr sees `/nas/M/Torrents`. Map host `host.docker.internal`, remote path `M:\`, local path `/nas/M/`.

**Seeding Goals** (qBittorrent) set a ratio (uploaded ÷ downloaded), a seeding time and an inactive time. They're stored in qBittorrent's own limits; when a torrent reaches one, qBittorrent stops it and Mastarr removes it once imported. If qBittorrent is set to remove torrents itself, saving here sets it to stop them instead, so imports can finish first.

**Torrent Tools** flag stalled, seedless, stuck and slow downloads, delete RAR releases (which can't be imported), and keep the queue smallest first. They only touch Mastarr's categories.

**Speed Schedule** slows the clients down at set times, for example during the day while people stream: choose the hours (a window past midnight works), the days, and the slow download and upload limits. Mastarr switches the client's alternative speed limits (slow mode) on at the start and off at the end; the Queue's panel shows when it's on and can switch it by hand in between.

## NAS

The Windows app uses the network drives Windows has connected, so there's nothing to add here: map the share in File Explorer and use its drive letter. The rest of this section is for Docker.

Settings › NAS connects Mastarr to shares on a NAS and shows each as a drive letter, as Windows does. Imports hardlink when the downloads and the library are on the same share.

**SMB** (Windows file sharing): the NAS's name or IP address, the shared folder's name (as in `\\NAS\media`) and an account that can read and write it, or guest.

**NFS** needs no login: the NAS lets this computer in by its address. On a Synology:

1. Control Panel › File Services › NFS: turn on NFS.
2. Control Panel › Shared Folder › your share › Edit › NFS Permissions › Create, with this computer's IP address, Read/Write, and Squash set to "Map all users to admin".
3. The export path is the Mount path shown at the bottom of that dialog (for example `/volume1/media`).

**Options** takes extra mount options, comma separated, such as `vers=2.1` for an older NAS. **Test** checks reading, writing and hardlinking on the share. A share that drops is reconnected on its own (Settings › Schedules), and you're told if it stays away.

**Add Your Windows Drives** adds every mapped Windows drive at once: run `net use` in a Windows terminal, paste everything it prints, and each network drive becomes a share with the same letter, so paths look the same as on Windows. Each one is tested before it's added; a NAS that Windows knows by a name may need its IP address instead.

NAS shares need Mastarr's Docker image, started with `docker-compose.yml`, which gives it the permission to connect them.

## Plex

1. **Plex Account**: sign in with the admin's Plex account. It finds your servers and reads the libraries; its token is stored encrypted.
2. **Server**: pick a connection to your Plex Media Server, or enter a **URL override** if Mastarr reaches it another way (`http://plex:32400` inside Docker).
3. **Libraries**: switch on the movie and TV libraries to scan. Titles found there show as available and can't be requested again.
4. **Library Updates**: after an import, upgrade or rename, Plex scans just that title's folder. **Path mappings** are only needed when Plex sees your media at a different path than Mastarr.
5. **Watchlists**: synced watchlists, with **Reset** to look at every item again.

## Jellyfin

Settings › Jellyfin connects a Jellyfin server.

1. **Connect Jellyfin**: the server's address as Mastarr reaches it (a server on the computer running Docker is `http://host.docker.internal:8096`) and an administrator's username and password. Mastarr makes an API key named Mastarr on the server and keeps it encrypted. **Use an API key** connects with a key you made in Jellyfin's dashboard instead.
2. **External address**: where Watch on Jellyfin links go, when people reach Jellyfin at another address than Mastarr does.
3. **Libraries**: switch on the movie and TV libraries to scan. Titles found there show as available and can't be requested again. Recently added items are checked every 15 minutes and everything once a day (Settings › Schedules).
4. **Update the Jellyfin library after imports**: after an import, upgrade, rename or move, Jellyfin is told which folder changed and scans just that. **Path mappings** are only needed when Jellyfin sees your media at a different path than Mastarr, for example `M:\Movies` here and `/media/movies` in Jellyfin.

Plex-only features stay with Plex: Now Playing on the Dashboard, Viewers (watch history, Wrapped), watchlists and the custom posters. Watch Now works with either; what you've seen comes from Plex's watch history.

## Requests

- **Movie and series defaults**: the root folder, profile and availability an approved request uses. Only the requested seasons are monitored.
- **Watchlists**: which seasons a series on a watchlist requests, and whether removing an item from a watchlist cancels its pending request.
- **Watchlist RSS Feeds**: Plex watchlist RSS links (yours or friends'). Each new item becomes a request from the chosen user.
- **Friends' Watchlists**: the people your Plex server is shared with; switch someone on to request what they add to their Plex watchlist. See [Watchlists](#discover-watchlists).
- **Trakt** and **Simkl**: the Client IDs for Following › Lists.
- **Request karma**: see [Quotas and Request Karma](#discover-quotas-and-request-karma).


## Users

Users lists the people your requests come from: you and those your Plex server is shared with. Edit a user for their permissions, request quotas (leave blank for the defaults) and content rules: a minimum IMDb rating and the certifications allowed for their Plex watchlist auto-requests (none chosen allows all).

**Import Plex Users** adds the people your Plex server is shared with; they get the default permissions. **Defaults for New Users** applies to everyone imported, and to friends followed in Friends' Watchlists.

## Subtitles

- **Languages**: the languages to get. Get subtitles on a title's page searches for these.
- **By Themselves**: which titles get subtitles on their own when they're imported and by the scheduled search.
- **Minimum scores**: how well a subtitle must match the release to be picked on its own.
- **Sites**: OpenSubtitles.com (the biggest; a free account allows a few downloads a day), SubDL (a free API key), Addic7ed and YIFY (no account). A site that fails is paused for a while and shown on the page.

## Metadata

The TMDB API key (a v3 key or a v4 read access token; it overrides the `TMDB_API_KEY` setting in `.env`), the country used for certifications and Discover's "Domestic only", and the metadata language.

## Dashboard Link

Lets a dashboard of your own add titles to Mastarr through its Supabase project. Mastarr calls out to it every minute; nothing connects in. Give its **Supabase URL**, **Anon key** and **Sync token**, then **Test**. Off unless you turn it on.

## Schedules

How often each recurring job runs, from finding downloads to backups. Off stops a job running on its own; it can still be run from System › Tasks. A few housekeeping jobs always run daily.

## General

Instance name, application URL (used in links), log level, time zone (each listed once, by its name and its offset from UTC; typing a city finds its zone), and the media servers you use (**Use Plex**, **Use Jellyfin**), which decide which pages and settings show.

- **Language**: the language Mastarr's pages are in for everyone: English, Chinese, Hindi, Spanish, Arabic, French, Bengali, Portuguese, Russian, Urdu or Persian. Each person can choose their own on their Profile page. Titles, overviews and names come from TMDB in the metadata language (Settings › Metadata), and this guide stays in English. Arabic, Urdu and Persian text runs right to left, in the same layout.
- **API Key**: other apps use it as the `X-Api-Key` header, with full admin access, so keep it private. Regenerating it breaks anything using the old key until you update it.
- **Radarr and Sonarr apps**: tools made for Radarr or Sonarr (phone apps such as nzb360 or LunaSea, Homepage widgets, Overseerr or Ombi) can talk to Mastarr as if it were them. Give them Mastarr's address with `/radarr` or `/sonarr` on the end (`http://server:5656/radarr`) and this API key. They can list and add titles, read the queue, calendar, missing list, profiles and root folders, and start searches.
- **Claude (MCP)**: Mastarr is an MCP server at `/mcp`, so Claude can search the library, look up and add titles, change monitoring, profiles and root folders, start searches, renames and subtitle searches, delete titles, and read the queue, Wanted, history, calendar and status, as well as call any other part of Mastarr's API. It signs in with this API key, with full admin access. In Claude Code: `claude mcp add --transport http mastarr http://server:5656/mcp --header "X-Api-Key: <API key>"`. Claude asks before deleting titles or making other API calls that change things.
- **Tags**: label movies, series and indexers. Letters, numbers and dashes.
- **IMDb Ratings**: IMDb's ratings dataset, downloaded daily and matched to titles by IMDb id.

## Import from Arr

Settings › Import from Arr copies a Radarr or Sonarr library into Mastarr over their API: titles, monitoring, quality profiles, custom formats, quality definitions and tags.

1. Enter the app's URL and API key (Settings › General › API Key in Radarr or Sonarr). The key is only kept while the import runs.
2. Add path mappings if Radarr or Sonarr sees the library at a different path than Mastarr.
3. **Connect and preview** shows what comes over; nothing has been changed yet. Profiles and custom formats with the same name as Mastarr's are replaced.
4. Choose what to bring over and **Import** runs it in the background.

Let its queue finish first: downloads Radarr or Sonarr grabbed aren't finished by Mastarr.

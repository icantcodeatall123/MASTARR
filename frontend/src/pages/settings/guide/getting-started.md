# Getting Started

## What Mastarr Is

Mastarr does the jobs of Prowlarr, Radarr, Sonarr and Seerr in one app. It finds releases on your indexers, sends them to your torrent client, imports finished downloads into your movie and TV folders, keeps Plex and Jellyfin up to date and takes requests from the people you share them with.

Movies and TV are kept apart wherever Radarr and Sonarr differ: each has its own root folders, quality profiles, custom formats and naming.

## First Run

1. Create the admin account: the username and password you sign in with.
2. Choose your media server: **Plex**, **Jellyfin** or both. You can change this later in Settings › General.
3. Connect each one. For Plex, sign in with Plex and then choose the server in Settings › Plex. For Jellyfin, enter the server's address and an administrator's username and password; Mastarr makes its own API key on the server and links that account to yours. Your users sign in with their own Plex or Jellyfin accounts, and Mastarr reads your libraries to know what's already available.
4. Work through Settings in this order:
   - **Media Management**: add a movie and a TV root folder (where the libraries live).
   - **NAS**: if the library is on a NAS, add the share first so the root folders can point at it.
   - **Download Client**: connect qBittorrent, Transmission or Deluge.
   - **Indexers**: add TorrentLeech, a Torznab feed or a tracker from Prowlarr's list.
   - **Profiles**: check the quality profiles for movies and TV.
   - **Plex** or **Jellyfin**, **Requests** and **Users**: who can request what, and how much.

Coming from Radarr and Sonarr? Settings › Import from Arr copies their libraries, profiles, custom formats and tags. See [Import from Arr](#settings-import-from-arr).

## Signing In

Mastarr is yours alone: only admins sign in, with the username and password made at setup. The people your Plex server is shared with never sign in; what they add to their Plex watchlists becomes their requests (see [Watchlists](#discover-watchlists)), under the permissions, quotas and content rules set in Settings › Users.

Your avatar in the top bar opens your Profile and the theme. Choices like poster size and list views are kept with your account, so they follow you to every browser.

## Getting Around

- **Search**: the Search button in the top bar (or **Ctrl+K**, ⌘K on a Mac, anywhere) opens a box to jump to a page, a title in the library or a setting.
- **Notifications**: the bell in the top bar holds request updates and alerts for admins, such as a drive going offline or a download that keeps failing.
- **Light and dark**: the theme follows your system unless you choose Light or Dark in the avatar menu.
- **Paths**: Mastarr shows paths the way Windows does (`M:\Movies`) even though it runs in Docker. You can type them that way too.

## This Guide

Settings › User Guide covers every page in Mastarr. Use the search box to find a topic, or the contents on the left. The [Settings Reference](#reference) at the end lists every setting with what it does, read live from this copy of Mastarr.

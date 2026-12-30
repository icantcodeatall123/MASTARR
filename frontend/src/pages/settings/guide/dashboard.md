# Dashboard

## The Dashboard

The Dashboard is the admins' home page, at the top of the sidebar. It opens with a greeting and the library's live numbers (streams playing now, downloads in the queue, titles on disk and how much space they take; each links to its page and rolls to its new value when it changes), then the Blockbusters marquee and the Live tile (with Now Playing and Downloading Now in it). A strip of anything that needs you follows when there is something: drives offline, health warnings, failed or stalled downloads, downloads waiting for a manual import and requests to approve, each opening its page. Below that are Downloading Soon, Wanted and the Import Clock; the Pipeline and Sources; Library Makeup and Achievements; Recently Added and This Week on Plex; Drives; then Library Growth.

Mastarr opens on the Dashboard.

## Live

A tile with what goes in and out right now:

- **The graphs**: **In** is the torrent client's download speed (every torrent in it, not only Mastarr's); **Out** is everything going out, with Plex's streams drawn over the client's upload. Each has its own scale, so a stream still shows next to a big download. **15 min**, **1 hr** and **24 hr** pick how far back they go (remembered for you); point at a graph for the numbers at that moment. Mastarr keeps a day of these readings while it runs (every few seconds while a Dashboard is open, once a minute otherwise), so the graphs start empty after a restart.
- **Download**, **Streams** and **Upload** above them are the latest readings, rolling to each new one. Speeds here are in Mbps, the way Plex and internet plans give them.
- Beside it: whether the torrent client answers, how many indexers are working, the highest speed in and out over the chosen time, the next scheduled task (or what's running), the database's size, how long Mastarr has been up and its version.

Now Playing and Downloading Now sit under the graphs, in the same tile.

## Downloading Now

What the torrent client is downloading right now, live, at the bottom of the Live tile: how many are in the queue and the total speed, then each title with its poster, progress, speed (or paused, queued) and time left, the busiest first, two to a row on wide windows. A title links to its library page. **Queue** opens Activity › Queue for the rest.

## Weekly Summary

Once a week the admins get a note in the bell: how many movies and episodes downloads brought in and how much space they took, how many were upgrades, failed downloads that were replaced, new requests and plays on Plex. A quiet week sends nothing. Settings › Schedules sets how often it comes, or turns it off.

## Now Playing

Every stream on your Plex server right now, in the Live tile: the title (its poster and name open its library page when it's in your library), who's watching, the player, the quality (and what it's turned into when Plex shrinks it), LAN or WAN, bandwidth and whether it's a direct play, a direct stream or a transcode. Transcodes are marked in orange. The clock and the bar under each stream run on by themselves while it plays and catch up with what Plex reports every few seconds; paused streams stand still. Someone binge-watching a show gets an "Are you still watching?" badge. The stop button on a stream ends it, with a message the viewer sees (Plex's own one when you leave it blank); Plex allows this on servers with Plex Pass. The count of streams also shows next to Dashboard in the sidebar.

Now Playing needs Plex linked in Settings › Plex; with Jellyfin only, the Live tile leaves it and the streams out.

## Pipeline, Import Clock and Sources

- **Pipeline**: the last 30 days of downloads: how many were grabbed, imported and failed, the success rate, the typical time from grab to import and how many imports were upgrades. The chart shows each of the last 14 days, imports and failures stacked; point at a day for its numbers and how many were grabbed.
- **Import Clock**: when in the day imports land, as a 24-hour dial with midnight at the top. The middle shows the busiest hour, or the one you point at.
- **Sources**: where grabs came from (automatic searches, your own searches, RSS, interactive search), how many each indexer gave, and the release groups with the most files in your library.

## Library Makeup

What the files in your library are: dials for how much of what you monitor is on disk and how much is at its quality cutoff (movies and episodes apart), the resolutions of movies and episodes, the video codecs, and how many files have Dolby Vision, HDR10+, HDR, Atmos, lossless audio and surround sound. The line on top adds up how many days of video it all is. It reads what media info found (Settings › Media Management), so files not analysed yet count as unknown.

## Achievements

The ring counts the achievements you've earned. Next to it are the three closest to done, with how far along they are, and under them a wall with every one: blue once earned, gray until then. Point at one for its name, what it takes and your progress. **See all** lists them all with their progress, as milestones and badges.

- **Milestones** mark the library's size: the first title, then 100, 1,000, 10,000 and 25,000 titles, and 1, 10, 100 and 1,000 TB.
- **Badges** go from easy (your first grab, following someone, monitoring a collection) through the ones that take a while (a film in every genre, 100 films rated 8 or more, films from 50 countries, 100 remux files) to the very hard and niche (a film from every decade since the 1910s, ten silent films, 500 episodes of one series, a movie upgraded five times, five streams on Plex at once).

Earning one sets off a small celebration. Settings › Extras turns celebrations off, and with them new achievements.

## Downloading Soon and Recently Added

**Downloading Soon** lists the next titles you're waiting on (Discover's row, which moves here for admins): downloads already running first with their progress, then the rest counting down to the second to their release or air time. "Out now" means it's out and Mastarr is looking for it.

**Recently Added** shows the last dozen titles downloads brought in, newest first, with their quality; a series' episodes from the same run share one poster, and upgrades say so. Library imports and disk scans aren't counted. Activity › History has every import.

## This Week on Plex, Wanted and Drives

- **This Week on Plex**: plays, hours watched and people over the last seven days, plays a day, the most watched title and the most active person (from Server Stats).
- **Wanted**: missing, below the cutoff, and upgrades the search gave up on, for movies and episodes. Each number opens its list.
- **Drives**: each drive you track in File Management › Drive Space, as a bar of movies, TV, other files and free space (point at a part for its size) and when it'll be full at the pace of the last 30 days' downloads (library imports of folders already on the drive don't count). Under two months turns orange.

## Library Growth

Titles and size on disk at each month's end, as the library stood then (the earlier of when Mastarr or Plex added each title), with the sizes of the files you have now. Point at a chart for a month's numbers.

**Downloaded a day** under it shows how much downloads brought into the library each day over the last 30 days (a file counts once, however many episodes it holds; library imports don't count).

## Blockbusters

Discover's Blockbusters row lives on the Dashboard for admins: movies in theaters now with great reviews, on a Hollywood marquee (Settings › Extras turns the marquee into a plain row). On holidays it bills something seasonal instead. It follows Discover's filters.


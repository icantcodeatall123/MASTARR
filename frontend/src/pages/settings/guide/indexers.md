# Indexers and Searching

## Adding Indexers

Settings › Indexers › Add:

- **TorrentLeech** signs in with your site login (the session is kept encrypted).
- **Torznab** takes a feed URL and API key, from Jackett or any Torznab tracker.
- **More Trackers** lists every site in Prowlarr's indexer definitions. **Update list** downloads the latest definitions; they're refreshed on their own too (Settings › Schedules).

Each indexer has switches for RSS, automatic search and interactive search, a **priority** from 1 (highest) to 50 (lowest) that breaks ties between otherwise equal releases, and tags (an indexer with tags only searches titles that share one). **Test** checks the login and the search before saving.

An indexer that keeps failing is paused for a while and retried, longer each time, as Prowlarr does; its card shows the last failure.

**IRC announces** (TorrentLeech): with **Grab from IRC announces** on, Mastarr sits in TorrentLeech's announce channel and judges each new upload the moment it's announced, grabbing what you want minutes before RSS sync would see it. It needs an IRC nick (registered with NickServ, with its password), and your IRC key from your TorrentLeech profile, which gets the invite to the channel. The indexer's card shows whether it's connected. RSS sync keeps running as before, for anything announced while it was away.

## Searching Your Indexers

A movie's or series' **Search** tab searches every indexer at once: movies the way Radarr searches (the IMDb id first, then title and year), episodes the way Sonarr does (S01E05, season packs or air dates for daily shows). To find a title, use the search bar at the top of every page.

A finished season is searched as a season first, and season packs are grabbed before single episodes. Season searches also look in the plain TV category on top of the indexer's TV categories, since trackers such as TorrentLeech keep season packs there (TV Boxsets). A pack still has to meet the quality profile; when the only packs are worse than what you want, the episodes are grabbed one by one.

Results show quality, size, age, seeders and flags such as freeleech, each judged against the title's quality profile. **Grab** sends the release to your torrent client. Filter the results by text and sort by age, title, indexer, size or peers.

## How Releases Are Judged

Every release found by RSS sync or a search goes through the decision engine ported from Radarr and Sonarr:

- **Quality profile**: which qualities are wanted (higher in the list is better; qualities in one group are equal), the cutoff where upgrades stop, the language, and a size limit.
- **Custom formats**: conditions on the release name, source, resolution, edition, language and more, each scored per profile. A release must reach the profile's minimum score; higher scores win, and an upgrade must improve the score by the minimum increment.
- **Quality definitions** (Settings › Profiles, under the profiles): the smallest and largest size for each quality, in MB per minute of runtime.
- **Delays** (Settings › Indexers › Options): automatic grabs can wait a few days after a movie comes out, or hours after an episode airs, so better releases have time to appear.

**Unwanted versions** (Settings › Indexers › Options) are never grabbed automatically: upscaled releases (a lower resolution blown up, such as "Upscaled" or "AI upscale" in the name) and 3D releases (3D, SBS, Half-OU), each with its own switch, and releases with burned-in subtitles, movies and episodes alike, unless **Allow hardcoded subs** is on.

A release that fails a rule is rejected with the reason shown. Interactive grabs of a rejected release ask first.

## Custom Formats

Settings › Custom Formats holds the formats for movies and TV separately. A release matches a format when every required condition matches and, for each type of condition, at least one of that type matches.

**Import** takes formats as JSON exported from Radarr or Sonarr or copied from TRaSH Guides (extra keys such as `trash_id` are ignored). **Test a Release Title** shows which formats match a name and what each profile scores it.

## Quality Profiles

Settings › Profiles lists the movie and TV profiles. Order the qualities, check the ones you want, and group qualities that should count as equal (as Radarr's Edit Groups does). **Copy** makes a profile for the other media type with the same qualities, cutoff and upgrade setting; custom format scores, the language and the size limit stay with each kind.

Deleting a profile that's in use asks which profile its titles switch to.

Under the profiles, **Quality** sets the smallest, preferred and largest size of each quality, in MB per minute of runtime, for the same media type.

## RSS Sync and Scheduled Searches

- **RSS sync** reads each indexer's newest releases and grabs anything you're waiting on.
- **Search again** looks again for monitored titles that are out but missing, once they're past the delays.
- **Upgrades** search a batch of titles below their cutoff each run.

How often each runs is in Settings › Schedules. Searches you start yourself always run.

## Parser

System › Parser shows how Mastarr reads a release name: title, year, season and episodes, quality, language, edition and release group, using the same rules that judge indexer results.

# Movies and TV

## Adding Titles

The search bar at the top of every page finds titles on TMDB (**Add movie** or **Add series** under its results), as does **Add New** on the Movies and TV pages. Besides a title you can search:

- a folder name with the year, like `Heat (1995)`
- `imdb:tt0113277`, `tmdb:949`, and for series `tvdb:81189`

When you add a title you choose:

- **Root folder**: the title's folder is created inside it when the first file is imported.
- **Quality profile**: which releases are wanted. **None** means you manage the title by hand: it's never searched or grabbed automatically.
- **Minimum availability** (movies): when searching starts. *Announced* as soon as TMDB has it, *In Theaters* once it's in theaters, *Released* once it's out on disc or streaming.
- **Monitor** (series): which episodes are wanted. *All episodes* (except specials), *Future*, *Missing* (no file yet, plus future), *Existing* (already have files), *Recent* (aired in the last 90 days, plus future), *Pilot*, *First season* or *Last season*.
- **Series type**: *Standard* for S01E05 numbering, *Daily* for shows released by air date.
- **Tags**: indexers with a tag only search titles that share it.

To add several at once, tick the box on each result; ticks stay while you search for the next one. **Add** in the bar at the bottom opens one window for all of them: with **Same settings for all** on, one set of choices applies to every title; turn it off and each title gets its own settings, opened one at a time.

## Library Import

Library Import (in the sidebar under File Management) finds folders already in your root folders that aren't in the library yet, matches them to TMDB and adds them in one go. Pick **Movies** or **Series** at the top right, then the root folder. Check the matches, fix any that are wrong with the search box on the row, then import. Folders that shouldn't be there can go: the bin on a row deletes that folder, and **Delete N with no match** deletes every folder TMDB found nothing for. They go to the Recycle Bin when it's on; only folders no title uses can be deleted here.

## The Library

The Movies and TV pages show the library as posters or a list. Nothing sits on the posters themselves, so custom posters' titles stay clear: a tray down the right of each poster holds its marks, from the top:

- **How much of it is on disk**, one mark: a blue book with a tick (all of it), a blue dashed book (some of a series' episodes), a down arrow (downloading now), a calendar (not out yet), a red book (out and wanted, not downloaded yet) or a gray book (not downloaded, and Mastarr isn't looking for it).
- **Below the cutoff**: an orange up arrow while an upgrade is wanted, a red pause once the upgrade search gave up.
- **Managed by hand**: a crossed-out bookmark on titles that are unmonitored or have no quality profile.

Pages that mix movies and series (Discover, Similar, people's pages) add a movie camera or a TV first; the Movies, TV and Watch Now pages leave it out. The poster options menu lists every mark. The tray makes each card a little wider than its poster, so a row holds a poster or so fewer than before.

The menu next to the view switch sets the poster size and what shows under each poster. A card shows the title, then the year and content rating; **IMDb rating** adds IMDb's rating to that line (off until you turn it on, and then on every poster card in Mastarr), while **TMDB rating** and the other details each take a line of their own.

The **i** at the bottom of a poster's tray slides the title's details out beside it, as tall as the poster: its ratings, overview, status, profile and file (for a series, episodes on disk, next airing and size). Scrolling or clicking anywhere else slides it back.

**Must see in 4K** (in the Show list, and a Custom Filters field) picks out titles whose picture is the point: Interstellar, 2001: A Space Odyssey, Lawrence of Arabia, Planet Earth, as opposed to good films that look no better in 4K, like La La Land or The Evil Dead. It counts a list of known showcases, and acclaimed titles (IMDb, else TMDB) made for the big screen: science fiction, fantasy, adventure, westerns and war films with scenery and scale (space, deserts, battles, nature), and nature documentaries; comedies, horror, romances, musicals and black-and-white films aren't. Use it to decide what deserves a 4K copy, and with Downgrade for what doesn't.

**Custom Filters** (next to the Show list) narrow the page with rules of your own on almost anything a title has: its ratings and votes, runtime, dates, studio or network, tags, the file's resolution, codecs, HDR, audio channels and languages, subtitles, bitrate, release group, size, and some odd ones worked out from them (title length, words in the title, size per minute, release decade or month, the gap between the file's runtime and the listed one, days from release to added). A filter matches every rule or any rule, shows how many titles match as you build it, and is kept with your account under the name you give it. Every one of those fields is also in the Sort list.

Sorting by title skips a leading "The", "A" or "An", as Radarr and Sonarr do: The Matrix sorts under M.

Select titles (click the check on a poster, or Shift-click for a range) to search, edit, tag or delete them together. Bulk edit can change the root folder (moving the folders), profile, monitoring and availability.

**Downgrade** replaces big files with smaller ones: pick the titles (a custom filter on resolution 2160p, or on size, finds the 4K ones), choose a smaller quality profile, and their files go to the Recycle Bin, the titles switch to that profile and Mastarr searches for copies that fit it. A series is replaced season by season, every season it has files in. The dialog says how much space the files take.

## A Title's Page

A movie's or series' page shows its details, then tabs:

- **Files**: the file with its quality, media info and custom formats; delete it or get subtitles here.
- **Search**: every indexer is searched for the title and each release is judged against its profile. Rejected releases say why; grabbing one asks first.
- **History** and **Blocklist** for this title.

**Edit** changes the profile, availability, folder, tags and monitoring; its **Rename files** shows how the files would be renamed under the naming settings and renames them. A movie without a file offers **Manual import** in its Files tab, to bring in a file you already have; anything else goes through Activity › Manual Import.

Series pages list seasons and episodes, each with its own monitor switch and search. **Watch on Plex** opens the title in Plex Web when Plex has it, and **Watch on Jellyfin** in Jellyfin's web app when Jellyfin has it.

**Similar** at the bottom lists related titles: very similar ones you don't have first, with Get or Request, then yours.

## Monitoring and Upgrades

A monitored title is searched for when it's missing and upgraded until its file reaches the profile's cutoff. Unmonitored titles stay in the library but are left alone.

Moving titles to a profile with a higher cutoff (on their page or with bulk edit) searches for the upgrade right away, instead of waiting for the scheduled search.

A series that has ended, with every aired episode on disk, stops being monitored by itself, so it's no longer searched (Settings › Media Management › Unmonitor finished series, on). It stays in the library, and its files keep their quality.

Wanted › Missing lists monitored titles without a file; Wanted › Cutoff Unmet those whose file is below the cutoff. Both can be searched from there. After a few upgrade searches that find nothing better, a title is set aside and the admins get an alert; **Look again** on Cutoff Unmet puts it back in the scheduled search.

## Collections

Collections groups your movies into their series (Jaws, Toy Story) and suggests acclaimed collections to start: the franchises of the most-voted and best-rated films, those whose films are rated well by many, leaving out the ones you have. Monitor a collection to add its movies once they're in theaters, with the collection's own root folder and profile. Movies you delete from a monitored collection aren't added again.

## Following

Following › People & Studios: search for an actor, director, writer or studio (or paste an IMDb `nm` id). **Follow** them to hear what they have new: when a title of theirs comes out that you don't have, the bell tells you (what was out when you followed doesn't count). **Monitor** them to have their new titles, in the credits you choose, added as they come out; titles you delete aren't added again. Stop monitoring and they're still followed; unfollow and they leave the page. The page lists the monitored ones, then the ones you only follow.

Following › Lists holds lists from Trakt, Letterboxd, TMDB, MDBList and Simkl; see [Lists from Other Sites](#discover-lists-from-other-sites).

## Watch Now

Watch Now helps you pick something from the library tonight:

- **Shelves**: Never Seen, Highly Rated; Short on Time; Recently Added.
- **Movie Match**: tell it about your night, then say yes or no to the movies that fit (the arrow keys work too).
- **Roulette**: set a length and a genre, look at the wheel, then spin.
- **Six Degrees**: pick two actors and Mastarr finds the shortest chain of shared films between them, using only the films you have. Films join once their cast has been read from TMDB, which happens in the background.

Movies open on Plex, or on Jellyfin when Plex doesn't have them. Watch history comes from Plex, so the "haven't seen" parts need Plex linked in Settings › Plex.

## Subtitles

A title's Files tab shows the subtitles it has and the languages it still wants. **Get subtitles** downloads the best match from the subtitle sites in Settings › Subtitles; **Choose** lists every match with its score so you can pick one. Scores at or above your minimum are shown in green.

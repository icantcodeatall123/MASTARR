# Discover and Requests

## Discover

Discover is the front page for everyone but admins (theirs is the Dashboard). Its rows come from TMDB: Popular Movies and Series, Upcoming, genres, studios and networks. Popular Movies lists the ones you have first, then the rest; every other row leaves out what you have. Every card shows whether the title is in your library, with the same marks as the Movies and TV pages (a book with a tick when it's downloaded, a dashed one when some of a series' episodes aren't, a plain book when none of it is yet), and for titles that aren't, whether they're requested, processing or available on Plex.

- **Blockbusters**: movies in theaters now with great reviews, shown on a Hollywood marquee. On holidays it bills something seasonal instead (horror for Halloween, Star Wars on May the 4th). Admins find it on the Dashboard.
- **Downloading Soon** (on the Dashboard for admins): titles you're waiting on that aren't on disk yet, by the day they become available or their next episode. Follow the arrow for the full list.
- **Pad My Letterboxd Stats**, at the bottom: short films under 30 minutes you haven't watched on Plex. Letterboxd counts a short as a film like any feature, so each one adds to your total. Yours come first, then well-known shorts (the ones on Plex before the ones you don't have), each with its runtime.
- **See all** on a row opens it as a grid you can page through.
- The cog in the header holds Discover's filters (only what's available to download now, titles made in your own country, a minimum IMDb rating) and the switches for its extra rows. A dot on the cog means a filter is on.

## Title Pages

Opening a title you don't have shows its details: ratings, cast, crew, the trailer and Similar titles. Cast and crew link to their person pages; studios to theirs.

An admin opening a title that's already in the library goes straight to its library page instead.

## Requesting

- **Request** asks an admin for a title. For a series you choose the seasons.
- **Get** (admins, and users allowed to auto-approve) adds it to the library and searches for it straight away.
- Your requests are under Requests, with where each one stands: pending, approved, downloading, available or declined.

Admins approve or decline requests on the Requests page, in Manage in the sidebar; its row there turns green while requests wait for approval. An approved request adds the title with the defaults from Settings › Requests; the admin can change the root folder and profile per request.

## Quotas and Request Karma

Each user can have a limit of movies and seasons per number of days (Settings › Users, or the defaults for new users). The request dialog shows how many are left.

**Request karma** (Settings › Requests) gives people who watch what they ask for extra requests each quota period: up to the number you set, by the share of their requests they've watched on Plex in the last 180 days, once they have three requests there. 0 turns it off.

## Watchlists

Plex users allowed to auto-request get their Plex watchlist turned into requests: add a title to the watchlist and Mastarr requests it, judged by that user's content rules. Each item is looked at once; reset a watchlist in Settings › Plex to look again.

For the people your server is shared with, use **Friends' Watchlists** in Settings › Requests: it lists everyone with access to the server, and switching someone on reads their watchlist through your own Plex account and requests what they add, in their name (they're imported as a user first if they aren't one yet, with the default permissions). Their quotas and content rules apply, and their requests wait for your approval unless you give them auto-approve in Settings › Users.

- It works for anyone on your Plex friends list; sharing a server with someone makes them a friend. "Watchlist not shared" means they aren't.
- Plex only shows a friend's watchlist when their privacy settings let friends see it (in Plex: Settings › Privacy › Watchlist, set to friends or anyone). A private watchlist reads as empty.
- Friends' watchlists are checked every 20 minutes unless you change it in Settings › Schedules (as often as every 5 minutes), and right away when you switch someone on. Each check asks Plex once per friend, and once more for every 100 titles on a long watchlist, with a short pause between.

Watchlist RSS feeds (yours or a friend's) work the same way, from Settings › Requests, with a chosen user's name and rules on the requests.

## Lists from Other Sites

Following › Lists turns lists into requests. Paste the list's address, choose who the requests are from, and Mastarr requests each new title once.

- **Trakt** needs a Client ID: create an app at trakt.tv/oauth/applications (any name, redirect URI `urn:ietf:wg:oauth:2.0:oob`) and paste its Client ID into Settings › Requests.
- **Letterboxd**, **TMDB** lists (themoviedb.org/list/…) and public **MDBList** lists (mdblist.com/lists/…) need nothing.
- **Simkl** follows your own lists: plan to watch, watching, completed, on hold or dropped. Create an app at simkl.com/settings/developer, paste its Client ID on the Lists page, then **Connect Simkl** and enter the code it shows at simkl.com/pin. Follow the list's address on Simkl (…/movies/plantowatch), or `simkl:plantowatch` for movies and shows together (`simkl:movies:plantowatch` for one kind).
- **IMDb lists** can't be read from IMDb's site (it refuses anything that isn't a browser). Export the list on IMDb (the list's ⋯ menu › Export) and upload the CSV with **IMDb export**: its titles are requested once. Upload a new export to pick up later additions.

## Calendar

The Calendar shows movies by release type (theaters, digital, physical) and episodes at their air time, colored by whether they're downloaded, downloading, missing or unmonitored. **Up Next** above it counts down to the next releases.

**Subscribe** gives an iCal link for Google Calendar, Outlook or Apple Calendar. The link contains your API key: keep it private.

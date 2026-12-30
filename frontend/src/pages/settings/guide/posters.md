# Posters

Library › Posters makes custom artwork for the titles Plex has, in one look across the library, and uploads it to Plex. It works like Posterizarr: textless art is found first, then drawn with an overlay, a border and the title.

## What It Makes

Choose what to make on the **Sources** tab:

- **Posters** for movies and series (2000×3000)
- **Season posters**, each with its label (SEASON 1, or Specials for season 0)
- **Backgrounds** (3840×2160)
- **Title cards**: an episode's still with the episode title and SEASON 1 · EPISODE 4
- **Collection posters** for Plex's movie collections

**Make Posters** asks first, then goes through the library and makes what's missing; images already made are kept, so later runs only do new titles. **Make Every Image Again** (the ⋯ menu) starts over, the ones you chose by hand included. To run it on a timetable, set **Make custom posters** in Settings › Schedules.

With **Make them for new titles** on, a title gets its images a few minutes after it's imported, once Plex has scanned it. Nothing happens by itself until you've made posters for the library once.

## Where the Art Comes From

Sources are searched in the order of the **Sources** list: TMDB, Fanart.tv, TheTVDB and Plex itself. Within each source the **Languages** list decides, top first. **Textless** is art without any words on it, which suits the title Mastarr draws. Art from anything but the first source is marked a **Fallback** on the Library tab.

- Fanart.tv and TheTVDB need their own API keys (both free). TheTVDB's PIN is only for subscriber keys.
- Plex's own artwork is never textless, so it's only used when the list has another language.
- Images narrower than the smallest width are passed over.

## The Look

The **Style** tab sets the look for each kind of image, with a live preview: the test pattern, or any title you pick under the preview. Nothing changes until you save.

- **Overlay**: a dark gradient rising from the bottom (its strength), or a PNG of your own drawn over the art.
- **Border**: its width and color.
- **Title**: the title, or the title's logo for posters and backgrounds. The text is as large as fits its box, between the smallest and largest size, and wraps onto more lines when it needs to. **New line at** breaks the title at those symbols, separated by `|` (` - ` and `:` by default).
- **Long titles**: with **Two lines** on, a title that would come out smaller than the size you set on one line goes onto two, each as big as fits, and the box grows upwards to hold the second line (downwards for text at the top of the box). A title with one of the **New line at** symbols breaks there; others break between the words where the two lines come out most even.
- **Label**: the season or episode line; `{season}` and `{episode}` are replaced.

Add fonts (.ttf or .otf) and overlays (.png) with the upload buttons next to them.

## One Title

Click a title on the Library tab to see its images. Pick any of the art found for it, or **Upload Your Own**; with **Add the style** off, your image is used as it is. Images picked by hand are kept by later runs. **Start Over** makes the title's images again; **Plex's Own** puts back the artwork Plex chose, for the poster, the background, and the season posters and title cards Mastarr sent, and says whether it worked: Mastarr checks with Plex afterwards, and tells you when Plex kept the upload or has no artwork of its own to go back to. A title on Plex's own artwork shows what Plex shows, is marked so, and later runs leave it alone until you pick an image for it or start it over.

## On the Movies and TV Pages

With **Show these posters there** on (the **Sources** tab), the Movies and TV pages and each title's page show the posters made here instead of TMDB's. Titles you put back on Plex's own artwork keep TMDB's poster.

Your posters carry the title, so the name under each one says it twice. Turn on **No title under posters that have it on them** and the Movies and TV pages leave it out under those posters: the ones Mastarr drew the title on, and images you uploaded or imported as they are. A poster made without the title keeps its name underneath.

## Plex and the Asset Folder

Images are saved in the asset folder (in Mastarr's config unless you choose one) as `Movies/<folder>/poster.jpg`, `background.jpg`, `Season01.jpg` and `S01E04.jpg`, the layout Kometa reads. Each is uploaded to Plex once and again only when it changes.

Label a title in Plex with the **skip** label (`skip_mastarr`) and Mastarr leaves it alone.

From the ⋯ menu, **Back Up Plex's Artwork** saves what Plex shows now, **Restore the Backup** uploads it again, and **Put Plex's Own Back** returns every title (seasons, episodes and collections too) to Plex's artwork, and runs leave them on it. Titles that leave the library lose their images on the next run.

## Import a Folder

Images someone else made can come in all at once: a Kometa or Posterizarr asset folder, or sets downloaded from ThePosterDB or MediUX. Choose **Import a Folder** in the ⋯ menu and pick the folder; every image in it (and its subfolders) is matched to a library title by its name, used as it is (or with your style when **Add the style** is on), sent to Plex and kept by later runs like an image picked by hand.

Names Mastarr understands:

- a folder per title: `Heat (1995)/poster.jpg`, `background.jpg`, `Season01.jpg`, `S01E04.jpg` (Plex's `folder.jpg`, `fanart.jpg` and `season01-poster.jpg` too)
- one folder of files: `Heat (1995).jpg`, `Heat (1995)_background.jpg`, `Breaking Bad (2008)_Season01.jpg`, `Breaking Bad (2008)_S01E04.jpg`
- ThePosterDB's set names: `Breaking Bad (2008) - Season 1.jpg`, `- Specials`, `- S01E04`

A title is found by an id tag in the name (`{tmdb-949}`, `{imdb-tt0113277}`), its folder name, its title and year, or its title alone when no other title shares it. Folders named Movies or TV settle a name both a movie and a series have. Images that match nothing are listed in the log.

"""Library > Posters (Mastarr's rebuild of Posterizarr, https://github.com/fscorrupt/Posterizarr).

Posterizarr is a PowerShell script around ImageMagick; this is the same idea in Python with Pillow, inside Mastarr:
textless artwork from TMDB, Fanart.tv, TheTVDB or Plex (in the order Settings asks, languages in order, xx first),
cropped to 2000x3000 posters and 3840x2160 backgrounds and title cards, with a gradient (or an overlay image of your
own), a border and the title (or the title's logo) fitted into a text box, season posters labelled SEASON 1, title cards
labelled SEASON 1 • EPISODE 4, then uploaded to Plex and kept in a Kometa-style asset folder.

- `fonts`: the fonts in the image and the ones you add; `compose`: the drawing; `sources`: where artwork comes from;
  `service`: runs (everything, one title, new titles), backups, restores, resets to Plex's own artwork.
"""

# Credits

Mastarr is free software under the [GNU General Public License, version 3](LICENSE). Much of it is a port of, or closely
follows, the projects below. [docs/PORTING.md](docs/PORTING.md) lists which file came from where, and ported files name
their source at the top.

| Project | What Mastarr takes from it | Licence |
|---|---|---|
| [Radarr](https://github.com/Radarr/Radarr) | Movie release parsing, qualities, custom formats, the decision engine, naming, imports, download clients | GPL-3.0 |
| [Sonarr](https://github.com/Sonarr/Sonarr) | The same for TV | GPL-3.0 |
| [Prowlarr](https://github.com/Prowlarr/Prowlarr) and [its indexer definitions](https://github.com/Prowlarr/Indexers) | Indexers, Torznab, the Cardigann engine | GPL-3.0 |
| [Tautulli](https://github.com/Tautulli/Tautulli) | Plex statistics | GPL-3.0 |
| [Seerr](https://github.com/seerr-team/seerr) | Requests, permissions, availability, watchlists | MIT (below) |
| [bklit-ui](https://ui.bklit.com) | Charts | See `frontend/src/components/charts` |
| [visx](https://github.com/airbnb/visx) | Chart patterns | MIT (`frontend/src/components/charts/patterns/LICENSE-visx-pattern`) |

Ideas also came from Bazarr, Posterizarr, Kometa, Pulsarr and autobrr. Movie and TV data comes from TMDB; Mastarr uses
the TMDB API but is not endorsed or certified by TMDB. Mastarr is not affiliated with any of these projects.

## Seerr's licence

MIT License

Copyright (c) 2020 sct

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

"""Metadata: TMDB v3, the IMDb ratings dataset, certifications and image caching (spec: Metadata).

- tmdb.py     TMDB v3 client (Seerr server/api/themoviedb + externalapi: rate limit, TTL cache), v3 key or v4 token
- mapping.py  TMDB details -> movie_metadata / series_metadata rows (Radarr MapMovie rules, Seerr certification pick)
- lookup.py   add-new search: term parsing (Radarr SearchForNewMovie, Sonarr SearchForNewSeries, Seerr search
              providers), detail enrichment and IMDb ratings
- imdb.py     the IMDb non-commercial title.ratings.tsv.gz import (daily task)
- images.py   TMDB image cache (Seerr lib/imageproxy.ts)
- service.py  key resolution, the shared client, tasks and health checks
"""

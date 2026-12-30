from fastapi import APIRouter

from mastarr.api.v1 import arrimport, auth, branding, calendar, collections, customformats, dashboard, dashboardlink, discover, downloads, events, explore, extras, history, importlists, indexers, jellyfin, library, maintenance, metadata, movies, nas, notifications, people, plex, posters, qualities, requests, schedules, series, serverstats, settings, storage, subtitles, system, tags, users, watchnow

router = APIRouter(prefix="/api/v1")
for module in (auth, branding, users, settings, tags, qualities, customformats, metadata, movies, series, library, indexers, downloads, nas, history, system, maintenance, notifications, arrimport, calendar, plex, jellyfin, requests, importlists, discover, collections, people, posters, subtitles, storage, serverstats, extras, explore, watchnow, dashboard, dashboardlink, schedules, events):
    router.include_router(module.router)

"""Decision engine (Radarr/Sonarr src/NzbDrone.Core/DecisionEngine).

- core.py         decisions, rejections, priorities, config values the specifications read
- profile.py      the quality profile the specifications work with (QualityProfile + QualityModelComparer)
- upgradable.py   UpgradableSpecification (identical in Radarr and Sonarr)
- context.py      what specifications look up: quality definitions, indexers, queue, blocklist, history
- movie/          Radarr's specifications, comparer and DownloadDecisionMaker
- tv/             Sonarr's episode and season-pack specifications, comparer and decision maker
"""

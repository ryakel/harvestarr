# 6. Getting media from indexers and streaming services

**Status: proposed.** Requested by the owner: look in both places for a missing item. Facts are
from Sonarr and Radarr source and a running Prowlarr 3.2.1. Nothing here is built.

**What already works.** Prowlarr can sync its indexers into Sonarr and Radarr. For those, the
Search button (ADR 5) already covers every Prowlarr indexer.

**Proposal.** One interactive search on a missing item, listing candidates from all sources:

| Source | Search | Obtain |
|---|---|---|
| Prowlarr | `GET /api/v1/search` | Hand to Sonarr or Radarr |
| Newznab or Torznab, directly | `t=tvsearch`, `t=movie` | Hand to Sonarr or Radarr |
| YouTube and other streaming | yt-dlp, with the Stream Harvestarr matching rules | Harvestarr downloads, stages, validates, imports |

**Handing over** uses `POST /api/v3/release/push`. Sonarr or Radarr then checks the release against
its own quality rules, sends it to its own download client and imports it. Harvestarr needs no
Usenet or torrent client. The alternative, grabbing through Prowlarr, would leave Sonarr and Radarr
not knowing what the download was for.

**To settle with real containers before building:**

- A push is judged like an RSS release, so it is probably rejected for an unmonitored item. Say
  so instead of turning monitoring on.
- Download links from Prowlarr and indexers can contain an API key, and Sonarr and Radarr log pushed
  links. Never log, store or show one in Harvestarr.
- A movie that Radarr doesn't track can't be pushed. Adding it is a separate, approved action.

**Order.** Prowlarr first, then direct indexers, which share its parsing and the handover.
Streaming follows with Phase 3. Each needs a user's choice; nothing is grabbed automatically.

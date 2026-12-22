# 6. Getting media from indexers and streaming services

**Status: accepted. Prowlarr and streaming (ADR 7) are built. Direct indexers are proposed.**

**What already worked.** Prowlarr can sync its indexers into Sonarr and Radarr. For those, the
Search button (ADR 5) already covers every Prowlarr indexer.

**Decision.** One interactive search on a missing item lists candidates from all sources. The user
picks one; nothing is grabbed automatically.

| Source | Search | Obtain | |
|---|---|---|---|
| Prowlarr | `GET /api/v1/search` | Hand to Sonarr or Radarr | Built |
| Newznab or Torznab, directly | `t=tvsearch`, `t=movie` | Hand to Sonarr or Radarr | On hold, see ADR 8 |
| YouTube and other streaming | yt-dlp, with the Stream Harvestarr matching rules | Harvestarr downloads, stages, validates, imports | Built |

**Handing over** uses `POST /api/v3/release/push`, the second permitted write. Sonarr or Radarr
checks the release against its own rules, sends it to its own download client and imports it.
Harvestarr needs no Usenet or torrent client. Grabbing through Prowlarr instead would leave Sonarr
and Radarr not knowing what the download was for.

The rules of ADR 5 apply: Allow Searches must be on, the item and queue are rechecked, it is
sent once, and it is recorded. In addition:

- **The application says what a release is.** Its `parse` endpoint is asked when listing results
  and again before sending. Only a release for exactly the chosen item can be grabbed. Season packs
  are shown but can't be, because they would touch other episodes. Anything else is counted, not shown.
- **Links stay on the server.** They can contain Prowlarr's API key. The browser gets a random id
  that lasts 30 minutes, so it can't supply a link of its own either.
- **Links must point at Prowlarr itself**, or be a magnet. Otherwise an indexer could have Sonarr or
  Radarr fetch any address on the network.
- **Not during a search.** A grab is refused while the application is still searching for the item.
- **Missing answers are shown.** Prowlarr silently leaves out indexers it has paused, so those
  are named beside the results.

**Found with real containers** (`tests/contract/test_prowlarr.py`):

- An unmonitored item is declined with "not monitored". Harvestarr shows that and does not turn
  monitoring on.
- A release with an unparseable title gets a 400 from Radarr and "Unknown Series" from Sonarr.
- Prowlarr builds download links from the address it was asked on. Sonarr and Radarr must
  therefore be able to reach it at the URL entered in Harvestarr.

**Limits.** The link, with Prowlarr's key in it, does go to Sonarr or Radarr, which may log it.
A movie that Radarr doesn't track can't be grabbed; adding it would be a separate action.
Torrent releases have only been tested with synthetic servers.

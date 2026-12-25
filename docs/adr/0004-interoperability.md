# 4. Being an indexer and download client

**Status: accepted, for Sonarr.**

**Decision.** With Let Sonarr Choose on, Sonarr uses Harvestarr as a Newznab indexer and as a SABnzbd
download client. It needs both, because a search result alone can't deliver a stream. Harvestarr's automatic pass still
finds which video is which episode. It then offers the video instead of downloading it, and
Sonarr decides, follows the download and imports it. Harvestarr writes nothing to Sonarr.

**Why.** Sonarr can weigh a stream against its other indexers by its own rules, with its own queue, history and
blocklist. That is its job, see [ADR 8](0008-boundaries.md).

**What stays Harvestarr's.** Sonarr trusts the name of a release, so a wrong video would import
cleanly. All limits of an automatic download therefore apply to an offer, and again when it is chosen: the stream is
automatic, the episode is monitored, missing, out and not excluded, and
`HARVESTARR_IMPORT_SERIES` includes it. Before and after the download, Sonarr is asked whether it still
lacks a file.

**Known limits.**

- Sonarr only sees what the last pass found. Its searches don't make Harvestarr ask the site.
- Between our last check and Sonarr's import, up to a minute or so, a better or worse file may arrive. Sonarr
  then applies its own upgrade rules.
- `HARVESTARR_LOCK_FILE` holds back our downloads. It can't hold back Sonarr's import of one that is done.
- A new offer means opening the video's page once, to learn its resolution. At most 20 in one pass.
- Not for Radarr. That would download movies without a click, which nobody has agreed to.

**Learned from running it,** with Sonarr 4.0.6 and 4.0.20:

- Sonarr moves the file, so the staging folder must be writable for it. If it isn't, the import fails and
  stays in its queue. The other way of importing only needs to read.
- An indexer that returns nothing at all fails Sonarr's test, so there is always one entry that it can't
  take for an episode.
- Sonarr sends any Usenet release to any Usenet client. The indexer has to name ours as its client, and
  ours refuses all files but its own.
- When it has imported a download, Sonarr removes it from the client. It also does that when the user gives up on it, so
  we ask whether the episode has a file.

**Rejected.** Emulating qBittorrent needs real torrent hashes and a much larger API. A blackhole folder
gives no progress or failure reporting.

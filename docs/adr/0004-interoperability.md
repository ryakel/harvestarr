# 4. Being an indexer and download client

**Status: proposed, for Phase 4.** From reading source only. Nothing is prototyped, so don't
advertise compatibility.

**Proposal.** A Newznab indexer paired with an emulated SABnzbd download client. The pair is
needed because a search result alone can't deliver a stream.

- qBittorrent emulation needs real torrent hashes and a much larger API.
- A blackhole folder is simplest, but gives no job ID, progress or failure reporting.
- Prowlarr was not examined.

**Minimum.** Indexer: `caps`, `search`, `tvsearch`, `movie`, at least one result for an empty
query, and a small valid NZB carrying our job ID. Client: `version`, `get_config`, `addfile`,
`queue`, `history`, and deletion from both.

**Main risk.** Sonarr trusts the release name we invent, so a wrong video would import cleanly.
Matching must be certain before a result is offered, not after it is grabbed.

**Other risks.** These are private expectations, not a supported plugin API, so test against
pinned versions. Short files are rejected as samples. Sonarr deletes completed downloads after
importing, so staging must be a dedicated directory.

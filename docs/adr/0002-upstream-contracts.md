# 2. How we read Sonarr and Radarr

Read from source on 2026-12-22: Sonarr `develop` f8e9c8e6 and v4.0.20.3014, Radarr `develop`
98b302f6 and v7.1.2.11103. Not yet confirmed against running instances.

**Use API v3 for both.** Sonarr's v5 API exists only in prereleases, which still serve v3.

**Fail closed.** These all raise and leave stored findings untouched: redirects (a wrong URL
base gives a 307), any status but 200, non-JSON, the wrong application, a missing required
field, a short paged read, a series that has episodes but returns none.

**Hold an empty library.** If the last scan found content and this one finds none, the result
is refused until the user confirms it on the Status page.

**Availability.** Radarr's `isAvailable` is always true when minimum availability is
"announced", so `status` decides and `isAvailable` can only hold a released movie back. An
episode is available once it has finished airing, as on Sonarr's own Wanted page.

**Ownership.** Radarr's `hasFile` can be null, so fall back to `movieFileId`. If neither is
present, fail. A collection's `missingMovies` means "not in the library", so completeness is
computed by joining to the movie list.

**Queue.** Paging past the end repeats an earlier page, so progress is judged by new IDs.
Items vanish when their download client is unreachable. When health reports that
(`DownloadClientCheck` as an error, or any `DownloadClientStatusCheck`), items not in the queue
are "unknown" rather than "not queued". Phase 2 must not start a search in that state.

**Cost.** Sonarr needs one request per series, since episodes can't be listed all at once.

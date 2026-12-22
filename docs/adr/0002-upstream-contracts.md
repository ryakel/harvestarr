# 2. How we read Sonarr and Radarr

Read from source on 2026-12-22: Sonarr `develop` f8e9c8e6 and v4.0.20.3014, Radarr `develop`
98b302f6 and v7.1.2.11103. The rules below that `tests/contract` covers are confirmed against
running Sonarr 4.0.6 and 4.0.20 and Radarr 5.8.3 and 7.0.3.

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
Items vanish within seconds when their download client is unreachable, and items not in the
queue are then "unknown" rather than "not queued". Two signals reveal it:

- Health, as an error from `DownloadClientCheck` or any `DownloadClientStatusCheck`. Measured on
  running instances, this took about five and a half minutes to appear.
- The log, where `DownloadMonitoringService` warns on each failed read. This covers the gap. A
  warning in the last ten minutes counts, so the state also stays "unknown" for a while after
  the client recovers.

Neither helps if the log is off or delayed at that moment, or if clocks differ by minutes. So
Phase 2 must recheck before starting a search, and never search while the state is "unknown".

**Cost.** Sonarr needs one request per series, since episodes can't be listed all at once.

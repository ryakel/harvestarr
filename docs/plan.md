# Plan and backlog

## Done: Phases 0 and 1, read-only discovery

Every Phase 1 acceptance criterion has a test:

| Criterion | Test |
|---|---|
| Missing movies and episodes in one interface | `test_default_view_shows_only_wanted_and_released` |
| Monitored and unmonitored are distinguished | same |
| Repeated scans create no duplicates | `test_scan_is_idempotent_and_never_writes` |
| Exclusions persist | `test_exclusions_persist_across_scans_and_can_be_undone` |
| An unavailable upstream creates no false results | `test_a_bad_upstream_changes_nothing` |
| No upstream writes | `test_only_get_can_leave_the_process` |

`make browser` drives the main flows in Chrome. `make contract` checks the adapters against real Sonarr and Radarr containers. Not yet proven:
large libraries, anime and daily series, and items without TVDB or TMDB IDs.

## Next

1. Links from an item to its page in Sonarr or Radarr. Needs a separate external URL setting.
2. Library, Calendar and poster views.

## Phase 2: review and native actions

Done: searches in Sonarr and Radarr, with a history (`docs/adr/0005`). Left:

1. Interactive search through Prowlarr, handing the chosen release to Sonarr or Radarr
   (`docs/adr/0006`)
2. The same for Newznab and Torznab indexers directly
3. Say whether a search found anything
4. Adding an untracked movie to Radarr, snoozing, notifications

## Phase 3: streaming acquisition

Before moving any code, record Stream Harvestarr's matching decisions as fixtures, from
v1.11.0 (`cbbdea8`). Behaviour that must survive:

- One definition of "is this the episode", used by both the filter and the final check
- A null title is rejected, never matched, and never aborts a playlist
- Collections are never handed to the downloader
- `require` and part checks read the raw title, before any site rewrite
- `strict_parts` is off by default
- `webpage_url` before `url`
- Playlists are published only when read completely, and searched flat

What should change: it downloads straight into the library and only asks Sonarr to rescan.
Harvestarr should stage, validate, import, then confirm the file is recognised.

## Later

Phase 4 interoperability (`docs/adr/0004`), Phase 5 Silo, AI matching and MCP, Phase 6
production readiness, Phase 7 migration.

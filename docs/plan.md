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

`make browser` drives the main flows in Chrome. `make contract` checks the adapters against real Sonarr and Radarr containers. A made-up library of
60,000 episodes and 5,000 movies scans and pages without trouble. Not yet proven: anime and daily series, and items without TVDB or TMDB IDs.

## Next

The Library is done: every movie and series as of the last scan, as posters or a table. Browsers get
posters through Harvestarr, so they need neither the address nor the key of Sonarr or Radarr. The Calendar is done: it shows what the last scan
found missing or upcoming, so it asks Sonarr and Radarr for nothing more, and leaves out what has arrived.

Reading requests from Seerr is done too: see [ADR 9](adr/0009-requests.md).

## Phase 2: review and native actions

Done: snoozing, notifications, searches in Sonarr and Radarr, with a history (`docs/adr/0005`), and interactive search
through Prowlarr, handing the chosen release to Sonarr or Radarr (`docs/adr/0006`). Left:

1. The same for Newznab and Torznab indexers directly. On hold, see `docs/adr/0008`
2. Import lists: seeing them, turning them on or off, and unblocking an item. Adding and removing
   movies and series is done, see `docs/adr/0010`

## Phase 3: streaming acquisition

Built, with what Stream Harvestarr can do: see [ADR 7](adr/0007-streaming.md) for what was kept and
what changed. Automatic downloads are off until turned on for a stream. Movies can come from a stream too,
but only on a click.

## Later

Phase 4 interoperability (`docs/adr/0004`), Phase 5 Silo, AI matching and MCP, Phase 6
production readiness, Phase 7 migration. Reading Stream Harvestarr's `config.yml` is done.

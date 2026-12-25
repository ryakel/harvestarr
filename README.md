# Harvestarr

Harvestarr finds what your Sonarr and Radarr libraries are missing and explains why.

**Status: early development.** Harvestarr only reads from Sonarr and Radarr, unless you allow
searches, grabs or imports. It never deletes anything in them, or changes what is monitored.

- **Missing Movies**: movies with no file, and collection entries Radarr doesn't track
- **Missing Episodes**: aired episodes with no file, including specials
- **Incomplete Collections**: what you own, and what would complete each one
- **Library**: every movie and series, as posters or a table, with what each one lacks
- **Calendar**: what is coming, and what came out but never arrived
- **Requests**: connect Seerr (formerly Overseerr) to see who asked for a missing item, and which requests never arrived,
  such as one that was approved but isn't in Radarr. Harvestarr only reads from Seerr
- **Why?**: every item shows what was checked, what is uncertain and what you can do next
- **Add and remove**: once you allow it, add movies and series to Radarr and Sonarr, or the rest of a
  collection, and remove them. Your files are never deleted
- **Lists**: see every import list in one place, turn one on or off, and unblock titles
- **Links**: open an item in Sonarr or Radarr, or Radarr's page for adding a movie it doesn't track
- **Search**: once you allow it for an application, have Sonarr or Radarr look for an item.
  Harvestarr first rechecks the item and the queue, and lists every attempt in History
- **Interactive Search**: see what your Prowlarr indexers have for an item and pick a release.
  Sonarr or Radarr then downloads and imports it, if it meets their own rules
- **Streams**: tell it which YouTube channel or playlist a series is on, or where to look for
  movies. Interactive Search then shows matching videos. Harvestarr downloads the one you pick,
  checks it and has Sonarr or Radarr import it. Set a series' stream to automatic, and it does this
  for every missing episode by itself. For movies, you always pick
- **Which goes first**: choose between indexers and streams, for everything or one series. Sonarr
  still picks the release and downloads it with its own client
- **Exclusions**: hide a movie, an episode or a whole collection, and it stays hidden
- **Snoozing**: hide it for a day, a week, 30 days or 90 days. If it is still missing then, it comes back
- **Notifications**: hear in ntfy, Pushover, Discord or a webhook what is still missing a day after release,
  and what needs you. See [Notifications](docs/notifications.md)

If Sonarr or Radarr is offline, half-answers, or suddenly claims to be empty, Harvestarr
keeps its last good results and says so on the Status page.

## Try it with made-up data

You need Python 3.15 or later, [uv](https://docs.astral.sh/uv/), Node 26 or later and ffmpeg.

    make setup
    make demo

Open http://127.0.0.1:8790. Or, with only Docker: `make docker-demo`.

To see how it handles an outage, run this and then choose Scan Now:

    curl -X POST 'http://127.0.0.1:17878/_fault?mode=offline'

Other modes: `empty`, `unauthorized`, `truncated-queue`, `client-lost`, `client-down`, `none`. The demo
Prowlarr on port 19696 also has `indexer-paused`. The demo Seerr is on port 15055.

## Run it for real

Download [docker-compose.yml](docker-compose.yml) into a new folder, and there:

    mkdir -p config
    PUID=$(id -u) PGID=$(id -g) docker compose up -d

Open http://127.0.0.1:8790 and create the login straight away: until you do, anyone who can
reach the page can create it. Then add Sonarr and Radarr under Settings > Applications,
and Prowlarr under Settings > Sources. Seerr, if you use it, is under Settings > Applications too. Use a Prowlarr URL that Sonarr and Radarr can reach too.

Tested against real Sonarr 4.0.6 and 4.0.20, Radarr 5.8.3 and 7.0.3, and Prowlarr 2.0.5 and 3.2.1, and Seerr 3.5.2,
Overseerr 1.34.0 and Jellyseerr 2.7.3, in disposable containers with tiny libraries (`make contract`). Older versions are not supported.

### Streams

Coming from Stream Harvestarr? Under Settings > Streams, choose Import config.yml. It shows what
would change first. Stop Stream Harvestarr before you make streams automatic, or both will download.

1. Give Harvestarr and Sonarr (and Radarr, for movies) the same extra folder, writable by Harvestarr, and enter it as the
   Staging Folder under Settings > General. It must not be inside your library.
   [How to set it up in Docker](docs/settings.md#staging-folder).
2. Under Settings > Applications, turn on Allow Imports for Sonarr or Radarr. If it sees the folder at
   another path, enter that path there.
3. Under Settings > Streams, add a series, or All Movies, and its channel or playlist. Test shows
   which missing episodes or movies it finds.

4. To download episodes without picking, turn on Automatic for a stream. After each scan, Harvestarr then
   takes the first match for every monitored episode that is missing and has aired. Check with Test
   first: a wrong match would be imported as that episode.

   Or leave the choice to Sonarr: turn on Let Sonarr Choose under Settings > Applications. Harvestarr then
   offers what it finds, as an indexer does. [How to set it up](docs/settings.md#let-sonarr-choose).

It does what Stream Harvestarr does, with the same matching rules. What differs is listed in
[ADR 7](docs/adr/0007-streaming.md). For videos that need a login, add a
cookies file under Settings > Streams, or enter a username and password for sites that take one. Only download what you
are allowed to.

### Settings

[docs/settings.md](docs/settings.md) explains the General page and how to set up the staging folder.

Almost everything is set in the interface. These environment variables remain. The first four are
also under Settings > General, and setting one here locks it there.

| Variable | Default | Meaning |
|---|---|---|
| `HARVESTARR_STAGING_DIR` | empty | Where videos wait for Sonarr or Radarr. Streams are off without it |
| `HARVESTARR_STREAM_DOMAINS` | `youtube.com,youtu.be` | Sites that streams may use |
| `HARVESTARR_SCAN_INTERVAL_MINUTES` | `60` | Time between scans, at least 5 |
| `HARVESTARR_LOG_LEVEL` | `INFO` | Log level |
| `HARVESTARR_IMPORT_SERIES` | empty | If set, only these series are ever imported and no movies, whatever the interface says. Such as `tvdb-series:12345`, separated by commas |
| `HARVESTARR_LOCK_FILE` | empty | An existing file. While another program holds a lock on it, no download or import starts |
| `HARVESTARR_URL_BASE` | empty | Path when behind a reverse proxy, such as `/harvestarr` |
| `HARVESTARR_TRUSTED_PROXIES` | `127.0.0.1` | Proxies whose `X-Forwarded-*` headers are believed |
| `HARVESTARR_PORT` | `8790` | Port |

## Monitoring

| Path | Login | Meaning |
|---|---|---|
| `/ping`, `/healthz` | no | The process is up |
| `/readyz` | no | The database and scheduler work |
| `/api/v1/health/discovery` | API key | 503 when results are out of date |

Send the API key from Settings > General as an `X-Api-Key` header.

## Development

Commit messages follow a format that sets the next version: see [docs/releasing.md](docs/releasing.md).

See [CLAUDE.md](CLAUDE.md) for how the code is organised, [docs/plan.md](docs/plan.md) for
the roadmap and [docs/adr](docs/adr) for why things are the way they are.

## License

GPL-3.0. Harvestarr builds on
[Stream Harvestarr](https://github.com/ryakel/stream-harvestarr). It is not affiliated with
the Sonarr, Radarr or Servarr projects. Icons are from Font Awesome Free (CC BY 4.0); the
typeface is Roboto (OFL 1.1).

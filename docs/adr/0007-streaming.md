# 7. Downloading from streaming sites

**Status: built. Importing into Sonarr, and later into Radarr, are permitted writes.**

Stream Harvestarr matches a series to a YouTube channel or playlist and downloads missing
episodes straight into the library. This brings that into Harvestarr with a safer last step.

**Kept.** The matching rules, exactly. `tests/fixtures/stream_harvestarr_matching.json` holds what
v1.11.0 (`cbbdea8`) decided for made-up titles, recorded by running its own functions, and the port
must agree. Also kept: lists are read flat and used only if read to the end, collections never
reach the downloader, YouTube Shorts are skipped, channel search, subtitles with one retry without
them, cookies, logins, several streams for a series, settings shared by streams (never a login for
another site), waiting after the air date, playlist order, output format and container, and pacing.
`stream_harvestarr_services.json` records how the original merged shared settings.

**Changed.**

| Stream Harvestarr | Harvestarr |
|---|---|
| Always downloads by itself | Only for streams set to automatic. Otherwise the user picks |
| Tries a failure again at every run | Waits 1 hour, then 2, 4 and so on, up to 24 |
| Limited to one series by `STREAM_HARVESTARR_MANAGED_SCOPE` | Limited to any number by `HARVESTARR_IMPORT_SERIES` |
| `STREAM_HARVESTARR_SCAN_LOCK` holds back scans | `HARVESTARR_LOCK_FILE` holds back downloads and imports. Scans only read |
| A setting takes effect after a restart | At once, from the interface |
| Writes into the library | Writes into a staging folder; Sonarr copies from there |
| Asks for a rescan | Asks for an import, then checks that Sonarr has that file |
| Any site yt-dlp knows | Only allowed sites, over https. The generic extractor is off |

**The import**, for one file and one episode, goes through `SearchClient` like the other writes:

1. Allow Imports must be on for that Sonarr, and `HARVESTARR_STAGING_DIR` set.
2. Before downloading: the episode must still be missing, the queue readable and without it, no
   search running, and Sonarr able to see the staging folder.
3. `ffprobe` must find picture and sound, and about the length the site states.
4. The checks of step 2 are repeated. Then `GET manualimport` has Sonarr judge the file. It must see one file
   of the same size, take it for exactly the chosen episode, and have no objection.
5. `ManualImport` is sent once, in copy mode, so Sonarr never changes our file.
6. It counts as imported once the episode has a file of that size. Then our copy is deleted.

If Sonarr objects or the outcome is unclear, the video is kept until the user removes it.

**Automatic downloads** are off for every stream until turned on. After a good scan, Harvestarr
goes through the open findings of those series that are monitored, not excluded and aired, and
queues the first match that is long enough: Sonarr is sure to decline a much shorter one as a sample,
by limits that are copied here. From there it is the same path as above, with every check, and the
episode must still be monitored. Specials count if they are monitored. It does not try an episode again if:

- Sonarr declined the video or the outcome is unclear, so there is a kept video to look at
- the user cancelled it

Removing the entry from the queue lifts that. If a video failed and another stream has the episode
too, that one goes next. Videos the user picked go before automatic ones. History marks what was
automatic.

**Settings** are all in the interface, and take effect at once. What the environment sets wins and is
locked there. Only what must exist before the interface does, and the two limits meant to be out of
its reach (`HARVESTARR_IMPORT_SERIES` and `HARVESTARR_LOCK_FILE`), stay in the environment.

**Moving over.** Settings > Streams imports a `config.yml`. The preview runs the real import and
rolls it back, so the two can't differ. `stream_harvestarr_config.json` records what the original
made of a made-up file, and the import must come to the same. Imported streams are not automatic
unless the user says so, Allow Imports stays off, and nothing is added twice. Sites in the file are
added to the allowed ones, which the preview shows. The file isn't kept.

**Movies.** A stream can also be for every movie that one Radarr lacks, with a channel or playlist
where films are. It takes the same path, with every check, and Radarr imports the file. What differs:

- **Only on a click.** Such a stream can't be automatic. A film's title is often a common word, and
  a wrong match would be filed as the film.
- **Its own matching rules**, because a stream isn't about one title. The title must be there as
  whole words. A year in the video's title must be the film's, give or take one. The length must be
  between 75% and 150% of what Radarr expects, checked in the list and again after the download.
- **Only movies in Radarr.** One that it doesn't track has to be added there first.
- `HARVESTARR_IMPORT_SERIES`, if set, rules out every movie.

**Slowing down.** When a site says so, everything waits, and longer each time until a download
works. Three refusals (403) in a row also pause everything, for 15 minutes. Queued downloads wait.

**Why our own checks matter.** According to Sonarr's source, `ManualImport` doesn't repeat Sonarr's
checks and replaces an existing file. Steps 2 and 4 are therefore ours to do.

**Tested with real Sonarr** 4.0.6 and 4.0.20 (`tests/contract/test_importing.py`): a video is copied
into the library, one much shorter than the episode is declined as a sample, and a file that
vanishes before the import is not mistaken for a success. The first two also with real Radarr.

**Limits.**

- Between the last check and the import, something else could give the episode a file, which
  Sonarr would then replace. Nothing but Sonarr itself could close that gap.
- A match by title can be the wrong video. `ffprobe` and Sonarr judge the file, not its content.
  With automatic on, nobody looks first.
- One download at a time. A restart ends the current one. Only automatic ones are tried again.
- Not every film has a length in Radarr. Then only its title and year are compared.

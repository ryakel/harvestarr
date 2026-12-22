# 7. Downloading episodes from streaming sites

**Status: built. Importing into Sonarr is a new permitted write.**

Stream Harvestarr matches a series to a YouTube channel or playlist and downloads missing
episodes straight into the library. This brings that into Harvestarr with a safer last step.

**Kept.** The matching rules, exactly. `tests/fixtures/stream_harvestarr_matching.json` holds what
v1.11.0 (`cbbdea8`) decided for made-up titles, recorded by running its own functions, and the port
must agree. Also kept: lists are read flat and used only if read to the end, collections never
reach the downloader, YouTube Shorts are skipped, channel search, subtitles with one retry without
them, cookies, and backing off when a site says to slow down.

**Changed.**

| Stream Harvestarr | Harvestarr |
|---|---|
| Runs on a timer | Starts only when a user picks a video |
| Takes the first match | Shows every match |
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

**Why our own checks matter.** According to Sonarr's source, `ManualImport` doesn't repeat Sonarr's
checks and replaces an existing file. Steps 2 and 4 are therefore ours to do.

**Tested with real Sonarr** 4.0.6 and 4.0.20 (`tests/contract/test_importing.py`): a video is copied
into the library, one much shorter than the episode is declined as a sample, and a file that
vanishes before the import is not mistaken for a success.

**Limits.**

- Between the last check and the import, something else could give the episode a file, which
  Sonarr would then replace. Nothing but Sonarr itself could close that gap.
- One download at a time. A restart ends the current one, and nothing resumes by itself.
- Not carried over yet: automatic downloads, a site login by username and password, shared settings
  for several series, waiting some time after the air date, and choosing which end of a playlist to
  prefer. The last two only matter once downloads are automatic, which needs its own decision.
- Movies are not supported.

# 9. Reading requests from Seerr

**Status: accepted.**

**Decision.** Harvestarr copies the list of requests from one Seerr, Overseerr or Jellyseerr, as often
as it scans, and compares it with what the scans of Sonarr and Radarr found. It never changes
anything there: approving, declining and retrying stay in Seerr.

**Why compare, when Seerr has a status.** Seerr says "processing" for a movie that is on its way, one that
nobody can find, and one that was deleted from Radarr last year. The last scan tells them apart.

**What we store.** For each request: what, who, when and its status. The API sends whole user records,
including email addresses. We keep one name, and cut an address at the `@` when Seerr has nothing better.

**What we don't claim.**

- "Not in Radarr" or "Not in Sonarr" needs a good scan of every one of them, later than the last
  change to the request. Otherwise the status is Not Checked.
- To tell "arrived" from "not in Radarr", scans now also store the TMDB ids of movies with a file.
- A 4K request counts as arrived only when Seerr says so. Harvestarr can't see which
  copy is the 4K one, or which Radarr is for 4K.
- A season with no episodes in Sonarr has not arrived.

**Titles.** The list has none. Harvestarr asks Seerr for each once, 25 at a time, and Seerr gets them from
TMDB. If that fails, the TMDB number is shown and it is tried again at the next read.

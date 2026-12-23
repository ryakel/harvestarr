# 5. Starting searches

**Status: accepted.** The first action that changes something in Sonarr or Radarr.

**Decision.** A user can ask Sonarr or Radarr to search for one missing item, using their own
`EpisodeSearch` and `MoviesSearch` commands. They then choose, download and import by their own
rules. Harvestarr never searches by itself, except where ADR 8 allows it.

- **Off by default**, and turned on per application with Allow Searches.
- **One permitted write.** `ActionTransport` checks the request itself, and lets out only a
  search command for exactly one id. ADR 6 later added a second. Scans still use the GET-only client.
- **Rechecked immediately before sending:** the application, its queue, and that the item is the
  same one and still has no file. If any of that can't be read, nothing is sent.
- **Refused** when the item is queued, its queue state is unknown, it is not out yet, or it was
  searched for in the last ten minutes. A new search takes a while to appear in the queue.
- **Never retried.** If the reply is lost, the result is "unknown" and counts as a search.
- **Recorded** before it is sent, whatever the outcome. The record outlives the application.

**Limits.** Something else can start the same download between the recheck and the search.
How a search ended is read from the text the application shows for it ("1 reports downloaded"), for up to an
hour. If that text ever changes, History says so instead of guessing.

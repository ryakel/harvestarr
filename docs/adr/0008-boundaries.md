# 8. What is Harvestarr's, and what is Sonarr's and Radarr's

**Status: accepted for sources. The last section awaits the owner's decision.**

**Decision.** Harvestarr chooses the *source*. Whoever owns the source does the rest.

| | Decides on a release or video | Downloads | Imports, names, upgrades |
|---|---|---|---|
| Indexers (Usenet, torrents) | Sonarr or Radarr, or the user in Interactive Search | Their download client | Sonarr or Radarr |
| Streams | Harvestarr's matching rules, or the user. For movies, always the user | Harvestarr | Sonarr or Radarr |

So Harvestarr has no connection to a Usenet or torrent client of its own. Sonarr and Radarr already
have one. A download that they didn't start is one they don't know about: they can't import it
reliably, replace it if it fails, or keep it from being downloaded twice.

**Precedence** is between streams and indexers, for everything or for one stream. Interactive Search
lists the first choice on top. For movies, that is all. For a series with an automatic stream:

- **Streams first.** The first matching video is used. If none matches or the download fails, it is
  the indexers' turn.
- **Indexers first.** A new episode is left to Sonarr for a number of hours, because it picks up new
  releases by itself. Then Sonarr is asked to search. If the episode is still missing an hour later,
  it is the stream's turn.

Asking Sonarr to search without a click is a switch of its own, off by default, and needs Allow
Searches too. It is the same permitted write as the button (ADR 5), with the same checks. At most 5
episodes are searched for after each scan and each at most once in 30 days, because indexers limit
requests. While the switch is off, "indexers first" only waits, counted from when the episode was
found missing, and "streams first" ends with the stream.

A stream that can't be read is not an answer, so it doesn't pass the turn on.

**Not Harvestarr's**, because Sonarr and Radarr do it: preferring Usenet over torrents (delay
profiles), ranking releases, quality profiles, watching indexers for new releases, retrying failed
grabs, upgrades and renaming. Harvestarr can't stop Sonarr from finding an episode by itself
before the stream does, or from replacing a stream's video with an upgrade its profile allows.

**Overlap that remains.** Interactive Search through Prowlarr shows what Sonarr's own interactive
search shows. It is worth having only to see indexers and streams side by side.

**To decide.** Talking to Newznab and Torznab indexers directly (ADR 6, "Next") would add only
indexers that are in neither Prowlarr nor Sonarr. The recommendation is not to build it.

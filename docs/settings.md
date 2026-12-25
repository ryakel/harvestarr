# General settings

What is under **Settings > General**, and what to enter. Changes take effect when you save, without
a restart. If a field is locked, an environment variable sets it: change it there and recreate the
container.

## If you only want to see what is missing

Leave everything as it is. You don't need a staging folder, and Harvestarr never needs your media
library.

## Scanning

**Minutes Between Scans** (60, at least 5). How often Harvestarr reads Sonarr and Radarr. With
automatic streams, each scan also looks for videos of missing episodes, so a short interval means
more requests to the site.

## Downloads

These are only for [streams](../README.md#streams).

### Staging Folder

Empty by default, and then nothing can be downloaded from a stream.

A video waits here while Harvestarr downloads and checks it. Sonarr, or Radarr for a movie, then
**copies** it into the library and Harvestarr deletes its own copy. If the import fails, the video stays here until you
remove it under Activity > Queue.

The folder must be:

- **the same folder for all.** Harvestarr writes to it, and Sonarr and Radarr read from it. Leave out
  Radarr if you don't want movies from streams
- **writable** by the user Harvestarr runs as (`PUID` and `PGID`)
- **outside your library**, and outside the root folders of Sonarr and Radarr. Harvestarr can't check this for you
- **apart from `/config`**
- **on a disk with room** for the largest video you expect

In Docker, create the folder on the host, mount it in each container, and enter the path **as
Harvestarr sees it**:

```yaml
services:
  harvestarr:
    volumes:
      - ./config:/config
      - /srv/staging:/staging
  sonarr:
    volumes:
      - /srv/staging:/staging
  radarr: # only for movies
    volumes:
      - /srv/staging:/staging
```

    sudo install -d -o 1000 -g 1000 /srv/staging

Use your own `PUID` and `PGID` instead of 1000. Then:

1. Under Settings > General, set Staging Folder to `/staging`. Saving fails if the folder isn't
   mounted or writable.
2. Under Settings > Applications, open Sonarr or Radarr and turn on Allow Imports.
3. If that application has the folder at another path, enter that path there as its Staging Folder. For
   example, if Sonarr already has `/srv` as `/data`, enter `/data/staging`, and don't mount it twice.

Before every download, Harvestarr checks that the application can see the folder. If it can't, the download
fails with the path it tried.

You can't change the folder while something is under way or kept in Activity > Queue.

### Let Sonarr Choose

By default, Harvestarr downloads the videos of automatic streams and has Sonarr import them. Instead, Sonarr can
treat Harvestarr as one of its indexers and decide by its own rules, such as your quality profile.
This is not available for Radarr.

1. Mount the staging folder in Sonarr so that Sonarr **can write to it**. It moves the video, and the import fails
   if it can't.
2. In Harvestarr, under Settings > Applications, open Sonarr, turn on Let Sonarr Choose and save. Open it again to see
   the addresses and the key for the next steps.
3. In Sonarr, under Settings > Download Clients, add SABnzbd with that host, port, URL Base and key. Set
   Client Priority to 50, so that nothing else goes there.
4. In Sonarr, under Settings > Indexers, add Newznab (Custom) with that URL and key. Under Advanced, **set Download
   Client to the one from step 3**. Otherwise Sonarr may send Harvestarr's videos to your real Usenet client.

Sonarr sees what Harvestarr's last scan found, and checks every 15 minutes or so. Only streams set to
Automatic are offered. Follow a download in either application's queue.

### Allowed Sites

`youtube.com, youtu.be` by default. Streams can only use these sites and their subdomains, so
`youtube.com` includes `www.youtube.com`.

Enter names only, separated by commas: `vimeo.com`, not `https://vimeo.com/`. At least one is
required. If you remove a site, streams that use it stop working.

Adding a site doesn't make it work: yt-dlp must support it. Only add sites you are allowed to
download from.

## Logging

**Log Level** (Info). Read the log with `docker logs harvestarr`. Use Debug to look into a problem,
then set it back.

## Security

**API Key.** For scripts and monitors:

    curl -H "X-Api-Key: $KEY" http://127.0.0.1:8790/api/v1/health/discovery

It opens the whole API, not only that check, so treat it like a password. See
[Monitoring](../README.md#monitoring) for which paths need it.

## Host

The page shows the URL base but can't change it. The URL base, port and trusted proxies are needed
before the page can open, so they are environment variables:

| Variable | Default | When you need it |
|---|---|---|
| `HARVESTARR_URL_BASE` | empty | The address has a path, such as `https://example.com/harvestarr` |
| `HARVESTARR_TRUSTED_PROXIES` | `127.0.0.1` | A reverse proxy handles HTTPS. Enter the address its requests come from, as Harvestarr sees it. Otherwise the login cookie isn't marked Secure |
| `HARVESTARR_PORT` | `8790` | The port inside the container must change. To change only the host's port, edit `ports:` |

The [README](../README.md#settings) lists every variable, including those that lock the fields above.

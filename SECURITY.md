# Security

Report vulnerabilities privately through GitHub's "Report a vulnerability" button, not in an issue.

What to know when running Harvestarr:

- Sonarr, Radarr and Prowlarr API keys are stored unencrypted in `/config/harvestarr.db`, which is
  created readable only by its owner. Protect that directory and its backups.
- The API never returns stored application keys, and won't reuse one for a different URL.
- Create the login right after the first start. Until then, anyone who can reach it can.
- With Allow Searches on, anyone signed in or holding the API key can start searches in that
  application and hand it releases, which may download files. It is off by default. If "Ask Sonarr to
  search without a click" is on as well, Harvestarr starts searches itself for series with an
  automatic stream.
- With Allow Imports on, they can also have Harvestarr download videos from the sites in
  Allowed Sites and have Sonarr import them. It is off by default, and never replaces
  a file that Sonarr already had when Harvestarr checked. For a stream set to automatic, this
  happens after each scan without anyone asking. `HARVESTARR_IMPORT_SERIES` limits all of it to the
  series you name, and can't be changed from the interface.
- Cookies files in `/config/cookies` give access to the account they came from. The API
  takes them in but never returns their contents. Use a separate account.
- A signed-in user can change the allowed sites and the staging folder. Set
  `HARVESTARR_STREAM_DOMAINS` and `HARVESTARR_STAGING_DIR` to prevent that.
- Usernames and passwords for streaming sites are stored unencrypted in the same database. The API
  never returns a password, and won't reuse one for another site or user.
- Grabbing a release gives Sonarr or Radarr a Prowlarr link containing Prowlarr's API key, and they
  may log it. Harvestarr itself never logs, stores or shows these links.
- After 10 failed logins, an address must wait up to 15 minutes. Restarting clears this. Behind
  a proxy that isn't in `HARVESTARR_TRUSTED_PROXIES`, all users share one address. It slows
  guessing from one place, not from many, so don't expose Harvestarr directly to the internet.
- Use HTTPS at your reverse proxy and set `HARVESTARR_TRUSTED_PROXIES`, so that session
  cookies are marked secure.
- A signed-in user can make Harvestarr send GET requests to any address it can reach, by
  adding an application. That is inherent to connecting to servers on your own network.
- Demo mode has no login. It uses a separate database and refuses application changes.

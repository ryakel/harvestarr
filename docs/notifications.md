# Notifications

Under **Settings > Notifications**, choose where Harvestarr sends messages, and which ones. There are
none until you add a connection.

## What it tells you

Sonarr and Radarr can already tell you what they grab and import. Harvestarr adds only what they don't know:

| Choice | Message |
|---|---|
| Missing | Monitored movies and episodes that are out and that nobody has found, once each. Items get a day after their release, because Sonarr and Radarr usually find them by then |
| Imported | A video from a [stream](../README.md#streams) is in your library |
| Problems | A stream's download failed, or its video needs your decision. Or Harvestarr couldn't read Sonarr or Radarr twice in a row, and when it can again |

What you exclude or snooze is left out. The first scan of an application is silent, because it finds everything there is.

## Where it sends them

| Type | URL | Token |
|---|---|---|
| Discord | In the channel's settings, under Integrations > Webhooks, copy the webhook's URL | None |
| ntfy | The topic, such as `https://ntfy.sh/my-topic` | An access token, if the topic needs one |
| Pushover | None. Enter your user key, or a group key, instead | An application token. Create an application for Harvestarr on [pushover.net](https://pushover.net) to get one |
| Webhook | Any address that takes a POST | Sent as `Authorization: Bearer`, if you enter one |

On ntfy.sh, anyone who knows a topic's name can read it, so choose one that can't be guessed.

A webhook receives:

```json
{"event": "missing", "title": "Sonarr is missing 1 episode", "message": "Harbor Lights - S01E02 - Low Tide"}
```

`event` is `missing`, `imported`, `problem` or `test`.

## Good to know

- Messages contain titles from your library, and go to the service you chose.
- The URL can hold a secret, so Harvestarr never shows it again, only its host. It never shows tokens or your
  Pushover user key again either.
- If the service is down, Harvestarr tries three times. Then the message is lost, and System > Status says so.
  It doesn't repeat what Pushover refuses, such as a wrong key, because Pushover blocks senders that do.

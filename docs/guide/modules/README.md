# Module setup guides

Each page explains what ERI does with one service, what you need, how to set it up, how to test it,
and its known limits. Most services are linked **per person** from *Settings → I miei collegamenti*
in the dashboard. Some are set up by the administrator on the server.

| Guide | Service | Who sets it up |
|---|---|---|
| [nextcloud-caldav](nextcloud-caldav.md) | Nextcloud files, Notes, calendar (CalDAV) and tasks | each person |
| [whatsapp](whatsapp.md) | WhatsApp number through the `wa-bridge` sidecar | administrator (server) |
| [immich](immich.md) | Immich photo metadata | each person |
| [paperless](paperless.md) | Paperless-ngx documents, routed by owner or tag | administrator (shared) |
| [home-assistant](home-assistant.md) | Home Assistant lights, climate, cameras | each person |
| [oidc](oidc.md) | Sign-in with an identity provider (Pocket ID as example), for the dashboard, apps and CLI | administrator (server) |
| [eri-cli](eri-cli.md) | The `eri` terminal client | each person |
| [android-apps](android-apps.md) | ERI Brain, ERI Chat, ERI Note, ERI Task on Android | each person |

For the other services (Jellyfin, Mealie and others), see [moduli-collegati.md](../moduli-collegati.md).

The packaged Chef (Mealie), Finance (Wealthfolio) and Health (Open Wearables) agents are
**experimental**: see [Stable and experimental](../../../README.md#stable-and-experimental).

Italiano: [README.it.md](README.it.md)

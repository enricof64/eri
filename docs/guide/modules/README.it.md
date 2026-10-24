# Guide di configurazione dei moduli

Ogni pagina spiega cosa fa ERI con un servizio, cosa ti serve, come impostarlo, come provarlo e quali
sono i limiti noti. La maggior parte dei servizi si collega **per persona** da *Impostazioni → I miei
collegamenti* nella dashboard. Alcuni li configura l'amministratore sul server.

| Guida | Servizio | Chi lo configura |
|---|---|---|
| [nextcloud-caldav](nextcloud-caldav.it.md) | File, Note, calendario (CalDAV) e attività di Nextcloud | ognuno |
| [whatsapp](whatsapp.it.md) | Numero WhatsApp tramite il servizio `wa-bridge` | amministratore (server) |
| [immich](immich.it.md) | Metadati delle foto Immich | ognuno |
| [paperless](paperless.it.md) | Documenti Paperless-ngx, instradati per proprietario o tag | amministratore (condiviso) |
| [home-assistant](home-assistant.it.md) | Luci, clima, telecamere di Home Assistant | ognuno |
| [oidc](oidc.it.md) | Accesso con un provider di identità (Pocket ID come esempio), per dashboard, app e CLI | amministratore (server) |
| [eri-cli](eri-cli.it.md) | Il client da terminale `eri` | ognuno |
| [android-apps](android-apps.it.md) | ERI Brain, ERI Chat, ERI Note, ERI Task su Android | ognuno |

Per gli altri servizi (Jellyfin, Mealie e altri) vedi [moduli-collegati.md](../moduli-collegati.md).

Gli agenti pacchetto Chef (Mealie), Finance (Wealthfolio) e Health (Open Wearables) sono
**sperimentali**: vedi [Stabile e sperimentale](../../README.it.md#stabile-e-sperimentale).

English: [README.md](README.md)

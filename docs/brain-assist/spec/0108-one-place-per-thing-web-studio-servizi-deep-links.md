## 108. One place per thing: web Studio, «Servizi», deep links (2026-10-27, branch `feat/studio-cleanup`)

**Web Studio** has the app's four tabs: Agenti · Catalogo · Strumenti · Skill. The «Hub» tab is gone: Catalogo
lists the instruction templates, then ONE list of the packaged agents and the configured hubs' agents
(`GET /v1/hub/catalog`, fallback the packaged presets) with real states: «Installa» (packaged: direct; hub: the
consent screen of §42.12), «Apri», «Aggiornamento disponibile» (the installed `hub.sha256` differs from the
catalogue's). The hubs' skills sit at the bottom of Skill. Strumenti shows a template a native integration
already covers (`/v1/integrations` item `template`, state connected or provided by the server) as «Integrato»
with «Configurato in Collegamenti ›» instead of «Aggiungi».

**Deep links.** `/?studio=<agents|catalog|tools|skills>&focus=<id>` opens the web chat on that Studio tab and
highlights the item (agent id, catalogue `key`, tool server slug); `focus` ≤ 80 chars, unknown tabs ignored.
`space=<id>` may precede it (§56). ERI Chat's «Installa / Aggiorna sul web ›» uses
`/?studio=catalog&focus=<key>`.

**Web admin «Servizi»** replaces «Connettori» and «Sorgenti»: the connector catalogue and shared services, the
server add-ons («da ambiente», from `/v1/integrations` kind `addon`) and the ingest pipelines. `?settings=connettori`
and `?settings=sorgenti` (and stored choices) open «Servizi». `settings.connectors` links to `servizi`.

**Apps show, the web edits.** *Superseded on 2026-11-08 by §182.1: settings are edited on the web first and the apps are in parity — they show AND edit the same values through the same server API; what follows stays valid for the integrations' configuration, which needs the web's forms.* ERI Brain's profile drops the Skill and GitHub cards for one «Collegamenti» card
(summary from `/v1/integrations`, rows «Configurato in … ›» to the web); device-only cards stay. ERI Work → Altro
shows read-only «Connessioni dello spazio» (`/v1/integrations` in the space, kind `space`) and «Agenti dello
spazio» (`GET /v1/agents` in the space) with links to `/?space=<id>&settings=spazi` and
`/?space=<id>&studio=agents`. No client computes a state.


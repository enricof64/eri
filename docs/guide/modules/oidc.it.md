# Accesso con OIDC (dashboard, app e CLI)

English: [oidc.md](oidc.md)

ERI non implementa il login. Un proxy davanti alla dashboard (oauth2-proxy) ti fa accedere con il tuo
provider di identità, e ERI cerca nel registro utenti l'indirizzo e-mail che riceve.
Questa pagina è solo un riassunto: le guide complete sono [`docs/deploy/oidc.md`](../../deploy/oidc.md)
e [`docs/deploy/reverse-proxy.md`](../../deploy/reverse-proxy.md) (in inglese).

## Accesso alla dashboard

- Catena: provider → oauth2-proxy → nginx → mem0-api. La **e-mail** è la chiave di collegamento.
  Lo stesso indirizzo deve esistere su un utente ERI attivo, altrimenti la richiesta viene rifiutata (403).
- La porta della dashboard che si fida dell'intestazione di identità non deve essere pubblicata. Il bordo
  (reverse proxy) deve eliminare gli `X-Forwarded-*` in arrivo.
- Esempio con Pocket ID (`docs/deploy/oidc.md` §4.1): in **Settings → OIDC Clients → Add client** imposta
  come callback `https://<tua-dashboard>/oauth2/callback`, attiva PKCE, poi copia client ID e secret in
  `OIDC_CLIENT_ID` e `OIDC_CLIENT_SECRET`. L'utente deve avere un'e-mail uguale a quella dell'utente ERI.

## Accesso dalle app e dalla CLI

Le app sul telefono e `eri login` possono accedere da sole presso il provider (ADR 0007, `docs/deploy/oidc.md` §8).

1. Presso il provider crea un client **pubblico** (senza secret): authorization code con PKCE S256 e device
   code grant. URI di redirect: `eri://oauth/callback/brain`, `.../chat`, `.../notes`, `.../tasks`. Scope:
   `openid profile email`.
2. Sul server imposta `ERI_APP_OIDC_CLIENT_ID`. L'issuer è `OIDC_ISSUER_URL` nel `.env` (il compose lo passa
   come `ERI_APP_OIDC_ISSUER`). Il nome sul pulsante è `ERI_APP_OIDC_NAME` (predefinito «Pocket ID»).
3. Le persone si collegano tramite il claim `sub` con `OIDC_SUB_MAP`, la stessa mappa dei server MCP.
   Un `sub` sconosciuto non ottiene nulla.
4. Altri provider, o più di uno: imposta `ERI_AUTH_PROVIDERS` con una lista JSON, oppure
   `ERI_AUTH_PROVIDERS_FILE` con un file che contiene lo stesso JSON. Il collegamento per e-mail è facoltativo
   (`"map": {"claim": "email", "registry": true}`) e accetta solo e-mail verificate.
5. Controllo: `GET /v1/auth/providers` elenca i provider configurati, senza mappature.

## Limiti

- Solo Pocket ID è stato davvero provato con questo progetto (`docs/deploy/oidc.md`). Le sezioni su Authentik
  e Keycloak della guida non sono una configurazione provata.
- Il front OAuth dei server MCP legge il documento di discovery del provider e accetta gli override
  `OIDC_AUTHORIZATION_ENDPOINT`, `OIDC_TOKEN_ENDPOINT`, `OIDC_JWKS_URI`. Il §4.1 della guida descrive un
  comportamento più vecchio con percorsi fissi di Pocket ID.
- Un accesso non OIDC è possibile con un modulo Python indicato in `ERI_AUTH_PLUGINS`. Serve a chi sviluppa.
- Togliere una persona dal provider non revoca i token dei dispositivi già emessi. Revocali dalla dashboard.

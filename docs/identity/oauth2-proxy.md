# brain-auth (oauth2-proxy v7.7.1) — cosa passa già, cosa aggiungere

Configurazione di riferimento di un'istanza `brain-auth` (valori inventati), come la mostra `docker inspect`:

```
--http-address=0.0.0.0:4180   --reverse-proxy=true
--provider=oidc               --oidc-issuer-url=https://auth.example.org
--client-id=…                 --client-secret=…
--redirect-url=https://brain.example.org/oauth2/callback
--upstream=http://mem0-dashboard:8769
--email-domain=*              --cookie-secret=…  --cookie-secure=true
--cookie-expire=720h          --cookie-refresh=30m
--skip-auth-route=^/sw\.js$   --skip-provider-button=true
--code-challenge-method=S256  --insecure-oidc-allow-unverified-email=true
```

## 1. Correzione a una premessa: l'identità la passa già

L'ipotesi di partenza («oauth2-proxy oggi non passa l'identità all'upstream»)
non regge alla documentazione. In oauth2-proxy v7 **due flag sono `true` per
default** e nessuna delle due è disattivata qui:

| Flag | Default | Descrizione ufficiale |
|---|---|---|
| `--pass-basic-auth` | `true` | "pass HTTP Basic Auth, X-Forwarded-User, X-Forwarded-Email and X-Forwarded-Preferred-Username information to upstream" |
| `--pass-user-headers` | `true` | "pass X-Forwarded-User, X-Forwarded-Groups, X-Forwarded-Email and X-Forwarded-Preferred-Username information to upstream" |
| `--set-xauthrequest` | `false` | "set X-Auth-Request-User, X-Auth-Request-Groups, X-Auth-Request-Email and X-Auth-Request-Preferred-Username response headers (useful in Nginx auth_request mode)" |
| `--pass-access-token` | `false` | "pass OAuth access_token to upstream via X-Forwarded-Access-Token header" |
| `--skip-auth-strip-headers` | `true` | "strips `X-Forwarded-*` style authentication headers & `Authorization` header if they would be set by oauth2-proxy" |

Quindi `X-Forwarded-Email` **arriva già** a mem0-dashboard su ogni richiesta
autenticata. Il pezzo mancante non è oauth2-proxy: è che nginx lo ricopia
indistintamente da chiunque (vedi `mem0-dashboard/nginx.conf`, che oggi lo sovrascrive) e che mem0-api ha
`BRAIN_TRUST_IDENTITY_HEADER=0`, quindi `ActorResolver._from_identity()` non lo
legge nemmeno.

**Non verificato direttamente.** Non ho potuto osservare l'header sul filo:
servirebbe un upstream che lo rispecchi (nuovo container) o un `docker logs`
del dashboard con `log_format` esteso — entrambi comportano una modifica.
Quanto sopra viene dalla documentazione 7.7.x, non da una misura.
Va misurato prima di fidarsene (`docs/deploy/oidc.md` §6.3).

## 2. Flag da aggiungere

Nessuna è indispensabile al funzionamento; servono a **non dipendere dai
default** e a rendere il contratto leggibile nel compose.

```yaml
      # Identità verso l'upstream: esplicita, non ereditata dai default.
      - --pass-user-headers=true      # X-Forwarded-User/-Email/-Groups/-Preferred-Username
      - --pass-basic-auth=false       # niente Authorization: Basic — il campo Authorization
                                      # sulla rotta /api/ lo usa già il token di servizio
      - --skip-auth-strip-headers=true  # cancella gli X-Forwarded-* del client (default, esplicitato)
      - --prefer-email-to-user=true   # X-Forwarded-User = email invece dell'opaque subject di Pocket ID
      - --set-xauthrequest=true       # opzionale: aggiunge X-Auth-Request-Email come riscontro incrociato
```

Attenzione a `--pass-basic-auth`: lasciarlo a `true` fa impostare a
oauth2-proxy un header `Authorization: Basic …`. Sulla location `/api/` nginx
lo sovrascrive comunque con `Bearer ${BRAIN_REST_TOKEN}`, ma su qualunque
rotta che non lo sovrascriva quel Basic arriverebbe all'upstream. Metterlo a
`false` toglie il caso limite.

`--prefer-email-to-user=true` è cosmetico per noi: `brain_core.auth` lega
l'utente tramite `Registry.by_email()`, cioè `X-Forwarded-Email`. Serve solo a
non ritrovarsi un UUID di Pocket ID nei log.

## 3. Il cambio che conta davvero: l'upstream

```yaml
      - --upstream=http://mem0-dashboard:8770   # era :8769
```

È questa riga a dare senso a tutto lo schema: la 8770 non è pubblicata
sull'host, quindi nginx sa che ciò che arriva lì è passato dall'autenticazione.
Confine di fiducia residuo: qualunque container sulla rete
`second_brain_second-brain-internal` può parlare con la 8770 e falsificare
l'identità. È lo stesso livello di fiducia che oggi hanno `BRAIN_ADMIN_TOKEN` e
`BRAIN_REST_TOKEN`, che stanno nell'ambiente di quei container — quindi non
peggiora nulla, ma va saputo.

## 4. GHSA-7x63-xv5r-3p2x — con questa configurazione è attivo, non teorico

L'advisory riguarda versioni **7.5.0 – 7.15.1** con `--reverse-proxy` **e**
regole di skip-auth. `brain-auth` è 7.7.1, ha `--reverse-proxy=true` e ha
`--skip-auth-route=^/sw\.js$`: tutte e tre le condizioni.

Riproducibile su un'istanza di prova con questa configurazione, con due GET di sola lettura:

```
$ curl -o /dev/null -w '%{http_code}\n' http://192.0.2.10:4180/api/v1/me
302                       # → login, corretto

$ curl -H 'X-Forwarded-Uri: /sw.js' http://192.0.2.10:4180/api/v1/me
200 {"user_id":"alice","is_admin":true,"via":"admin-token",…}

$ curl -H 'X-Forwarded-Uri: /sw.js' https://brain.example.org/api/v1/me
200 {"user_id":"alice","is_admin":true,"via":"admin-token",…}
```

La seconda riga è la parte grave: **da Internet, senza credenziali**, con un
solo header si ottiene l'API del Second Brain come amministratore, perché
nginx dietro inietta comunque `X-Admin-Token`. Non c'entra
`BRAIN_TRUST_IDENTITY_HEADER`: passa dalla porta del token, non da quella
dell'identità. Non è un effetto collaterale del lavoro sull'identità — esiste
adesso, ed è il motivo per cui va chiuso per primo.

Rimedi, in ordine di preferenza:

1. **Aggiornare oauth2-proxy a ≥ 7.15.2** e impostare `--trusted-proxy-ip`
   sull'IP di Caddy. Nota: dalla 7.15.2 il default resta permissivo per
   retrocompatibilità, quindi l'aggiornamento **da solo non basta**.
2. **Ripulire l'header al bordo (Caddy).** `brain.example.org` è servito da
   `/srv/appdata/caddy/Caddyfile` (riga ~630) con un `reverse_proxy
   192.0.2.10:4180` nudo. Basta:
   ```caddyfile
   brain.example.org {
       log
       reverse_proxy 192.0.2.10:4180 {
           header_up -X-Forwarded-Uri
           header_up -X-Forwarded-Email
           header_up -X-Forwarded-User
           header_up -X-Forwarded-Groups
           header_up -X-Forwarded-Preferred-Username
           header_up -X-Forwarded-Access-Token
           header_up -X-Auth-Request-Email
           header_up -X-Auth-Request-User
       }
   }
   ```
   (Caddy imposta di suo `X-Forwarded-For/-Proto/-Host`; è `X-Forwarded-Uri`
   che passa intatto dal client.)
3. **Togliere `--skip-auth-route=^/sw\.js$`.** Chiude la vulnerabilità perché
   ne rimuove il presupposto, ma riporta il deadlock del service worker
   descritto nel commento del compose: `/sw.js` tornerebbe un 302 di login e il
   browser non potrebbe più sostituire un service worker vecchio. Da usare solo
   come tampone d'emergenza.

Il rimedio 2 è indipendente da tutto il resto di questo lavoro e si applica in
30 secondi con un `caddy reload`.

## 5. Come si verifica che l'header arrivi davvero

Nessuno dei tre metodi richiede di fidarsi della documentazione.

**a. Dall'attore stesso, a valle (il più semplice, funziona solo a
`BRAIN_TRUST_IDENTITY_HEADER=1`).** Da browser autenticato su
`https://brain.example.org/api/v1/me`: se `via` vale `oidc` ed `email` è
l'indirizzo Pocket ID, la catena è completa. Se `via` vale `admin-token`
l'header non è arrivato (o non è creduto).

**b. Dai log di nginx, senza toccare l'applicazione.** Aggiungere un
`log_format` che stampi la variabile e guardare `docker logs mem0-dashboard`:
```nginx
log_format ident '$remote_addr $server_port "$request" '
                 'fwd-email="$http_x_forwarded_email" -> "$brain_identity_email"';
access_log /var/log/nginx/access.log ident;
```
Mostra insieme cosa è entrato e cosa esce, cioè esattamente il punto della
sovrascrittura. Richiede un `docker restart mem0-dashboard`.

**c. Rispecchiando la richiesta.** Puntare temporaneamente
`--upstream=http://<echo>:8080` su un container che rispecchia gli header
(`mendhak/http-https-echo`) e caricare `https://brain.example.org/`: si legge
l'elenco completo di ciò che oauth2-proxy emette. È il metodo definitivo ma
stacca la dashboard per il tempo della prova — da fare fuori orario.

Il controllo (a) è già automatizzato in `verify.sh`, che stampa `via` prima e
dopo l'attivazione e prova anche a falsificare l'header.

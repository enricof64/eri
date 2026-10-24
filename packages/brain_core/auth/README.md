# brain_core.auth — autorizzazione unificata

Un solo risolutore al posto dei quattro meccanismi che erano cresciuti separati
(`actor()` in `mem0-api/server.py`, `shared/rest_auth.py`, `shared/brain_auth.py`
e i controlli sparsi endpoint per endpoint).

| file | contenuto | importa FastAPI |
|---|---|---|
| `actor.py` | `Actor`, `ActorResolver`, `AuthConfig`, `Registry` | no (opzionale) |
| `deps.py` | dipendenze `Depends(...)` pronte all'uso | sì |
| `headers.py` | nomi degli header + `strip_forwarded()` | no |
| `test_auth.py` | test unitari, niente rete/DB/container | no (skip mirato) |

`actor.py` e `headers.py` non importano FastAPI: la stessa logica gira negli
MCP server e in qualunque script. `HTTPException` viene presa da FastAPI se
c'è, altrimenti da Starlette — sono la stessa gerarchia e FastAPI le gestisce
entrambe con lo stesso handler.

---

## Il modello

Un `Actor` è **chi chiama, come l'ha dimostrato, e su cosa può agire**:

```python
Actor(user_id="bob", is_admin=False, via="oidc",
      email="bob@…", scopes=["bob", "family", "assistant"])
```

`scopes` arriva già espanso: l'utente, i gruppi condivisi a cui appartiene
(`family`) e gli agenti che condividono un gruppo con lui — l'appartenenza di
un agente a un gruppo *è* la concessione dell'amministratore ai membri di quel
gruppo.

### Due domande diverse, tenute separate

| verifica | riguarda | esempio |
|---|---|---|
| `ensure_self_or_admin(uid)` | **configurazione** personale | collegamenti, servizi, token MCP |
| `ensure_scope(uid)` | **dati** | memorie, documenti, journal |
| `ensure_admin()` | registro e configurazione globale | creare utenti, connettori condivisi |

Bob *legge* i dati di `family` (`ensure_scope("family")` passa) ma non ne
gestisce i collegamenti (`ensure_self_or_admin("family")` nega). Confondere le
due è il modo più facile per regalare a un membro di un gruppo il controllo del
gruppo.

L'amministratore passa `ensure_scope` di chiunque. Non è una svista: chi può
riscrivere il registro potrebbe comunque concedersi ogni scope in una chiamata
sola, e fingere il contrario darebbe solo un falso senso di isolamento.

### Ordine di precedenza

```
identità OIDC  >  token admin  >  token MCP  >  token di servizio
```

**L'identità vince sul token di amministrazione, ed è il punto centrale del
modulo.** Dietro un proxy autenticante il token di servizio/admin viene
iniettato su *ogni* richiesta, identico per tutti: se vincesse lui, qualunque
utente connesso risulterebbe amministratore — l'esatto contrario di quello che
il login OIDC serve a stabilire. L'identità è l'informazione più specifica e
quindi decide.

Il token MCP precede quello di servizio solo perché è più restrittivo (porta
uno scope), quindi la scelta non può ampliare i privilegi. I due prefissi sono
comunque distinti (`sbmcp_` contro il valore di `BRAIN_REST_TOKEN`).

### Le quattro credenziali

1. **Identità OIDC** — `X-Forwarded-Email` impostato da oauth2-proxy. Letta
   **solo** se `BRAIN_TRUST_IDENTITY_HEADER=1`, perché è credibile unicamente
   quando nessuno può inviarla direttamente: su LAN aperta chiunque se la
   scriverebbe. `is_admin` viene dal registro (`brain_users.is_admin`), non
   dall'header. Un utente disattivato è negato: la disattivazione è l'unica
   revoca che abbiamo sull'identità, dato che la sessione la emette il proxy.
   Email autenticata ma non nel registro → **403**, mai un fallback silenzioso
   sul token admin (sarebbe una promozione travestita da fallback).
2. **Token admin** — `X-Admin-Token` == `BRAIN_ADMIN_TOKEN`, confronto a tempo
   costante. Se la variabile non è configurata il meccanismo è semplicemente
   spento (nessun 503: gli altri tre devono poter funzionare da soli).
3. **Token MCP** — `Authorization: Bearer sbmcp_…`, verificato da una callable
   iniettata (in mem0-api la funzione locale, altrove `POST
   /v1/mcp-tokens/verify`). `is_admin` resta **False** anche con scope `all`:
   è una credenziale consegnata a un client esterno, vede i dati ma non
   riconfigura il registro. Guasto della verifica → 503, mai passaggio.
4. **Token di servizio** — `Authorization: Bearer <BRAIN_REST_TOKEN>`, chiamate
   fra container. Scope `all` sui dati, `is_admin` **False**: quel token ce
   l'hanno ingest, mcp e dashboard; se desse privilegi amministrativi,
   compromettere un container qualsiasi basterebbe a riscrivere gli utenti.

Nessuna credenziale → **403**. `BRAIN_ALLOW_ANONYMOUS=1` ripristina il vecchio
comportamento mono-utente (attore = utente primario, senza privilegi), ma il
default è fail-closed.

### `strip_forwarded()`

`X-Forwarded-Email` vale come identità solo se **nessuno** può scriverselo. Un
proxy deve quindi *sovrascrivere* quegli header, mai propagarli: se li lascia
passare, il primo client che manda `X-Forwarded-Email: alice@…` diventa
Alice. È lo schema dell'advisory **GHSA-7x63-xv5r-3p2x** su oauth2-proxy
(header smuggling), dove header di identità già presenti nella richiesta in
ingresso arrivavano all'upstream senza essere ripuliti.

Si usa in due punti: in un gateway scritto in casa, *prima* di aggiungere gli
header autentici; e in un client interno che rigira una richiesta a un altro
servizio, per non trasportare un'identità raccolta dall'esterno.

```python
from brain_core.auth import strip_forwarded
upstream_headers = {**strip_forwarded(request.headers),
                    "x-forwarded-email": verified_email}
```

---

## Installazione nel servizio

Il modulo **non importa `server.py`**: il registro utenti arriva come callable,
così è testabile e riusabile dagli altri servizi.

```python
from brain_core.auth import deps

# registry() è già la funzione con cache 60s di mem0-api: restituisce
# {"users": {...}, "groups": {...}, "primary": "alice"}
deps.configure(registry_reader=registry,
               mcp_verifier=verify_mcp_token_local)   # opzionale
```

Un servizio che il registro lo legge via HTTP passa semplicemente un'altra
callable con la stessa forma di ritorno.

---

## Migrare un endpoint

### Prima

```python
@app.get("/v1/users/{user_id}/services")
def list_user_services(user_id: str,
                       x_admin_token: str = Header(""),
                       x_forwarded_email: str = Header("")):
    act = actor(x_admin_token, x_forwarded_email)
    uid = norm_user(user_id)
    require_self_or_admin(act, uid)
    ...
    return {"user_id": uid, "services": out, "actor": act}
```

Tre header ripetuti in ogni firma, tre chiamate da ricordare nell'ordine
giusto, e `rest_auth.allowed_user()` nascosto dentro `norm_user` — cioè lo
scope del token controllato in un punto diverso da tutto il resto.

### Dopo

```python
@app.get("/v1/users/{user_id}/services")
def list_user_services(user_id: str,
                       act: Actor = Depends(deps.self_or_admin())):
    uid = user_id.strip().lower()
    ...
    return {"user_id": uid, "services": out, "actor": act.as_dict()}
```

`act.as_dict()` restituisce esattamente la forma del vecchio dizionario
(`user_id`, `is_admin`, `via`, `email` + `scopes`), quindi la dashboard non
cambia.

### Le altre due forme

```python
# solo amministratore
@app.post("/v1/users/")
def create_user(req: UserCreate, act: Actor = Depends(deps.require_admin)):
    ...

# dati: basta che l'utente sia dentro lo scope (family, token MCP multi-scope…)
@app.get("/v1/memories/{user_id}")
def memories(user_id: str, act: Actor = Depends(deps.require_scope())):
    ...

# attore e basta, la regola la decide il corpo della funzione
@app.post("/v1/mcp-tokens/")
def create_token(req: TokenCreate, act: Actor = Depends(deps.require_actor)):
    if not act.is_admin and not act.allows(req.user_scope):
        raise HTTPException(403, "…")
```

`self_or_admin()` e `require_scope()` leggono l'utente dal **path param**
`user_id` (nome configurabile: `self_or_admin("owner_id")`), e in mancanza dalla
query string. Per un utente fisso: `self_or_admin(literal="alice")`.

---

## Test

```bash
cd /srv/second-brain
python3 -m pytest packages/brain_core/auth/test_auth.py -q
```

Nessuna rete, nessun database, nessun container: il registro è un dizionario
letterale e la verifica dei token MCP è una lambda. I test che usano
`TestClient` si saltano da soli dove FastAPI non è installato (`importorskip`),
il resto gira comunque perché `actor.py` non ne dipende.

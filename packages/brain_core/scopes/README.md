# brain_core.scopes — chi vede cosa

Risoluzione della visibilità per un Second Brain **multi-tenant**. Sostituisce
la regola implicita che oggi vive sparsa in `mem0-api/server.py`
(`merge_scopes()`, il blocco dentro `verify_mcp_token()`, `/v1/users/by-email`)
e in `brain_core.auth.actor.Registry.expand_scopes()`.

| file | contenuto | importa FastAPI |
|---|---|---|
| `resolver.py` | `ScopeResolver`, `Grant`, `Statement`, le funzioni SQL pure | no |
| `test_scopes.py` | test unitari, niente rete/DB/container | no |
| `labels.py` | chi **possiede** un dato ingerito (calendario, SiYuan, Paperless, Nextcloud, Wealthfolio) | no |
| `test_labels.py` | test unitari di `labels.py` | no |
| `spaces.py` | spazi personali e di lavoro: id, ruoli → capacità, scope di uno spazio, accesso dell'amministratore | no |
| `test_spaces.py` | test unitari di `spaces.py` e della regola «il lavoro non si fonde mai» | no |

Il modulo è una **libreria**: non importa nulla da `server.py`, non apre
connessioni, non conosce il web. Il registro utenti e i grant arrivano come
callable iniettate — la stessa convenzione di `brain_core.auth` — e vengono
richiamate al più una volta ogni `ttl` secondi (60 di default, come
`registry()`).

---

## Il modello

**L'isolamento è il default.** Un utente, appena creato, vede sé stesso e nulla
più: non sa che gli altri esistono. Ogni attraversamento è un **grant
esplicito**, una riga in una sola tabella:

```
brain_scope_grants(subject, object, mode, granted_by, created_at)
```

| `mode` | significato | vincolo | esempio |
|---|---|---|---|
| `member` | `subject` **appartiene** al contenitore condiviso `object` | `object` dev'essere `kind='shared'` | `alice → family` |
| `reader` | `subject` **può leggere i dati di** `object` | `subject` non può essere `shared` | `alice → assistant` |

### La differenza fra `member` e `reader`

Sono due relazioni diverse, non due sfumature della stessa.

* `member` riguarda un **contenitore**: `family` è un cassetto in cui si
  depositano dati che appartengono davvero a più persone (il mutuo, la casa).
  Essere membro dà accesso al cassetto — **non** agli altri membri. `family`
  non è un ponte: Alice e Bob sono entrambi membri e continuano a non
  vedersi.
* `reader` riguarda un **soggetto**: dà accesso ai dati di *quel* conto, e va
  concesso una persona alla volta. È così che un agente diventa visibile.

Nessuna transitività, in nessuno dei due modi. `scopes_of()` non espande
ricorsivamente i grant dell'oggetto: se così fosse, concedere `reader` su un
utente regalerebbe di rimbalzo tutto ciò che quell'utente ha ricevuto, e
nessuno saprebbe più dire cosa ha concesso guardando una riga.

### L'amministratore

`brain_users.is_admin` vede tutto: `scopes_of()` gli restituisce l'unione di
tutti gli account attivi. È una **scorciatoia calcolata dagli stessi dati**, non
un ramo logico separato — chi può riscrivere il registro può comunque
concedersi ogni grant in un colpo solo, e nasconderglielo darebbe soltanto un
falso senso di isolamento. Con una sola eccezione, non negoziabile: le email
altrui non escono mai da `visible_users()`, nemmeno per lui (vedi sotto).

### Perché l'isolamento è il default

1. **Un permesso mancante si nota, uno di troppo no.** Se manca, qualcuno lo
   chiede subito; se avanza, nessuno se ne accorge — semplicemente qualcuno
   legge dati che non doveva, e non c'è nessun segnale.
2. **Un grant è leggibile.** «Chi può vedere i miei dati?» è una query su una
   riga sola (`grants_of()`, direzione `incoming`). Con la visibilità dedotta
   dalle co-appartenenze bisognava ricostruirla incrociando tre tabelle e
   ricordandosi le eccezioni.
3. **Perché il caso reale non era esprimibile.** Vedi sotto.

---

## Il caso che il vecchio modello non sapeva esprimere

> «L'assistente è visibile a Alice ma non a Bob.»

Prima la visibilità di un agente era **dedotta dalla co-appartenenza a un
gruppo**: `alice`, `bob` e `assistant` sono tutti e tre in `family`, quindi
l'agente era visibile a *tutti* i membri o a *nessuno*. L'unico modo di
escludere Bob era togliere l'assistente da `family` — e allora spariva anche per
Alice.

Ora sono due fatti indipendenti:

```sql
INSERT INTO brain_scope_grants(subject, object, mode, granted_by)
VALUES ('alice', 'assistant', 'reader', 'root');   -- e basta questa riga
```

`test_agent_visible_to_one_person_only()` lo verifica, e lo fa su uno snapshot
di registro che contiene ancora le vecchie appartenenze: se il resolver le
leggesse, quel test fallirebbe.

---

## Le due domande

```python
from brain_core.scopes import ScopeResolver, SELECT_GRANTS_SQL

scopes = ScopeResolver(registry_reader=registry, grants_reader=read_grants)
```

### 1. Di chi posso leggere i dati?

```python
scopes.scopes_of("alice")          # {'alice', 'family', 'assistant'}
scopes.can_read("bob", "assistant") # False
scopes.relation("alice", "assistant") # 'reader'
```

Un utente **sconosciuto o disattivato ottiene l'insieme vuoto**, e un grant
*verso* un account disattivato non conta. La disattivazione è l'unica leva di
revoca immediata che l'amministratore ha (la sessione OIDC la emette il proxy),
quindi deve funzionare senza dover ripulire a mano le righe di quell'utente.

### 2. Di chi posso sapere l'esistenza?

```python
scopes.visible_users("alice")
# [{'user_id': 'alice', 'display_name': 'Alice', 'kind': 'human',
#   'active': True, 'is_admin': False, 'is_primary': True,
#   'emails': ['owner@example.com'],          ← solo le proprie
#   'memberships': ['family'], 'relation': 'self', 'is_self': True},
#  {'user_id': 'family', 'display_name': 'Famiglia', 'kind': 'shared',
#   'active': True, 'relation': 'member', 'is_self': False},
#  {'user_id': 'assistant', 'display_name': 'Assistant', 'kind': 'agent',
#   'active': True, 'relation': 'reader', 'is_self': False}]
```

La forma è **deliberatamente asimmetrica**: sé stessi con tutti i campi del
registro, gli altri con i soli quattro che servono a un selettore. In
particolare **mai le email altrui, sotto nessun privilegio, amministratore
incluso**: l'elenco amministrativo completo resta `GET /v1/users/`, che è un
endpoint di *configurazione*; qui si risponde a «cosa metto nel menù a
tendina», e un menù a tendina degli indirizzi non ha bisogno.
Neppure `memberships` esce per gli altri: rivelerebbe indirettamente chi altro
sta in un gruppo, cioè esattamente ciò che l'isolamento nasconde.

---

## Compatibilità con `mem0-api/server.py`

`ScopeResolver.merge_scopes(user)` ha **firma e tipo di ritorno identici** a
`merge_scopes()` in `server.py` (`List[str]`, l'utente sempre in prima
posizione), quindi la sostituzione è meccanica:

```python
_scopes = ScopeResolver(registry, read_grants)

def merge_scopes(user: str) -> List[str]:
    return _scopes.merge_scopes(user)
```

Differenze, tutte volute:

| | `server.py` oggi | qui |
|---|---|---|
| fonte | `brain_user_groups` | `brain_scope_grants` con `mode='member'` |
| utente disattivato | restituisce `[user]` | restituisce `[]` |
| ordine dei gruppi | quello del JOIN | quello di lettura dei grant (da qui l'`ORDER BY` in `SELECT_GRANTS_SQL`) |

`expand_scopes(user)` sostituisce sia `Registry.expand_scopes()` sia il blocco
dentro `verify_mcp_token()` che aggiunge gli agenti: stesso ruolo, ma gli agenti
arrivano dai grant `reader` invece che dalla co-appartenenza.

### Transizione

`grants_from_legacy_registry(reg)` deriva i grant `member` dalle vecchie
appartenenze, così il resolver si può montare **prima** che
`brain_scope_grants` sia popolata senza cambiare comportamento, aggiungendo poi
i `reader` uno alla volta. Non converte la regola sugli agenti: è proprio
quella che si vuole smettere di applicare, e generarla qui reintrodurrebbe di
nascosto il caso «o tutti o nessuno».

---

## Scritture

Il modulo **non apre connessioni**. `grant()` e `revoke()` restituiscono uno
`Statement` (SQL + parametri) e, se gli si passa una connessione, lo eseguono su
quella — **senza commit**: la transazione appartiene a chi possiede la
connessione, e un grant va spesso scritto insieme ad altro.

```python
stmt = scopes.grant("alice", "assistant", "reader", granted_by=act.user_id)
with conn, conn.cursor() as cur:
    stmt.execute(cur)
scopes.invalidate()          # automatico se si passa conn=…
```

`grant()` valida contro il registro (entrambi attivi, `member` solo verso un
`shared`, un `shared` non può essere soggetto, niente grant a sé stessi) e
solleva `ScopeError` — una `ValueError`, non una `HTTPException`: la traduzione
in 422 la fa il bordo web. `revoke()` invece non valida nulla: revocare
dev'essere sempre possibile, anche verso un utente nel frattempo disattivato.

`grants_of(user_id)` restituisce entrambe le direzioni annotate
(`outgoing` = cosa vedo, `incoming` = chi mi vede). Vanno mostrate separate: è
la seconda quella che la gente vuole controllare.

---

## Come alimentare i reader

```python
from brain_core.scopes import SELECT_GRANTS_SQL

def read_grants():
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(SELECT_GRANTS_SQL)
            return cur.fetchall()          # tuple: Grant.parse le accetta
    finally:
        conn.close()
```

Le righe possono essere tuple posizionali, dizionari (`dict_row`) o `Grant`
già costruiti. Una riga malformata (mode ignoto, id vuoto) viene **ignorata,
mai interpretata**.

---

## Test

```sh
cd /srv/second-brain
python3 -m pytest packages/brain_core/scopes/test_scopes.py -q
```

31 test, nessun database: registro e grant sono dizionari letterali.

---

## `labels.py` — chi possiede cosa (audit multi-utente 2026-10-11)

`resolver.py` decide chi **vede** uno scope; `labels.py` decide a quale scope
**appartiene** un dato quando entra. Lo usano mem0-ingest (sotto quale utente
indicizzare) e mem0-api (quali dati vivi servire a chi chiede): due copie che
divergono mostrano i dati di uno a un altro senza nessun errore.

Regola unica: **condiviso solo se condiviso esplicitamente**. Ciò che nessuna
regola riconosce è del titolare della credenziale che l'ha letto (l'utente
primario per le credenziali d'ambiente) oppure resta fuori (quarantena). Mai,
in silenzio, dello scope condiviso o di una terza persona.

| sorgente | default | opt-in condiviso | variabili |
|---|---|---|---|
| Calendario (CalDAV) | l'account d'ambiente è di `CALDAV_OWNER` = utente primario (era `family`) | collezioni elencate in `CALDAV_FAMILY_CALENDARS` (nome o segmento URI) → `family`; mem0-api le fa leggere a `family` dall'agenda del proprietario, e **solo quelle** | `CALDAV_OWNER`, `CALDAV_FAMILY_CALENDARS` (mem0-api **e** mem0-ingest, stesso valore) |
| SiYuan | taccuino non mappato → `SIYUAN_OWNER` = utente primario (era `family`) | mappa per taccuino dalla dashboard (`siyuan_notebook_owners`) | `SIYUAN_OWNER`; il layer `knowledge` di /v1/ask e il grafo filtrano per proprietario del taccuino |
| Paperless | proprietario Paperless del documento → `PAPERLESS_USER_MAP`; l'account del token = `INGEST_USER`; senza proprietario → `PAPERLESS_UNOWNED_USER` | i tag di `PAPERLESS_TAG_USERS` sono un override esplicito | proprietario non mappato → `PAPERLESS_UNMATCHED` (`quarantine` = non indicizzato, copia vecchia e distillati rimossi) |
| Nextcloud | ogni file è del titolare dell'account | regole per cartella (`NC_USER_RULES`) **solo** sugli account in `NC_SHARED_ACCOUNTS` | stesso valore in mem0-ingest e brain-assist |
| AFFiNE | workspace non mappato → `INGEST_USER` | `AFFINE_WS_OWNERS=family=<ws-id>` per un workspace di famiglia | formato `utente=ws1,ws2;utente2=ws3` |
| Task | L'archivio di ciascuno (CalDAV o il suo Vikunja, connettore `tasks`) via brain-assist (`/v1/internal/tasks`, SPEC §36.11): /v1/ask, /v1/today, /v1/timeline, /v1/tasks/* leggono SOLO quello dell'utente richiesto, e solo se l'attore può scriverci (`_may_see_tasks`, `require_writable_user`: un grant `reader` non apre i task) | — | — |
| Wealthfolio | URL **e** password dalla connessione dell'utente; env/file solo per `WEALTHFOLIO_OWNER` | — | cookie di sessione in cache per (utente, istanza) |

Quando un documento cambia proprietario l'ingest toglie la copia RAG del
proprietario precedente **e** le memorie distillate da quel documento
(`POST /v1/internal/distilled/purge`, solo token di servizio). Le memorie
distillate prima che esistesse `source_doc_id` (circa 500 sul brain di
riferimento) non sono attribuibili a un documento e restano.

### Migrazione dei dati esistenti

`scripts/relabel-ownership.py` (dry run per default, `--commit` in una
transazione) porta il calendario `family` all'utente primario, rietichetta i
documenti SiYuan secondo la mappa dei taccuini (non mappati → utente primario,
Projects → utente primario), toglie i fatti distillati dei documenti spostati
(`--distilled relabel` per spostarli invece), marca `superseded` le
candidature di distillazione del vecchio proprietario e aggiorna
`doc_graph_cache`. Dopo: ricostruire i grafi (`POST /v1/graph/rebuild?user_id=`).

---

## `spaces.py` — spazi di lavoro (design spaces-and-work, Fase 1 PR 1)

Ogni richiesta agisce in uno **spazio**: il **personale** (`personal:<uid>`, cioè
esattamente quello che questo modulo risolve oggi, `family` compreso) o uno
spazio di **lavoro** (`ws_<ulid>`), il cui scope di memoria è una riga di
`brain_users` con `kind='work'` (`w-<8 base32>`) più la sua scope agente
`<scope>-agents`. Design: [`docs/design/spaces-and-work.md`](../../../docs/design/spaces-and-work.md).

La regola che conta qui: **uno scope di lavoro non entra mai** in
`merge_scopes`, `scopes_of` (nemmeno con la scorciatoia dell'amministratore),
`readable_of`, `writable_of`, `memberships`, `expand_scopes`, anche se una riga di
grant o di gruppo lo nominasse; `grant()` lo rifiuta. Ci si entra solo da membri
dello spazio (`brain_space_members`), e solo quando quello spazio è attivo
(`spaces.space_scopes`). `test_spaces.py` verifica che, aggiungendo al registro
di oggi uno spazio di lavoro con grant «sbagliati», ogni risposta per ogni
persona resti identica, valore per valore.

| funzione | risponde a |
|---|---|
| `can(membership, capability, project_id)` | la matrice §3.1: owner / admin / member / guest / service, progetti selezionati, ruolo nel progetto, scadenza |
| `ensure(...)` | come `can`, ma solleva `SpaceError` (404 `space.not_found` al non membro, 403 `space.forbidden`) |
| `space_scopes(space, membership, personal_readable=…)` | scope leggibili/scrivibili nello spazio; nel personale passa quelli di oggi invariati |
| `spaces_enabled(env)`, `visible_spaces(...)` | flag `SPACES_ENABLED` (spento di default): spento = solo lo spazio personale |
| `default_admin_read_all(reg)`, `resolve_admin_read_all(...)`, `admin_access(...)` | l'impostazione `spaces.admin_read_all` (§3.3) |

# brain_core/db — migrazioni versionate

Prima di questo modulo lo schema di ERI si costruiva a colpi di
`CREATE TABLE IF NOT EXISTS` e `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
sparsi dentro le funzioni `_ensure_*` di `mem0-api/server.py` e
`_ensure_schema()` di `eri-rag-api/server.py`, rieseguite a ogni avvio.
Funziona su una macchina sola, ma non c'è modo di sapere a che punto sia
un'installazione: nessun numero di versione, nessuna storia, nessun modo di
dire "questo database è alla 0007 e gli mancano la 0008 e la 0009".

Qui c'è la sostituzione: file SQL numerati, applicati una volta sola e
registrati in una tabella `schema_migrations`.

```
db/
├── migrate.py                        il runner
├── test_migrate.py                   test, non richiedono un database
├── migrations/
│   ├── 0001_baseline.sql             lo schema di produzione al 2026-07-28
│   ├── 0002_example.sql.template     esempio commentato, NON eseguito
│   ├── 0003…0005                     grant, insight, proprietari degli agenti
│   └── 0006_spaces.sql               spazi (design spaces-and-work §2.3)
├── rollback/
│   ├── NNNN_nome.sql                 il «down» della migrazione NNNN, solo a mano
│   └── IRREVERSIBLE                  le migrazioni vecchie dichiarate irreversibili
└── README.md
```

---

## Convenzione di denominazione

```
NNNN_descrizione_breve.sql
```

* `NNNN` — quattro cifre, zero-padded, progressive. È l'ordine di
  applicazione. Il runner ordina per **numero**, non alfabeticamente, quindi
  la `0010` viene dopo la `0009` e non fra la `0001` e la `0002`.
* `descrizione_breve` — snake_case, in italiano o inglese, deve dire cosa fa:
  `0004_aggiunge_expires_at_ai_token.sql`, non `0004_fix.sql`.
* Estensione **`.sql`**. Il runner ignora qualunque altra estensione: è così
  che `0002_example.sql.template` resta un esempio e non viene mai eseguito.
* La `version` scritta in `schema_migrations` è il nome del file senza `.sql`.

Due file con lo stesso numero sono un errore fatale: l'ordine sarebbe
ambiguo e il runner si rifiuta di partire.

---

## Come si aggiunge una migrazione

1. Guarda qual è l'ultimo numero in `migrations/` e prendi il successivo.
2. Copia il template:
   ```sh
   cp migrations/0002_example.sql.template migrations/0002_aggiunge_tag_progetti.sql
   ```
3. Scrivi SQL puro. **Niente `BEGIN` / `COMMIT`**: il runner avvolge già ogni
   file in una singola transazione.
   **Ogni migrazione nuova ha il suo down oppure dichiara di non averlo**
   (vedi «Reversibili o irreversibili» sotto): senza uno dei due la CI è rossa.
4. Prova a vuoto:
   ```sh
   python3 migrate.py --dry-run
   ```
5. Applica:
   ```sh
   python3 migrate.py
   ```
6. Rilancia il dry-run: deve dire *"database allineato, niente da applicare"*.
   Se dice ancora che c'è qualcosa da fare, la migrazione non è idempotente.

### Consigli di scrittura

* Usa `IF NOT EXISTS` ovunque il dialetto lo permetta. Costa nulla e rende
  sicuro il rerun dopo un'interruzione a metà.
* `ADD COLUMN` su una tabella popolata: sempre `NULL`-abile oppure con un
  `DEFAULT`. Una colonna `NOT NULL` senza default fallisce.
* `ADD CONSTRAINT` non supporta `IF NOT EXISTS`: si controlla `pg_constraint`
  dentro un blocco `DO $$ ... $$` (vedi il template, esempio 4).
* `CREATE INDEX CONCURRENTLY`, `VACUUM` e simili **non** funzionano dentro una
  transazione. Su tabelle grandi (`jarvis_rag` ha decine di migliaia di chunk)
  crea l'indice a mano fuori migrazione e lascia nel file un
  `CREATE INDEX IF NOT EXISTS` che sarà un no-op.
* Backfill di dati: va bene nello stesso file *se è piccolo*. Un `UPDATE` su
  centinaia di migliaia di righe tiene aperta la transazione e con essa
  l'advisory lock, bloccando tutti gli altri container.

---

## Come si esegue

```sh
python3 migrate.py --dry-run          # elenca, non scrive niente
python3 migrate.py                    # applica il pendente
python3 migrate.py --database-url postgresql://mem0:...@postgresql16-mem0:5432/mem0
```

La connessione si risolve in quest'ordine: `--database-url`, poi
`DATABASE_URL`, poi le `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_USER` /
`POSTGRES_PASSWORD` / `POSTGRES_DB` già usate dal resto dello stack.

Codici di uscita: `0` tutto a posto, `1` checksum incoerente o migrazione
fallita, `2` errore d'uso o di connessione.

### Cosa fa, in ordine

1. Legge i `.sql` da `migrations/` e li ordina per numero.
2. Prende `pg_advisory_lock()` su una chiave fissa. Più container partono
   insieme; il lock fa sì che solo uno migri e gli altri aspettino invece di
   applicare la stessa migrazione in parallelo.
3. Crea `schema_migrations(version, applied_at, checksum)` se non c'è.
4. Confronta i file su disco con le righe registrate.
5. Applica i mancanti, **uno per transazione**. L'`INSERT` in
   `schema_migrations` sta nella stessa transazione del corpo SQL: se la
   migrazione fallisce si annulla anche la registrazione, quindi non esistono
   stati "applicata a metà".
6. Rilascia il lock, sempre, anche in caso di errore.

`--dry-run` è **sola lettura pura**: non prende il lock, non crea
`schema_migrations` (se manca legge zero migrazioni applicate) e non scrive
una riga. Si può lanciare contro la produzione senza pensarci.

### Verifica dei checksum

Di ogni migrazione applicata si salva lo SHA-256 del file (con line ending
normalizzati, così un checkout CRLF non sembra una manomissione). A ogni
esecuzione i checksum vengono riconfrontati: se qualcuno ha modificato una
migrazione **già applicata**, il runner lo segnala e si ferma con exit 1.

```
!! CHECKSUM DIVERSO: queste migrazioni sono state modificate
!! dopo essere state applicate. Non vanno mai toccate.
  [drift]   0003_qualcosa: nel DB a1b2c3d4e5f6, su disco 998877665544
```

`--allow-checksum-drift` prosegue lo stesso. Serve solo per rimettere in riga
un ambiente già rotto, non è una scorciatoia.

**Eccezione unica: modifiche ai soli commenti.** `ACCEPTED_CHECKSUMS` in
`migrate.py` elenca, per versione, i checksum precedenti che restano validi
perché il file è cambiato solo nei commenti (l'SQL eseguito è identico). Oggi
riguarda `0001_baseline` e `0003_scope_grants`, ripuliti dai nomi d'esempio
prima della pubblicazione: un database che li ha registrati con il checksum
vecchio non segnala deriva. `test_migrate.py` fissa l'hash dell'SQL senza
commenti, così una modifica vera all'SQL fa fallire i test invece di passare
inosservata. Per qualunque altra correzione serve una migrazione nuova.

*Only exception: comment-only edits.* `ACCEPTED_CHECKSUMS` lists earlier
checksums that stay valid because only comments changed; a test pins the hash
of the comment-free SQL.

Il runner segnala anche il caso inverso: una versione registrata nel database
di cui su disco non c'è più il file (`[missing]`), sintomo tipico di un
downgrade del codice.

---

## Cosa NON fare

**Mai modificare una migrazione già rilasciata.** Nemmeno per un typo,
nemmeno per aggiungere un commento. Sul tuo database è già passata: la tua
correzione non verrà mai eseguita lì, mentre su un'installazione nuova sì.
Da quel momento i due database hanno schemi diversi pur dichiarando la stessa
versione — ed è esattamente il problema che questo sistema esiste per
eliminare. Il controllo dei checksum è lì per accorgersene, non per essere
aggirato.

"Già rilasciata" significa: è uscita da questa macchina. Finché la migrazione
è solo tua e non l'hai ancora condivisa, correggerla e rilanciare va bene
(cancella la riga in `schema_migrations` e riparti da un database pulito).

**Mai riusare un numero.** Se due branch aggiungono entrambi la `0005`, chi
fa il merge per secondo rinumera la propria alla `0006`.

**Mai mettere `BEGIN` / `COMMIT` in un file.** Ci pensa il runner; un commit
esplicito a metà file spezza l'atomicità.

**Mai fare `DROP TABLE` o `DROP COLUMN` con leggerezza.** Qui dentro ci sono
dati personali di due persone e non c'è un ambiente di staging. Se una colonna
va tolta, prima smetti di leggerla nel codice, rilascia, e solo in una
migrazione successiva la elimini.

**Mai eliminare righe da `schema_migrations` in produzione** per "far
rigirare" una migrazione. Il modo giusto è sotto.

---

## Reversibili o irreversibili (dal 2026-11-16)

Ogni migrazione ha **uno** di questi due:

* `rollback/NNNN_nome.sql`: il suo down. Annulla esattamente ciò che l'up ha
  aggiunto e, **per ultima istruzione**, fa
  `DELETE FROM schema_migrations WHERE version = 'NNNN_nome';` (altrimenti al
  riavvio l'up risulterebbe già applicato e verrebbe saltato). L'intestazione
  dice che cosa si perde (le righe delle tabelle tolte). Un down non inventa
  niente di distruttivo: se per tornare indietro bisognerebbe buttare dati che
  non si possono rigenerare, la migrazione è irreversibile.
* una riga di commento `-- irreversible: <motivo, almeno 10 caratteri>` dentro
  la migrazione stessa (la strada indietro è il ripristino del backup).

Le migrazioni uscite prima della convenzione (fino alla 0005) non si toccano
(cambierebbe il checksum): le irreversibili stanno elencate in
`rollback/IRREVERSIBLE`, `versione: motivo`. Sono `0001_baseline` e
`0003_scope_grants`; la tabella aggiornata è in `docs/operate/upgrade.md` §5 e si
rigenera con `python3 scripts/migrations_gate.py --table`.

Due prove, entrambe in CI:

* **cancello** (`scripts/migrations_gate.py`, nel job Gates di `checks.yml`):
  fallisce se una migrazione non ha né il down né il marcatore, se ne ha tutti e
  due, se il down non cancella la propria riga di `schema_migrations` o non ha la
  migrazione corrispondente. Con `--base origin/main` indica quali migrazioni
  aggiunge il ramo. Test: `tests/test_migrations_gate.py`.
* **andata e ritorno su un Postgres vero** (`scripts/migrations_roundtrip.py`,
  workflow `migrations.yml`): applica tutte le migrazioni (e la seconda volta
  ciascuna, per l'idempotenza), poi i down dal più recente fermandosi alla
  prima irreversibile, confrontando a ogni passo lo schema (`pg_dump
  --schema-only`) con quello di prima di quella migrazione, e infine riapplica
  gli up. Si lancia anche a mano: serve solo Docker.

Per tornare indietro su un'installazione: `scripts/migrate-down.sh` (vedi
`docs/operate/upgrade.md` §5): pretende un backup fresco, ferma mem0-api e
applica i down uno per transazione.

*Prima della convenzione* qui c'era scritto «non ci sono i `down`, si corregge in
avanti». Resta vero per i dati: un down non riporta indietro ciò che l'up ha
buttato. Ma una migrazione che aggiunge soltanto si può togliere, e saperlo con
una prova vale più di una frase.

## Correggere in avanti

Quando il down non basta (o la migrazione è irreversibile) si corregge **in
avanti**, con una migrazione nuova.

Se la `0005` ha aggiunto una colonna sbagliata:

```sql
-- 0006_annulla_colonna_sbagliata.sql
-- La 0005 aveva aggiunto projects.owner con il tipo sbagliato (integer
-- invece di text, che è il tipo di brain_users.user_id). Si rimedia qui,
-- la 0005 resta com'è.

ALTER TABLE projects DROP COLUMN IF EXISTS owner;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner text;
```

Il commento che spiega *perché* è parte della migrazione: fra sei mesi la
`0005` e la `0006` sembreranno una contraddizione senza quella riga.

Se una migrazione è fallita a metà non serve fare nulla di speciale: la
transazione è già stata annullata e la versione non risulta applicata.
Correggi il file (non è ancora "rilasciata", visto che non è passata) e
rilancia.

Se invece il database è finito davvero fuori sincrono, il ripristino è quello
di sempre: si riparte dal backup restic notturno. Non si aggiusta lo schema a
mano sperando che combaci.

### Rollback di 0006 (spazi)

La regola sopra resta: si corregge in avanti. La 0006 però apre una
funzione nuova a fasi (docs/design/spaces-and-work.md §9.1) e il design chiede
che ogni passo sia **reversibile**, quindi accanto c'è `rollback/0006_spaces.sql`:

* `migrate.py` legge solo `migrations/*.sql`, quindi `rollback/` non viene mai
  applicata per sbaglio;
* toglie esattamente ciò che la 0006 aggiunge (le sei tabelle `brain_space*` /
  `brain_project*`, `mcp_tokens.space_id`, `brain_users.account_type`, le righe
  `spaces.*` di `brain_settings`) e per ultima la riga `0006_spaces` di
  `schema_migrations`, così la 0006 si può riapplicare;
* tornare all'immagine precedente **non** la richiede: le immagini vecchie
  ignorano tabelle e colonne nuove. Serve solo se lo schema stesso va tolto.

```sh
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
     -f packages/brain_core/db/rollback/0006_spaces.sql
```

Da SPEC §49 mem0-api applica da sé la 0006 all'avvio (`spaces.ensure_spaces_tables`),
**eseguendo questo stesso file** solo se lo schema non c'è ancora, e la registra in
`schema_migrations` con lo stesso checksum di `migrate.py`.

### Prova generale su una copia dello schema di produzione

`scripts/db-migration-rehearsal.sh 0006_spaces` legge lo schema vivo in sola
lettura (`pg_dump --schema-only` + le righe di `schema_migrations`), lo ripristina
in un container usa e getta con la stessa immagine e un limite di memoria, ci
mette un registro fittizio, applica, controlla l'idempotenza e le query delle
immagini vecchie, fa il rollback e confronta lo schema con quello di partenza.

Sull'installazione di riferimento il `0001_baseline` registrato aveva un checksum
diverso dal file su disco (il file è stato depersonalizzato dopo l'applicazione,
commit `13ec7c55`, solo commenti). Il 2026-10-14 è stato riallineato con un `UPDATE`
protetto dal vecchio checksum prima di applicare 0005 e 0006; un'installazione nella
stessa situazione fa lo stesso (o usa `--allow-checksum-drift`, che però nasconde anche
un'eventuale deriva vera futura). Oggi entrambi i checksum di `0001` sono
accettati da `ACCEPTED_CHECKSUMS`, quindi questo riallineamento non serve più.

Se la migrazione è già applicata sulla sorgente la prova generale lo dice ed esegue
solo i controlli aggiuntivi (`REHEARSAL_CHECK`, per esempio
`mem0-api/tests/pg_spaces_check.py`) sulla copia dello schema di oggi.

### Applicarla in produzione

1. **Dump diretto** del database `mem0` (`docker exec <postgres> pg_dump -U mem0 mem0 |
   gzip > …`), verificato (`gzip -t`, dimensione, presenza di `mem0_memories`). Non
   affidarsi allo script di backup dell'installazione: può non includere più `mem0`.
2. Prova generale sulla copia dello schema (sopra).
3. Deriva di checksum nota e solo nei commenti: riallineamento con `UPDATE` protetto.
4. `migrate.py --dry-run` (nessuna deriva, pendenti solo quelle attese), poi senza
   `--dry-run`, poi di nuovo `--dry-run` (allineato).

---

## Test

```sh
python3 test_migrate.py            # oppure: python3 -m pytest test_migrate.py
```

28 test, **nessun database richiesto**: la connessione psycopg2 è sostituita
da un doppio che registra l'SQL ricevuto. Coprono ordinamento numerico,
esclusione dei `.template`, rifiuto dei nomi malformati e dei numeri
duplicati, stabilità dei checksum, pianificazione, idempotenza del secondo
giro, rilevamento del drift, rollback su errore, presa e rilascio
dell'advisory lock, e il fatto che `--dry-run` non emetta nessuna scrittura.
Ci sono anche controlli sul `0001_baseline.sql` reale: che sia interamente
idempotente, che non contenga istruzioni distruttive e che copra tutte e 18 le
tabelle di produzione.

---

## Nota sul baseline

`0001_baseline.sql` è la fotografia dello schema di produzione al 2026-07-28,
ricavata dal database vivo e incrociata con le `_ensure_*`. È stata verificata
applicandola a un Postgres vuoto e identico (`pgvector/pgvector:pg16`) e
confrontando il `pg_dump --schema-only` risultante con quello della
produzione: **output identico, riga per riga**.

Su un database esistente non cambia nulla, per costruzione: tutte le
`CREATE TABLE` sono `IF NOT EXISTS` con i vincoli dichiarati inline, quindi
una tabella già presente viene saltata in blocco senza che si tenti di
riaggiungerne i vincoli.

Le `_ensure_*` nei server **non sono ancora state rimosse**: finché ci sono,
loro e il baseline dicono la stessa cosa e non danno fastidio. La rimozione è
un passo successivo, da fare quando `migrate.py` gira all'avvio dei container.

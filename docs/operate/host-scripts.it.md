# Script cron dell'host e file di configurazione dell'host

Alcuni job del Second Brain girano dal crontab dell'host, non in un container:
`scripts/consolidate.py`, `hierarchy.py`, `memory-hygiene.py`,
`full-consolidation.py`, `weekly-digest.py`, `health_insights.py`,
`wealth-snapshot.py`, `backup-db.sh`, `restore-drill.sh` e `update-graphs.sh`
nella radice del repository. Gli script del repository sono **generici**: non
contengono nomi, percorsi, container, alias di modelli, indirizzi o topic di una
singola installazione. Tutto ciò che è locale si legge da **un solo file di testo
sull'host**, fuori dal repository.

## Cosa configurare

1. Copia [`second-brain-host.env.example`](../../second-brain-host.env.example) in
   un posto che sopravvive ai riavvii e non è sotto controllo di versione. Il
   percorso predefinito è `/boot/config/second-brain-host.env` <!-- privacy-guard: allow -->
   (un percorso persistente su Unraid); con `SB_HOST_ENV` nell'ambiente del cron
   se ne usa un altro.
2. Modifica i valori. Ogni variabile è facoltativa e ha un default neutro (nel
   file di esempio): imposta solo ciò che sulla tua macchina è diverso. I gruppi:
   - **dove stanno le cose**: `BRAIN_ENV_FILE` (il file dei token dei job),
     `SECOND_BRAIN_ENV_FILE` (il file env del compose), `BRAIN_DIR`, `CRON_MONITOR`;
   - **chi e cosa**: `BRAIN_DEFAULT_USER`, `BRAIN_OWNER_NAME`, `PG_CONTAINER`,
     `WEALTHFOLIO_CONTAINER`;
   - **il modello**: `LLM_BASE_URL`, `LLM_MODEL` (obbligatorio, nessun default) e,
     per l'aggiornamento dei grafi, `GRAPHIFY_LLM_BASE_URL` (l'indirizzo visto dal
     container temporaneo) e `GRAPHIFY_MODEL`;
   - **notifiche**: `SB_MAIL_PREFIX` (prefisso dell'oggetto), `CRON_METRICS_JOB`,
     `ERI_PUSH_URL`;
   - **backup**: `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `BACKUP_PG_DUMP`,
     `BACKUP_REQUIRE_MOUNT`;
   - **grafi**: `GRAPHIFY_IMAGE` o `GRAPHIFY_IMAGE_CONTAINERS`,
     `SB_IO_REMAP_FROM` / `SB_IO_REMAP_TO`.
3. **Niente segreti** lì dentro. Chiavi API e token REST restano nel file dei
   token indicato da `BRAIN_ENV_FILE`, il segreto del push nel file env del
   compose. Il file dell'host contiene solo nomi e percorsi.

Formato: righe `CHIAVE=valore`, commenti con `#`, nessuna sintassi di shell (né
`$VAR` né sostituzioni di comando). Una variabile già presente nell'ambiente del
job vince sul file, quindi `BACKUP_DIR=/tmp/x scripts/backup-db.sh` fa quello che
dice. Il file assente è il caso normale di un'installazione nuova: valgono i
default.

## Perché un file e non modifiche agli script

Ognuno personalizza **i propri** valori senza toccare il repository: gli script
sono uguali ovunque, cambia il file. Aggiornare significa copiare gli script del
repository sopra quelli installati; non si perde nulla di locale perché nulla di
locale sta negli script.

Due note:

- `backup-db.sh` fa il dump di postgres per default. Se sulla tua macchina un
  altro job se ne occupa già, imposta `BACKUP_PG_DUMP=0` per non conservare due
  volte gli stessi dati; lo script fa allora solo MariaDB. `restore-drill.sh`
  cerca il più recente fra `mem0-*.sql.gz` **e** `mem0_*.sql.gz` in `BACKUP_DIR`:
  i due job devono scrivere nella stessa cartella. `BACKUP_REQUIRE_MOUNT` è il
  punto di mount del disco su cui vanno i dump (un disco dell'array, per esempio):
  se non è montato il job si ferma invece di riempire il filesystem di root.
- `update-graphs.sh` prende l'immagine dal container del coding MCP in esecuzione
  (`GRAPHIFY_IMAGE_CONTAINERS`) e se non c'è fallisce con un messaggio chiaro: non
  ripiega mai su un tag scritto a mano. `SB_IO_REMAP_FROM`/`SB_IO_REMAP_TO` fanno
  leggere e scrivere sotto un altro prefisso degli stessi file (per esempio un
  disco al posto di una share FUSE), mentre i grafi continuano a citare i
  percorsi originali.

## Il controllo di deriva

Chi esegue i job da una copia degli script del repository ha di solito un
controllo che confronta i file eseguiti dal cron con il checkout e diventa rosso
se differiscono (nell'installazione di riferimento: `sb-scripts-drift`, un job
quotidiano che fa `cmp` di ogni script citato nei file cron con lo stesso
percorso nel clone). Prima del file dell'host ogni script personalizzato era
diverso per sempre. Ora la regola è semplice: **gli script installati devono
essere identici byte per byte al repository**, e ciò che è locale sta nel file
dell'host. Un controllo rosso significa che qualcuno ha modificato a mano uno
script installato: porta la modifica nel file dell'host, o in una pull request se
serve a tutti, e ricopia la versione del repository.

Si distribuisce tutto insieme ciò che gli script importano (`scripts/_secrets.py`,
`scripts/_spaces.py` e, per i grafi, `graphify_guard.py`): uno script nuovo con un
`_secrets.py` vecchio fallisce di notte con un `AttributeError`.

## Provare una configurazione

```bash
SB_HOST_ENV=/percorso/second-brain-host.env python3 -c \
  "import sys; sys.path.insert(0,'scripts'); import _secrets as s; print(s.llm_chat_url(), s.llm_model(), s.owner(), s.pg_container(), s.mail_prefix())"
```

I test del repository (`tests/test_host_env_scripts.py`,
`tests/test_host_env_shell.py`) fanno girare i job contro dei finti con una
configurazione inventata e verificano che ogni valore arrivi dove serve.

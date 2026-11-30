## 12. P9 «Ops» — `stato_server` in sola lettura (2026-10-07, ramo `feat/p9-ops`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Richiesta del proprietario: «Fai comandi operativi in sola lettura». Progetto:
`P9-harness-unico.md` §4.5. brain-assist **non** ha shell sull'host: chiede al
broker `hermes-ops` (lo stesso di Hermes) via SSH, con una chiave dedicata.

> Nota (2026-11-08): `hermes-ops`, il verbo `health hermes` e il container
> `hermes` nella lista bianca sono nomi del broker, rimasti da quando Hermes era
> l'harness. Hermes oggi è un'integrazione facoltativa: dove non c'è, quelle
> voci non servono.

### 12.1 Strumento `stato_server(verbo, argomento?, righe?)` — `assist/tools/ops.py`

| verbo | argomento | cosa restituisce |
|---|---|---|
| `containers` | — | tutti i container, stato e da quanto |
| `status` | container | nome, stato, immagine |
| `container-logs` | container | coda dei log (`righe` default 40, max 200) |
| `health` | `litellm` `llama-swap` `mem0-api` `rag` `healthchecks` `hermes` | codice HTTP + inizio del corpo |
| `checks` | — | tutti i controlli Healthchecks, problemi in cima |
| `gpu` / `resources` / `models` | — | GPU; carico/RAM/processi; modelli llama-swap |
| `disk-status` / `restic-status` | — | spazio e array; ultimo backup |
| `logs` | `syslog` `restic` `restic-drill` `hermes-ops` | coda di un log (`righe` default 60, max 300) |
| `versions` / `ports` / `cron-list` / `compose-list` | — | versioni; porte; crontab; progetti compose |
| `compose-show` | progetto (`^[A-Za-z0-9._-]{1,64}$`) | il compose, credenziali oscurate dal broker (per parola chiave: non è una garanzia) |
| `read-script` | `backup-hetzner` `backup-check` `backup-drill` `hermes-config-check` `graph-update` `second-brain-cron` | uno script di manutenzione |
| `help` | — | l'elenco del broker |

Container ammessi (copiati dalla lista bianca del broker): `llama-swap`,
`litellm`, `mem0-api`, `eri-rag-api`, `mem0-ingest`, `paperless-ngx`,
`immich_server`, `hermes`. Se il broker ne aggiunge, vanno aggiunti in `ops.py`.

Uscita: intestazione `stato_server «<comando>»`, byte di controllo/ANSI tolti,
max 4.000 caratteri (per i log si tengono le righe **più recenti**). Codici del
broker tradotti per il modello: 64 rifiutato · 70 fallito sull'host · 75 audit
non scrivibile (fail-closed) · 77 conferma (non prevista) · 255 SSH non
riuscito · timeout 20 s. Nel log di brain-assist solo comando ed esito, mai
l'output.

### 12.2 Strati di difesa

1. **Chi**: solo il proprietario — `principal.user_id ∈ OPS_OWNERS` (default
   `alice`), ruolo del canale vuoto o `owner`; token `all` esclusi; con
   `OPS_TOKENS` (nomi di token, CSV) solo quelli. Partner, gruppo di coppia,
   segretario e chiavi OpenAI di altri: lo strumento non è offerto
   (`ServerTool.allow`) e lo handler rifiuta comunque.
2. **Cosa**: `verbo` è un enum dei soli verbi di livello 0 (senza `pi-list`);
   i verbi che modificano (`restart`, `model-load`, `compose-up`, `confirm`…)
   sono rifiutati con un messaggio esplicito, senza giro SSH. Argomenti contro
   le liste bianche; ogni pezzo della riga finale deve passare
   `^[A-Za-z0-9._-]+$` e non iniziare con `-`.
3. **Come**: `create_subprocess_exec` (mai shell), `ssh -F /dev/null -T -i
   <chiave> -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes
   -o UserKnownHostsFile=<fissato> … -- <host> "<verbo> <arg> [righe]"`.
4. **Broker**: la riga di `authorized_keys` forza
   `/usr/local/bin/hermes-ops --caller=brain-assist`. Il broker (patch in
   `brain-assist/ops/hermes-ops-caller.patch`) riconosce il chiamante da una
   tabella chiusa (argomento sconosciuto → rifiuto, fail-closed), concede a
   `brain-assist` **solo** i verbi di lettura qui sopra anche se qualcuno
   forzasse un `restart` a mano, e aggiunge all'audit un quinto campo
   `caller=brain-assist`. Le righe di Hermes restano a 4 campi, identiche. Audit
   non scrivibile → exit 75 e nessuna azione (comportamento esistente).

### 12.3 Configurazione

| Variabile | Default | |
|---|---|---|
| `OPS_SSH_KEY` | `/config/ssh/eri-ops` | senza il file lo strumento non si registra |
| `OPS_SSH_KNOWN_HOSTS` | `/config/ssh/known_hosts` | chiave dell'host fissata |
| `OPS_SSH_TARGET` | (vuota; es. `root@192.0.2.10`) | |
| `OPS_OWNERS` | (vuota = il proprietario) | utenti principali ammessi |
| `OPS_TOKENS` | (vuoto) | se impostata, solo questi nomi di token (es. `app-alice,wa-alice`); si sommano ai telefoni scelti dalla dashboard (§15.5) |
| `OPS_TIMEOUT_S` | `20` | |

Il `Dockerfile` installa `openssh-client`. Gruppo `ops` del router (server,
container, gpu, vram, dischi, backup, log, healthcheck, llama-swap…); lo strumento è
in coda a `CANONICAL` (il prefisso cambia una volta sola, e solo per i profili del
proprietario).
---


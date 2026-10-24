# health-agent — ERI Health

> **Sperimentale.** API, nomi degli strumenti e formato dei dati possono
> cambiare fra un rilascio e l'altro senza migrazione; nessuna garanzia di
> correttezza, non sostituisce un medico. Vedi
> [Stable and experimental](../README.md#stable-and-experimental).

Tool server OpenAPI dell'agente **ERI Health 🩺**: salute personale (dati del
bracciale, esami del sangue, farmaci e integratori, scheda salute) più
sapere generale citato (manuale di salute, interazioni, triage dei sintomi).
Le terapie da ricetta (promemoria con conferma, calendario, task) sono
strumenti di brain-assist (`terapia_*`, `assist/checkins.py`), perché vivono
dove stanno canali, calendario e scheduler.

```
ERI Chat ──(agente «ERI Health»)──▶ brain-assist ──broker: X-Brain-Identity firmata
                                        │             + connettore «wearables» di CHI PARLA
                                        ▼
                                   health-agent ──▶ Open Wearables (API key della persona)
                                        │      └──▶ noop_sync della persona (/noop/<utente>, sola lettura)
                                        │      └──▶ openFDA (solo nomi generici, cache 30 gg)
                                        └── /data/persone/<utente>.sqlite (AES-256-GCM) · /data/manuale.sqlite
```

## Strumenti (`oapi__health__*`)

| Operazione | Cosa fa | Scrive |
|---|---|---|
| `stato_salute` | sonno, HRV, FC a riposo, recovery, strain, SpO₂, respiro, passi, allenamenti nel periodo vs la norma personale dei 28 giorni prima; giorni anomali; segnale «FC su + HRV giù» | — |
| `andamento` | medie settimanali e pendenza di una o più metriche (fino a 365 giorni) | — |
| `allenamenti` | allenamenti dal bracciale | — |
| `registra_esami` | salva un referto letto dal modello (foto/PDF): riconosce l'analita (IT/FR/EN), converte le unità, confronta con l'intervallo del laboratorio (o uno indicativo) | sì, due passi |
| `esami` | quadro degli ultimi valori o serie di un analita, tendenza | — |
| `elimina_esami` | correzioni | sì, due passi |
| `farmaci_e_integratori` / `aggiorna_farmaci_e_integratori` | la lista attuale (e lo storico) | sì, due passi |
| `interazioni` | tabella curata (NIH ODS, NCCIH, FDA) + foglietto USA (openFDA) | — |
| `scheda_salute` / `aggiorna_scheda_salute` | sesso e anno di nascita (per i riferimenti), allergie, condizioni | sì, due passi |
| `cerca_manuale_salute` | manuale con fonte e licenza per passaggio | — |
| `sintomi_triage` | segnali d'allarme deterministici prima di tutto, ipotesi da discutere col medico, domande, cosa fare | — |

Scritture «due passi»: `conferma=false` → anteprima + `codice` (hash dei dati
e della persona); solo `conferma=true` con lo stesso codice scrive. Il preset
chiede il sì con `ask_user` in mezzo; register.py tiene in più l'approvazione
dal telefono (`HEALTH_TRUST_WRITES=1` per toglierla).

## Privacy

- **Solo chi parla.** Nessun parametro di nessuno strumento nomina una persona.
  L'utente arriva dall'identità firmata del broker (`HEALTH_BROKER_JWKS`
  obbligatoria in produzione); il bracciale dal SUO connettore «wearables»
  (URL ammessi: `WEARABLES_URL` + `WEARABLES_ALLOWED_URLS`); NOOP dal SUO file,
  scelto dall'operatore (cartella = utente, come noop-bridge). Mai una
  scope «famiglia». Senza `HEALTH_BROKER_JWKS` il servizio rifiuta le richieste
  (503) a meno che `HEALTH_ALLOW_UNSIGNED_IDENTITY=1` (solo sviluppo locale).
- **Cifrato a riposo.** Esami, farmaci e scheda: un SQLite per persona
  (dir 0700, file 0600), ogni record sigillato con AES-256-GCM; chiave per
  persona derivata (HKDF) dalla chiave madre in `HEALTH_MASTER_KEY_FILE`; i
  dati associati legano ogni record a (persona, tipo, id), quindi un record
  copiato nel file di un altro non si decifra. Senza chiave: 503, niente in
  chiaro. Cancellazioni con `secure_delete` + `VACUUM`.
- **Backup**: il volume `health-agent-data` SOLO nei repository restic
  cifrati; la chiave madre in un posto diverso (es. il gestore di password).
  Un backup dei dati senza chiave è illeggibile per costruzione; perdere la
  chiave = perdere i dati.
- **Log**: `--no-access-log` (i sintomi viaggiano nelle query string);
  nessun dato personale nei log del servizio.
- **Modelli cloud**: health-agent non chiama nessun LLM. I risultati degli
  strumenti vanno al modello scelto per la conversazione: il preset ha
  `model: null` (il modello predefinito dell'utente, locale su ERI). Se
  l'utente sceglie un modello a pagamento/cloud per ERI Health, i suoi dati
  sanitari di QUEL turno vanno a quel fornitore: è una sua scelta esplicita.
  Gli embeddings del manuale vanno solo a un modello locale (`eri-embed`,
  bge-m3 su llama-swap).
- **Memoria di fine conversazione**: le conversazioni con ERI Health (agente
  con strumenti `oapi__health__*`/`terapia_*`) o che hanno usato uno di quegli
  strumenti NON producono journal né fatti (`memory_end.sensitive_episode`,
  motivo `sensitive_health`). Nel Brain finisce solo ciò che la persona chiede
  esplicitamente di ricordare.
- **Promemoria di terapia**: solo al proprietario, sul SUO canale (vedi
  `brain-assist/assist/checkins.py`): nessun destinatario nei parametri,
  canale risolto a ogni invio dalla mappa delle identità, rifiuto se manca o
  è ambiguo, registro degli invii col destinatario mascherato.

## Messa in opera

1. **Segreti** (sul server, fuori dal repository):
   ```sh
   install -d -m 700 secrets/health
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > secrets/health/api_key
   python3 -c 'import os,base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode())' > secrets/health/master_key
   chown 10001:10001 secrets/health/*; chmod 400 secrets/health/*
   ```
   Copia della `master_key` nel gestore di password.
2. **Compose**: `docker compose --profile health up -d health-agent` con
   `HEALTH_NOOP_DIR=/srv/second-brain/noop` (contiene `<utente>/noop_sync.sqlite3`)
   e `HEALTH_WEARABLES_URL` = l'URL che i connettori «wearables» usano già
   (es. `http://192.0.2.10:8010`; metti anche l'URL interno in
   `HEALTH_WEARABLES_ALLOWED_URLS` se diverso).
3. **brain-assist**: aggiungi `http://health-agent:8000` a `MCP_BROKER_TRUSTED`
   (riceve il connettore «wearables» di chi parla); niente in `MCP_USER_CONNECTORS`.
4. **Manuale**: `docker exec health-agent python -m health_agent.build_manuale`
   (MedlinePlus; con `NHS_API_KEY` anche NHS; con `HEALTH_EMBED_*` gli embeddings).
5. **Registrazione**: `ERI_URL=… ERI_TOKEN_FILE=… HEALTH_URL=http://health-agent:8000
   HEALTH_API_KEY_FILE=secrets/health/api_key python3 health-agent/scripts/register.py --commit`.
   Serve anche il server ERI Chef registrato per `oapi__chef__info_alimento`.
6. **Promemoria**: `CHECKINS_MODE=dry_run` (default) finché `GET
   /v1/checkins/preview` con il token del proprietario non mostra il SUO numero
   mascherato; poi `CHECKINS_MODE=live` su brain-assist.

# health-agent: ERI Health

> **Experimental.** APIs, tool names and the data format may
> change between releases without migration; no guarantee of
> correctness, it does not replace a doctor. See
> [Stable and experimental](../../docs/guide/features.md#stable-and-experimental).

OpenAPI tool server of the **ERI Health 🩺** agent: personal health (wristband
data, blood tests, medicines and supplements, health sheet) plus
cited general knowledge (health manual, interactions, symptom triage).
Prescription therapies (reminders with confirmation, calendar, tasks) are
brain-assist tools (`terapia_*`, `assist/checkins.py`), because they live
where channels, calendar and scheduler live.

```
ERI Chat ──(agent "ERI Health")──▶ brain-assist ──broker: signed X-Brain-Identity
                                        │             + the "wearables" connector of WHOEVER IS SPEAKING
                                        ▼
                                   health-agent ──▶ Open Wearables (the person's API key)
                                        │      └──▶ the person's noop_sync (/noop/<user>, read-only)
                                        │      └──▶ openFDA (opt-in; generic names only, 30-day cache)
                                        └── /data/persone/<user>.sqlite (AES-256-GCM) · /data/manuale.sqlite
```

## Tools (`oapi__health__*`)

Tool names are stable Italian identifiers and are not translated.

| Operation | What it does | Writes |
|---|---|---|
| `stato_salute` | sleep, HRV, resting HR, recovery, strain, SpO₂, breathing, steps, workouts in the period vs the personal norm of the previous 28 days; anomalous days; the "HR up + HRV down" signal | — |
| `andamento` | weekly averages and slope of one or more metrics (up to 365 days) | — |
| `allenamenti` | workouts from the wristband | — |
| `registra_esami` | saves a report read by the model (photo/PDF): recognises the analyte (IT/FR/EN), converts units, compares with the laboratory's range (or an indicative one) | yes, one call + approval card |
| `esami` | overview of the latest values or the series of an analyte, trend | — |
| `elimina_esami` | corrections | yes, one call + approval card |
| `farmaci_e_integratori` / `aggiorna_farmaci_e_integratori` | the current list (and history) | yes, one call + approval card |
| `interazioni` | curated table (NIH ODS, NCCIH, FDA) + US label (openFDA, only with `HEALTH_OPENFDA=on`) | — |
| `scheda_salute` / `aggiorna_scheda_salute` | sex and year of birth (for references), allergies, conditions | yes, one call + approval card |
| `cerca_manuale_salute` | manual with source and licence per passage | — |
| `sintomi_triage` | deterministic red flags first, hypotheses to discuss with the doctor, questions, what to do | — |

Writes are ONE call: there is no preview and no confirmation code. The
confirmation is brain-assist's approval card (the owner sees exactly what will
be saved and says yes on the phone); `register.py` always leaves the four writes
NOT trusted, and trusting them would remove every human gate on health data.
`conferma=false` survives only as a dry run for agent presets written for the
old two-step; re-run `register.py --commit` to update the preset.

## Privacy

- **Only whoever is speaking.** No parameter of any tool names a person.
  The user comes from the broker's signed identity (`HEALTH_BROKER_JWKS`
  mandatory in production); the wristband from THEIR "wearables" connector
  (allowed URLs: `WEARABLES_URL` + `WEARABLES_ALLOWED_URLS`); NOOP from THEIR file,
  chosen by the operator (folder = user, as in noop-bridge). Never a
  "family" scope. Without `HEALTH_BROKER_JWKS` the service rejects requests
  (503) unless `HEALTH_ALLOW_UNSIGNED_IDENTITY=1` (local development only).
- **Encrypted at rest.** Tests, medicines and sheet: one SQLite per person
  (dir 0700, file 0600), each record sealed with AES-256-GCM; per-person key
  derived (HKDF) from the master key in `HEALTH_MASTER_KEY_FILE`; the
  associated data binds each record to (person, type, id), so a record
  copied into another's file cannot be decrypted. Without a key: 503, nothing in
  clear. Deletions with `secure_delete` + `VACUUM`.
- **Backup**: the `health-agent-data` volume ONLY in the encrypted restic
  repositories; the master key somewhere else (e.g. the password manager).
  A backup of the data without the key is unreadable by construction; losing the
  key = losing the data.
- **Logs**: `--no-access-log` (symptoms travel in query strings);
  no personal data in the service's logs.
- **Cloud models**: health-agent calls no LLM. Tool results
  go to the model chosen for the conversation: the preset has
  `model: null` (the user's default model, local on ERI). If
  the user picks a paid/cloud model for ERI Health, their health data
  for THAT turn goes to that provider: it is their explicit choice.
  The manual's embeddings go only to a local model (`eri-embed`,
  bge-m3 on llama-swap).
- **End-of-conversation memory**: conversations with ERI Health (an agent
  with `oapi__health__*`/`terapia_*` tools) or that used one of those
  tools produce NO journal or facts (`memory_end.sensitive_episode`,
  reason `sensitive_health`). Only what the person explicitly asks
  to remember ends up in the Brain.
- **Therapy reminders**: only to the owner, on THEIR channel (see
  `brain-assist/assist/checkins.py`): no recipient in the parameters,
  channel resolved at every send from the identity map, refusal if missing or
  ambiguous, send log with the recipient masked.

## Deployment

1. **Secrets** (on the server, outside the repository):
   ```sh
   install -d -m 700 secrets/health
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > secrets/health/api_key
   python3 -c 'import os,base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode())' > secrets/health/master_key
   chown 10001:10001 secrets/health/*; chmod 400 secrets/health/*
   ```
   Copy the `master_key` into the password manager.
2. **Compose**: `docker compose --profile health up -d health-agent` with
   `HEALTH_NOOP_DIR=/srv/second-brain/noop` (contains `<user>/noop_sync.sqlite3`)
   and `HEALTH_WEARABLES_URL` = the URL the "wearables" connectors already use
   (e.g. `http://192.0.2.10:8010`; also put the internal URL in
   `HEALTH_WEARABLES_ALLOWED_URLS` if different).
   Optional: `HEALTH_OPENFDA=on` lets `interazioni` also read the US label of a
   medicine from api.fda.gov. It is **off by default**: turning it on sends the
   generic names of people's medicines (never who asks) from the server's public
   IP to a third party. Also set `HEALTH_BROKER_JWKS=http://brain-assist:8000/v1/broker/jwks`
   and `HEALTH_BROKER_AUDIENCE=http://health-agent:8000`: without them every call
   answers 503.
3. **brain-assist**: add `http://health-agent:8000` to `MCP_BROKER_TRUSTED`
   (it receives the "wearables" connector of whoever is speaking); nothing in `MCP_USER_CONNECTORS`.
4. **Manual**: `docker compose exec -T health-agent python -m health_agent.build_manuale`
   (MedlinePlus; with `NHS_API_KEY` also NHS; with `HEALTH_EMBED_*` the embeddings).
5. **Registration**: `ERI_URL=… ERI_TOKEN_FILE=… HEALTH_URL=http://health-agent:8000
   HEALTH_API_KEY_FILE=secrets/health/api_key python3 integrations/open-wearables/scripts/register.py --commit`.
   The ERI Chef server must also be registered for `oapi__chef__info_alimento`.
6. **Reminders**: `CHECKINS_MODE=dry_run` (default) until `GET
   /v1/checkins/preview` with the owner's token shows THEIR masked
   number; then `CHECKINS_MODE=live` on brain-assist.

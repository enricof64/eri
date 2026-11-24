[English](publish-eri-cli.md) · [Indice](README.md)

# Pubblicare una versione della CLI `eri`

`eri update` legge `{server}/app/eri/latest.json` e installa il tarball indicato dopo aver controllato lo sha256. Il server serve la
cartella `app-download/eri/` di brain-assist (su Unraid: `/mnt/cache/appdata/brain-assist/app-download/eri/`). Pubblicare significa copiare due
file; nessun riavvio.

## 1. Build

```bash
cd eri-pi
npm ci && npm test
npm run pack            # eri-pi/release/enricof64-eri-X.Y.Z.tgz e release/latest.json
```

`latest.json` ha questa forma (tutte e quattro le chiavi; `eri update` rifiuta `version`, `tarball` o `sha256` mancanti o malformati):

```json
{ "version": "0.3.0", "tarball": "enricof64-eri-0.3.0.tgz", "sha256": "<64 hex>", "pi": "1.3.0" }
```

## 2. Prova in un prefisso pulito

```bash
npm install -g --prefix /tmp/eri-try release/enricof64-eri-X.Y.Z.tgz
/tmp/eri-try/bin/eri --version && /tmp/eri-try/bin/eri about --license | head
```

## 3. Pubblica

```bash
D=/mnt/cache/appdata/brain-assist/app-download/eri
cp release/enricof64-eri-X.Y.Z.tgz "$D/"                     # prima il tarball
cp "$D/latest.json" "$D/latest.json.bak-<versione precedente>"  # tieni il vecchio puntatore
cp release/latest.json "$D/latest.json"                      # poi il puntatore
sha256sum "$D/enricof64-eri-X.Y.Z.tgz"                       # deve coincidere con "sha256" in latest.json
curl -s https://<tuo-server>/app/eri/latest.json
```

L'ordine conta: un client che legge `latest.json` prima che il tarball esista fallirebbe il download. I tarball vecchi restano nella cartella.

## 4. Controllo da un client

`eri update --check` su una macchina con la versione precedente stampa `eri X.Y.Z is available (you have …)`.

## Rollback

`cp "$D/latest.json.bak-<versione precedente>" "$D/latest.json"`. Chi è già passato alla nuova versione non torna indietro con `eri update`
(va solo avanti): si reinstalla a mano dal vecchio tarball.

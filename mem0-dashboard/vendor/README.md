# `vendor/` — librerie di terzi servite da qui e non da una CDN

Prima, la dashboard caricava Leaflet e `leaflet.heat` da `unpkg.com` e D3 da
`cdnjs.cloudflare.com`. Due conseguenze:

1. ogni apertura della Mappa o del Grafo diceva a due terze parti *quando*
   qualcuno sta usando questo Second Brain, su un prodotto che si presenta come
   «nessun dato lascia il tuo server». È la ragione principale;
2. due sezioni su sedici smettevano di funzionare se una CDN era irraggiungibile
   o ritirava una versione — cioè l'immagine pubblicata non era autosufficiente,
   pur essendo taggata come se lo fosse.

**Non** si è fatto per l'offline-first, che il piano di refactoring UI (§1.6) dà
come motivo: questa dashboard è dichiaratamente *online-only* — `sw.js` è un
kill-switch che cancella le cache e si disiscrive, perché un service worker che
cachea la shell serviva pagine autenticate scadute. Senza rete non funziona
comunque nulla, tile o non tile. Vale la pena dirlo, perché è la differenza fra
una motivazione che regge in review e una che si sgretola alla prima domanda.

Il tile server di OpenStreetMap era il caso peggiore dei tre e non si risolve
vendorando: vedi `js/tabs/mappa.js` e `TILE_URL` in `index.html`.

## Cosa c'è, da dove viene, come è stato verificato

| Percorso | Versione | Licenza | Origine |
|---|---|---|---|
| `leaflet/` | 1.9.4 | BSD-2-Clause | `unpkg.com/leaflet@1.9.4/dist/` |
| `leaflet-heat/` | 0.2.0 | BSD-2-Clause | `unpkg.com/leaflet.heat@0.2.0/dist/` |
| `d3/` | 7.8.5 | ISC | `cdnjs.cloudflare.com/ajax/libs/d3/7.8.5/` |
| `qrcode-generator/` | 2.0.4 | MIT | `cdn.jsdelivr.net/npm/qrcode-generator@2.0.4/dist/qrcode.mjs` |

`sha256`, primi 16 caratteri esadecimali, al momento del vendoring (2026-07-29):

```
leaflet/leaflet.js              db49d009c841f5ca   147 552 B
leaflet/leaflet.css             a783710282418482    14 806 B
leaflet/images/layers.png       1dbbe9d028e292f3       696 B
leaflet/images/layers-2x.png    066daca850d8ffbe     1 259 B
leaflet/images/marker-icon.png  574c3a5cca85f411     1 466 B
leaflet/images/marker-icon-2x   00179c4c1ee830d3     2 464 B
leaflet/images/marker-shadow    264f5c640339f042       618 B
leaflet-heat/leaflet-heat.js    eb952aae5806a110     5 158 B
d3/d3.min.js                    d6b03aefc9f6c44c   279 633 B
qrcode-generator/qrcode.mjs     ea91d7118a539528    51 907 B   (2026-10-06)
```

`qrcode-generator` (Kazuhiko Arase, MIT: l'intestazione con la licenza è nel
file) è stato scaricato da jsdelivr e da unpkg e confrontato byte a byte:
identico. Si carica come modulo ESM con `import()` dinamico solo in
Impostazioni → «Collega l'app» (`js/tabs/collega-app.js`). Verificato
decodificando con zxing-cpp un QR generato dalla libreria: testo identico.

I quattro file di codice sono stati **riscaricati da jsdelivr e confrontati byte
a byte** con la copia da unpkg/cdnjs: identici. Non è una firma dell'autore, ma
un file manomesso avrebbe dovuto esserlo in modo coerente su due CDN
indipendenti. Un checksum pubblicato dall'autore sarebbe meglio; il confronto
incrociato è ciò che si può fare senza fidarsi di un valore ricordato a memoria.

`images/` non è opzionale: `leaflet.css` referenzia i PNG con percorsi relativi
a sé stesso, quindi senza quella directory le icone dei marcatori danno 404 e la
mappa mostra pin invisibili — un guasto che si vede solo aprendo la sezione.

## Aggiornare una libreria

Aggiornare a mano, di proposito: non c'è `package.json` e non ci deve essere.
Il vincolo del progetto è *nessun npm a runtime*, e un aggiornamento automatico
di una dipendenza servita al browser è esattamente ciò che il vendoring evita.

1. scaricare i file nuovi da **due** origini indipendenti e confrontarli;
2. aggiornare versione e checksum in questa tabella;
3. riportare la licenza se è cambiata;
4. aprire la sezione che la usa e verificarla a mano — Mappa per Leaflet, Grafo
   per D3. Non esistono test automatici per queste sezioni.

## Perché non un `import` ESM

Nessuna delle tre è distribuita come modulo ESM nella versione che serve qui:
si caricano come `<script>` e si presentano su `window` (`window.L`,
`window.d3`). I loader in `mappa.js` e `grafo.js` restano quindi iniettori di
tag, cambia solo il `src`. Convertirli a ESM è un lavoro a sé, e non è ciò che
questa modifica sta comprando.

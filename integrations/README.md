# integrations/

Codice che il Second Brain **non esegue**: lo esegue un altro programma.

Le directory di primo livello (`mem0-api/`, `mem0-mcp/`, `mem0-dashboard/`,
`mem0-ingest/`, `eri-rag-api/`) sono servizi di questo progetto — hanno un
`Dockerfile`, un'immagine, una voce nel compose. Quello che sta qui sotto no: è
un innesto in un host di terze parti, che ne detta il ciclo di vita, il formato
del manifesto e il modo in cui viene distribuito.

Un livello per host:

```
integrations/
├── hermes/            add-on facoltativo: il Second Brain come memoria di Hermes
│   ├── second-brain/  il plugin (esattamente ciò che si installa in Hermes)
│   ├── tests/
│   ├── sync.sh        installa / controlla la deriva della copia installata
│   └── README.md      cosa fa, installazione, configurazione, token
└── broker-example/    tool server minimo (contratto del broker, SPEC §32)
```

Sono tutti **facoltativi**: nessun servizio del Second Brain ne dipende e il
compose non li avvia. [`hermes/`](hermes/README.md) serve a chi usa
[Hermes Agent](https://github.com/NousResearch/hermes-agent) e vuole che legga e
scriva nel proprio Second Brain. Non è l'assistente predefinito di ERI: quello è
brain-assist, che fa già da sé memoria di fine conversazione, notifiche e canali
(SPEC §14); Hermes resta un'opzione per chi lo preferisce.

Il criterio è che il prossimo innesto — per esempio il plugin di
un agente — entri aggiungendo una directory e nient'altro,
senza riorganizzare quelle esistenti. Ogni host porta con sé il proprio modo di
distribuire (qui un bind-mount, altrove un pacchetto o un'estensione firmata):
la procedura sta nel README dell'host, non in uno comune che non potrebbe essere
vero per tutti.

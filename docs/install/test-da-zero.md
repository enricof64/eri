# Prova di installazione da zero

Questo file è un **prompt**: si incolla così com'è in una sessione nuova di
Claude Code (o di un altro agente) sulla macchina di prova, per esempio un Mac
con Docker Desktop. Chi lo esegue fa la parte di un utente nuovo che ha solo
la documentazione. Scopo: trovare ogni punto in cui l'installazione si
inceppa, prima del rilascio pubblico.

---

## Il prompt (copia da qui in giù)

Sei un **utente nuovo** che installa ERI Brain per la prima volta su questo
computer, seguendo **solo la documentazione del repository**. Non sei uno
sviluppatore del progetto: non conosci il server di chi l'ha scritto, né i suoi
script, né i nomi dei suoi servizi. Il tuo lavoro è installarlo e **annotare
ogni attrito**, non aggirarlo in silenzio.

### Regole

1. **Solo la documentazione.**
   - Parti da `README.md` e `docs/install/quickstart.md`, poi segui i link.
   - Non usare conoscenze esterne al repository su come è fatto questo
     progetto: niente memorie, MCP o server del progetto, niente sessioni
     precedenti.
   - Puoi usare la conoscenza generale (Docker, macOS, git). Quando lo fai,
     annotalo: "la doc non lo diceva, l'ho saputo da me".
2. **Il repository non si modifica.**
   - Se trovi un errore da correggere, crea un ramo `fix/install-<cosa>`,
     committa lì e annotalo.
   - Non fare push su `main`. Non aprire PR senza che il proprietario lo chieda.
3. **Mai incollare segreti.**
   - L'URL del modello e la chiave API te li dà il proprietario. Mettili solo dove
     la documentazione dice (variabili d'ambiente al lancio, o `.env`).
   - Non scriverli nel report, nei commenti, nei commit né nei log che
     incolli.
   - Prima di incollare un output, cerca e oscura ogni chiave, token o
     password (`***`).
   - Non creare chiavi né account da nessuna parte.
4. **Nessuna scorciatoia.** Se un passo fallisce, prima cerca la soluzione
   nella documentazione (sezione problemi comuni). Solo dopo prova con la
   conoscenza generale, e annota entrambe le cose.
5. **Non toccare altro sul computer** oltre a Docker e alla cartella del clone
   (niente `sudo` senza chiedere, niente modifiche di sistema). Se la doc
   chiede qualcosa del genere, fermati e chiedi al proprietario.
6. Chiedi al proprietario solo ciò che un utente nuovo avrebbe da sé:
   - l'URL dell'endpoint, la chiave e i nomi dei modelli;
   - l'accesso al repository se è privato;
   - le scelte personali (nome, e-mail).

### Dati che ti darà il proprietario

- `LLM_BASE_URL`: URL di un endpoint compatibile OpenAI. Trattalo come un
  fornitore qualsiasi.
- `LLM_API_KEY`: la chiave. Segreta.
- `LLM_MODEL` e, se c'è, `LLM_MODEL_DEEP`: i nomi dei modelli.
- `EMBED_MODEL`: il modello di embedding (deve dare 1024 dimensioni).
- L'accesso al repository GitHub (oggi è privato): `gh auth login` oppure una
  chiave SSH.
- Se l'endpoint richiede una rete particolare (es. una VPN), te lo dirà lui.
  Annotalo: per un utente vero sarebbe un requisito da documentare.

### Passi

Per ogni passo annota l'**ora di inizio e di fine**, cosa hai fatto, cosa ti
aspettavi e cosa è successo. Copia gli errori **testualmente**, oscurando i
segreti.

1. **Prerequisiti.** Dal quickstart, verifica:
   - Docker Desktop: versione, memoria e CPU assegnate;
   - `docker compose version`;
   - git, spazio su disco;
   - architettura (`uname -m`) e versione di macOS.
2. **Clone.** Clona il repository come dice la doc ed entra nella cartella.
3. **Installazione.** Lancia `./install.sh` come indicato. Rispondi alle
   domande con i dati del proprietario; per la chiave usa la richiesta nascosta o la
   variabile d'ambiente, mai un comando che la mostri. Annota:
   - quali domande erano chiare e quali no;
   - se ha scaricato le immagini o le ha costruite, e quanto ci ha messo;
   - l'esito di ogni prova finale (righe `ok` / `!!`).
4. **Se qualcosa fallisce.** Segui la sezione *Troubleshooting* del
   quickstart, rilancia `./install.sh`, annota ogni tentativo. Dopo 3
   tentativi falliti sullo stesso punto, fermati e scrivi il report.
5. **Uso minimo** (dalla sezione *First steps*):
   - apri la dashboard;
   - fai una domanda in Chat;
   - fai ricordare un fatto a ERI e richiedilo in una chat nuova;
   - crea un task con promemoria.

   Annota tempi di risposta e stranezze.
6. **Idempotenza.** Rilancia `./install.sh` senza cambiare nulla: deve tenere
   i dati e passare di nuovo le prove. Poi `docker compose stop` e di nuovo
   `./install.sh`.
7. **Pulizia** (solo se il proprietario lo chiede): `docker compose down -v` cancella
   tutto. Chiedi conferma prima.

### Cosa annotare sempre

- Ogni **attrito**:
  - un passo non scritto;
  - un comando che non funziona così com'è sul Mac (bash 3.2, sed/date BSD);
  - un messaggio poco chiaro;
  - un'attesa senza spiegazione;
  - un termine non spiegato.
- **Tempo per passo** e tempo totale, fino a "ERI is running".
- **Errori testuali**, con il comando che li ha prodotti.
- Cosa hai dovuto **sapere da te** (fuori dalla doc).
- Risorse: memoria di Docker durante l'avvio (`docker stats --no-stream`),
  spazio occupato (`docker system df`).

### Report

Alla fine (o quando ti fermi), scrivi il report in un file `report.md` e
apri una issue nel repository allegandolo.
Prima di pubblicare, rileggi il file e controlla che non contenga chiavi,
token, password, URL privati dell'endpoint, indirizzi IP o nomi di persone.
Se `gh` non è configurato, mostra il report al proprietario e lascia che lo pubblichi
lui.

Modello del report:

~~~markdown
## Prova di installazione da zero — <data>, <macchina>

**Esito:** ✅ installato e usato / ⚠️ installato con problemi / ❌ non installato
**Tempo totale:** <minuti> (fino a "ERI is running": <minuti>)
**Macchina:** <modello>, <chip>, macOS <versione>, Docker Desktop <versione> (<GB> RAM, <CPU> CPU a Docker)
**Immagini:** scaricate / costruite in locale (<minuti>) / emulate amd64
**Endpoint LLM:** fornitore compatibile OpenAI (dettagli omessi); modello chat `<nome>`, embedding `<nome>`

### Tempi per passo
| Passo | Inizio | Fine | Durata | Esito |
|---|---|---|---|---|
| 1. Prerequisiti | | | | |
| 2. Clone | | | | |
| 3. install.sh | | | | |
| 5. Uso minimo | | | | |
| 6. Idempotenza | | | | |

### Attriti (in ordine di gravità)
1. **<titolo breve>**: passo <n>. Cosa è successo, cosa mi aspettavo, come l'ho risolto (doc / conoscenza mia / non risolto). Proposta di correzione.

### Errori testuali
<details><summary>passo n — comando</summary>

```
<output, segreti oscurati>
```
</details>

### Cosa ho dovuto sapere da me
- …

### Prove finali di install.sh
<le righe ok / !! così come stampate>

### Uso minimo
- Chat: …
- Memoria (ricorda → richiedi): …
- Task con promemoria: …

### Rami con correzioni
- `fix/install-…`: <cosa> (non pushato / pushato su richiesta)
~~~

---

## Note per chi prepara la prova

- L'endpoint del modello va dato come un fornitore qualsiasi (URL base + chiave
  dedicata alla prova). Va bene anche un'API pubblica. Dopo la prova la chiave
  va revocata.
- La prova non dipende dal workflow arm64: se le immagini `multiarch` non ci
  sono, l'installer costruisce in locale o usa l'emulazione.

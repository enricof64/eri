# Memorie dai documenti: cosa fa il distillatore e come tenerlo lontano da una cartella

ERI legge i tuoi documenti (Nextcloud, Paperless, ...) in due modi: li **indicizza**, così puoi cercarli, e una volta a settimana li
**distilla** in memorie su di te. La distillazione è la parte che può sbagliare: un quiz, lo screenshot di un mockup o la scheda di un'altra
persona non sono fatti su di te. Progetto e numeri: [`../design/2026-11-29-memories-from-documents.md`](../design/2026-11-29-memories-from-documents.md).

## Cosa succede a un documento

1. Un **classificatore** decide che cosa è (busta paga, un tuo appunto, una scheda contatto, un quiz, uno screenshot, un modello, un file di credenziali...).
   Solo i documenti su di te producono memorie. Gli altri restano ricercabili e non diventano mai memorie.
2. L'**estrattore** restituisce fatti, ciascuno con il suo soggetto, una citazione copiata dal documento e se il documento lo *afferma*.
3. Un **controllo** verifica citazione e numeri sul testo, scarta i segreti e smista: i fatti semplici diventano memorie; preferenze, salute,
   identità, relazioni e fatti su altre persone diventano **proposte**.
4. Le **proposte** aspettano in *Memorie → Proposte da documenti*. Vedi al massimo 5 documenti al giorno (`MEMORY_PROPOSAL_DAILY_DOCS`).
   Una proposta diventa memoria solo se dici di sì (un fatto, oppure *tutto giusto per questo documento*); un no vale per quella versione
   del documento; una proposta senza risposta scade dopo 60 giorni e non diventa mai memoria.

## Tenere un documento, una cartella o un corso fuori dal distillatore (`nodistill`)

`nobrain` toglie il documento anche dalla ricerca. `nodistill` lo lascia ricercabile e gli impedisce soltanto di diventare memorie o proposte.

- **Tag Nextcloud**: da qualunque client Nextcloud dai alla cartella (o a un file) il tag di sistema `nodistill`. Una cartella taggata copre tutto
  ciò che contiene. Vale dal prossimo giro dell'ingest, senza toccare il server. Il nome del tag si cambia con `INGEST_NODISTILL_TAGS`.
- **Tag Paperless**: tagga il documento `nodistill`.
- **Elenco di percorsi (lato server)**: `DISTILL_EXCLUDE_PATHS` su `mem0-ingest`, frammenti di percorso Nextcloud separati da virgola, senza distinzione
  fra maiuscole e minuscole, per esempio `/downloads/export-grafici/,/universita/`. Chiude anche i documenti messi in coda prima di aggiungere il percorso
  (vengono completati senza essere letti).

Candidati tipici: cartelle di export grafici e screenshot, corsi universitari (quiz, interviste, appunti di lezione), guide e modelli scaricati.
Le memorie già create da quelle cartelle **non** vengono tolte da questa funzione: le elenca il dry run (`scripts/memory-doc-classify-dryrun.py`) perché
sia tu a decidere.

## Riassunti e «è ancora vero?»

I riassunti settimanali (`scripts/hierarchy.py`) vengono riscritti sul posto, uno per categoria e un profilo per persona, e dicono da che cosa nascono
(`provenance.derived_from`: conteggi per tipo, quanti hai confermato, il tipo più debole). I fatti da documento non confermati su preferenze, salute, identità o
relazioni non entrano mai in un riassunto. `python3 scripts/hierarchy.py --plan` stampa solo conteggi (cosa creerebbe, aggiornerebbe, ritirerebbe); `HIERARCHY_CLEANUP=1`
ritira anche le copie duplicate più vecchie (in modo morbido, reversibile). Un fatto senza chiave non viene mai sostituito da un valore più nuovo, quindi
*Memorie → È ancora vero?* ne chiede uno al giorno (`MEMORY_STILL_TRUE_DAILY`): sì lo conferma, no lo ritira, più tardi lo riprende fra 30 giorni.

## Impostazioni (sul container `mem0-ingest`, e una su `mem0-api`)

| Variabile | Predefinito | |
|---|---|---|
| `DISTILL_CLASSIFY` | `on` | `on`, `shadow` (classifica e registra, estrae come prima), `off` |
| `DISTILL_EXTRACT` | `v6` | `v6` (proposte + controllo) oppure `v5` (prompt precedente) |
| `DISTILL_EXTRACT_VARIANT` | `recall` | formulazione `recall` o `strict` del prompt di estrazione |
| `DISTILL_OWNER_ALIASES` | vuoto | nomi o soprannomi con cui il proprietario compare nei documenti |
| `DISTILL_EXCLUDE_PATHS` | vuoto | `nodistill` per percorso |
| `INGEST_NODISTILL_TAGS` | `nodistill` | nomi di tag che significano `nodistill` |
| `MEMORY_PROPOSAL_DAILY_DOCS` (mem0-api) | `5` | documenti mostrati al giorno |
| `MEMORY_STILL_TRUE_DAILY` (mem0-api) | `1` | carte «è ancora vero?» al giorno |
| `HIERARCHY_CLEANUP` (cron dell'host) | spento | `1` ritira i riassunti duplicati più vecchi |

**Ordine di deploy**: applica le migrazioni `0020_distill_classification` e `0021_memory_proposals`, poi `mem0-api`, poi `mem0-ingest`.
Se l'ingest deve andare per primo, avvialo con `DISTILL_CLASSIFY=shadow`.

# Tradurre ERI

*English: [translating.md](translating.md)*

Regole e processo sono in [CONTRIBUTING.it.md](../CONTRIBUTING.it.md#traduzioni);
formato dei file, chiavi e domini in [`i18n/README.md`](../i18n/README.md)
(in inglese). Questa pagina è il percorso guidato.

## Aggiungere una lingua (esempio: francese)

1. Chiedila: apri una issue «language: fr». Un maintainer aggiunge `fr` a
   `i18n/config.json` con stato `draft`.
2. Traduci, in uno dei due modi:
   - **Weblate** (quando sarà attivo, vedi [`weblate/README.md`](../weblate/README.md)):
     apri il progetto, scegli la lingua, traduci stringa per stringa. Niente Git.
   - **File:** copia `i18n/src/en/<dominio>.json` in `i18n/src/fr/<dominio>.json`
     e traduci i valori, mai le chiavi. Apri una pull request con
     `git commit -s`.
3. Esegui `node scripts/i18n-check.mjs`: rifiuta segnaposto rotti, ICU non
   valido e plurali incompleti per la tua lingua.
4. Un secondo madrelingua rivede. La lingua si pubblica al 90% tradotta e
   revisionata e al 100% delle stringhe di sicurezza.

## Cosa non si traduce

Prompt di sistema e descrizioni degli strumenti, ID degli strumenti, codici di
errore, nomi di prodotto (ERI, Brain, Chat, Note, Task), campi API e contenuti
dell'utente.

## Traduzione automatica

Solo come bozza, rivista da una persona prima della pubblicazione.

## Nota sui cataloghi web di oggi

Finché il generatore non diventa il punto di modifica, la dashboard web continua
a leggere `mem0-dashboard/locales/*.json`; vedi [`docs/i18n.md`](i18n.md) per la
procedura attuale e [`i18n/README.md`](../i18n/README.md) per la sorgente
centrale.

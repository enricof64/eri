# ERI Health — fonti del sapere e licenze

Ogni risposta di `cerca_manuale_salute`, `interazioni` e `sintomi_triage`
porta la sua fonte, perché il modello la possa citare. Nessun testo protetto
da copyright è copiato: dove la fonte non è riutilizzabile la riassumiamo con
parole nostre e mettiamo solo il link.

| Fonte | Cosa ci prendiamo | Licenza | Dove sta | Come arriva |
|---|---|---|---|---|
| Note curate ERI Health (`health_agent/data/manuale/*.md`) | Testi originali in italiano: lettura degli esami del sangue, integratori (evidenza, dosi, limiti EFSA, interazioni), sonno, HRV e recupero, allenamento e nutrizione, sintomi e segnali d'allarme, farmaci da banco e accesso alle cure in Italia e Francia | MIT (come il repository) | nel pacchetto (seme) | ingerito al primo uso se il DB manca o il seme è cambiato |
| NIH Office of Dietary Supplements, fact sheets | dosi, interazioni con farmaci, carenze: **riassunti nostri** con link alla scheda | pubblico dominio (governo USA) | seme e tabella delle interazioni | — (il sito e l'API sono dietro una verifica Cloudflare: 403 il 2026-10-13, quindi niente download) |
| NCCIH (NIH), schede su erbe e integratori | iperico, ginkgo, curcuma, melatonina, ashwagandha, lievito di riso rosso, berberina: riassunti nostri | pubblico dominio | tabella delle interazioni, seme | — |
| FDA (safety communication biotina 2017/2019; ibuprofene e aspirina 2006; pompelmo) | riassunti nostri | pubblico dominio | tabella e seme | — |
| EFSA (livelli massimi tollerabili, DRV, caffeina) | numeri riassunti con link | riuso consentito con citazione della fonte | seme | — |
| Linee guida ESC/EAS 2019, ADA, KDIGO, Endocrine Society 2024, OMS 2020, AASM 2015, CREA 2018, ISSN | soglie e raccomandazioni **citate**, non copiate | — | seme (`labs.py` per gli intervalli indicativi) | — |
| MedlinePlus Health Topics (NLM) | riassunti in inglese dei temi di salute (~1.000), uno o più passaggi per tema, con titolo e URL | pubblico dominio (NLM); citiamo MedlinePlus come fonte. L'enciclopedia A.D.A.M. (protetta) NON è nel file e non è usata | DB in `HEALTH_DATA_DIR` | `build_manuale` scarica l'ultimo `mplus_topics_AAAA-MM-GG.xml` da medlineplus.gov/xml.html |
| NHS website content API | pagine «conditions» scelte a mano (influenza, mal di gola, febbre, sepsi, ictus…) | Open Government Licence v3.0 («Contains public sector information licensed under the OGL v3.0»); immagini e contenuti di terzi esclusi | DB | `build_manuale`, SOLO con `NHS_API_KEY` (gratuita, developer.api.service.nhs.uk) |
| openFDA drug labels | la sezione «Drug interactions» del foglietto USA di un principio attivo, cercata per i nomi inglesi dell'altro prodotto | pubblico dominio / CC0 (open.fda.gov/license) | cache su disco `HEALTH_DATA_DIR/cache/openfda` (30 giorni) | API a richiesta, solo il **nome generico** (mai chi chiede); `HEALTH_OPENFDA=off` la spegne |
| Triage (`health_agent/triage.py`) | segnali d'allarme e consigli: riassunti nostri da NHS 111 / NHS inform (OGL v3), MedlinePlus, CDC (BE-FAST, sepsi), NICE NG51/NG143, punteggio McIsaac | MIT (testo nostro) | pacchetto | — |

Fonti valutate e **non** usate:

- Examine.com, UpToDate, Medscape, MSD Manuals, Natural Medicines (anche le
  pagine «Herbs and Supplements» di MedlinePlus, che sono loro): contenuti
  protetti. Non si copiano.
- NLM RxNav Drug Interaction API: ritirata da NLM il 2 gennaio 2024.
- Wikipedia: utile ma non necessaria qui; si può aggiungere come in ERI Chef
  (CC BY-SA, attribuzione per pagina) se servisse più italiano.

## Ricostruire

```sh
docker exec health-agent python -m health_agent.build_manuale              # seme + MedlinePlus (+ NHS con la chiave)
docker exec health-agent python -m health_agent.build_manuale --solo-seme  # offline
```

Ogni fonte è sostituita in blocco: rieseguire non duplica. Senza rete il
servizio funziona con il seme. Gli embeddings (`HEALTH_EMBED_URL`,
`HEALTH_EMBED_MODEL`) vanno puntati SOLO a un modello locale (es. LiteLLM
`eri-embed` servito in casa): le domande dell'utente passano di lì.

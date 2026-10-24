# ERI Chef — fonti del sapere di cucina e licenze

Gli strumenti `cerca_manuale`, `info_alimento` e `abbinamenti` rispondono con
dati che hanno sempre una fonte dichiarata, ripetuta in ogni risposta perché il
modello la possa citare. Questa pagina elenca le fonti, la licenza e l'uso che
ne facciamo.

| Fonte | Cosa ci prendiamo | Licenza | Dove sta | Come arriva |
|---|---|---|---|---|
| Note curate ERI Chef (`chef_agent/data/manuale/*.md`) | Testi originali in italiano: punti di cottura, cottura inversa, riposo, Maillard, brasature, frittura, sottovuoto, salse ed emulsioni, salamoie, basi italiane, conservazione, pasticceria | MIT (come il repository) | nel pacchetto (seme) | ingerito al primo uso se il DB manca o il seme è cambiato |
| USDA FSIS (temperature minime, zona di pericolo, scongelamento, congelatore, Appendix A) | numeri riassunti e arrotondati per eccesso nelle note curate, con link | pubblico dominio (opera del governo USA) | nel seme | idem |
| FDA Food Code 2022 (raffreddamento) | regola 57→21 °C in 2 h, →5 °C in 6 h | pubblico dominio | nel seme | idem |
| Reg. (UE) 1169/2011, Reg. (CE) 853/2004 e (UE) 1276/2011, Ministero della Salute, ISS/EpiCentro, EFSA | allergeni, Anisakis, botulino: riassunti nostri con link | atti normativi / informazione pubblica, citati non copiati | nel seme | idem |
| D. Baldwin, *A Practical Guide to Sous Vide Cooking* | **solo link** e riferimenti puntuali (es. 54,4 °C / 4 h; uova pastorizzate 57,5 °C × 75 min). Le tabelle sottovuoto sono nostre. Il testo della guida è CC BY-NC-SA: non lo copiamo | — | link nel seme | — |
| Wikibooks Cookbook (en) — pagine di tecnica scelte a mano | testo semplice per sezioni, con titolo e URL della pagina | CC BY-SA 4.0 (autori: cronologia della pagina) | DB in `CHEF_DATA_DIR` | `build_manuale` |
| Wikipedia in italiano — voci di tecnica e cucina scelte a mano | idem | CC BY-SA 4.0 | DB | `build_manuale` |
| Tabella alimenti (`chef_agent/data/alimenti.json`) | stagionalità in Italia, allergeni UE, conservazione, usi, nomi inglesi per USDA | MIT | pacchetto | — |
| USDA FoodData Central (Foundation, SR Legacy) | valori nutrizionali per 100 g | pubblico dominio (CC0) | cache su disco `CHEF_DATA_DIR/cache/fdc` (180 giorni) | API a richiesta (`FDC_API_KEY`, altrimenti `DEMO_KEY`) |
| Open Food Facts | prodotti confezionati e codici a barre: allergeni, tracce, valori, Nutri-Score | ODbL (banca dati), DbCL (contenuti); attribuzione «© contributori Open Food Facts» in ogni risposta | cache `CHEF_DATA_DIR/cache/off` (14 giorni) | API a richiesta, User-Agent dichiarato |
| Tabella abbinamenti (`chef_agent/data/abbinamenti.json`) | abbinamenti con il perché e piatti classici | MIT | pacchetto | — |
| FlavorGraph (Park et al., *Scientific Reports* 2021, github.com/lamypark/FlavorGraph) | coppie di ingredienti per co-occorrenza nelle ricette e composti aromatici in comune | Apache-2.0 (repository) | tabella `fg_pairs` nel DB | `build_manuale` scarica `nodes_191120.csv` e `edges_191120.csv` |

Fonti valutate e **non** usate:

- *The Flavor Bible* e libri simili: testo protetto, non si copia.
- Ahn et al. 2011 (*Flavor network and the principles of food pairing*): articolo
  e dati supplementari CC BY-NC-SA, non compatibili con un rilascio pubblico
  senza vincoli; citato solo come idea (nota «Principi di abbinamento»).
- Testo della guida di D. Baldwin (CC BY-NC-SA): solo link.

Nota su FlavorGraph: il repository è Apache-2.0; i dati derivano da ricette
pubbliche (Recipe1M) e da FlavorDB. Usiamo solo la struttura del grafo
(coppie, punteggi, numero di composti in comune), non testi di ricette. Se
serve una distribuzione senza alcun dubbio, si costruisce con
`--no-flavorgraph` e restano gli abbinamenti curati.

## Ricostruire

```sh
docker exec chef-agent python -m chef_agent.build_manuale          # tutto
docker exec chef-agent python -m chef_agent.build_manuale --solo-seme
```

Ogni fonte viene sostituita in blocco: rieseguire non duplica. Senza rete
il servizio funziona comunque con il seme.

# ERI Chef: sources of cooking knowledge and licences

The tools `cerca_manuale`, `info_alimento` and `abbinamenti` answer with
data that always has a declared source, repeated in every answer so that the
model can cite it. This page lists the sources, the licence and how we
use them. Note: the curated manual notes are data for the assistant and are in Italian on purpose.

| Source | What we take | Licence | Where it lives | How it arrives |
|---|---|---|---|---|
| ERI Chef curated notes (`chef_agent/data/manuale/*.md`) | Original texts in Italian: cooking points, reverse sear, resting, Maillard, braising, frying, sous vide, sauces and emulsions, brines, Italian bases, preservation, pastry | MIT (like the repository) | in the package (seed) | ingested on first use if the DB is missing or the seed changed |
| USDA FSIS (minimum temperatures, danger zone, thawing, freezer, Appendix A) | numbers summarised and rounded up in the curated notes, with links | public domain (US government work) | in the seed | same |
| FDA Food Code 2022 (cooling) | rule 57→21 °C in 2 h, →5 °C in 6 h | public domain | in the seed | same |
| Reg. (EU) 1169/2011, Reg. (EC) 853/2004 and (EU) 1276/2011, Italian Ministry of Health, ISS/EpiCentro, EFSA | allergens, Anisakis, botulism: our own summaries with links | legislative acts / public information, cited not copied | in the seed | same |
| D. Baldwin, *A Practical Guide to Sous Vide Cooking* | **link only** and specific references (e.g. 54.4 °C / 4 h; pasteurised eggs 57.5 °C × 75 min). The sous vide tables are ours. The guide's text is CC BY-NC-SA: we do not copy it | — | link in the seed | — |
| Wikibooks Cookbook (en), hand-picked technique pages | plain text by section, with the page's title and URL | CC BY-SA 4.0 (authors: page history) | DB in `CHEF_DATA_DIR` | `build_manuale` |
| Italian Wikipedia, hand-picked technique and cooking entries | same | CC BY-SA 4.0 | DB | `build_manuale` |
| Foods table (`chef_agent/data/alimenti.json`) | seasonality in Italy, EU allergens, preservation, uses, English names for USDA | MIT | package | — |
| USDA FoodData Central (Foundation, SR Legacy) | nutritional values per 100 g | public domain (CC0) | disk cache `CHEF_DATA_DIR/cache/fdc` (180 days) | API on request (`FDC_API_KEY`, otherwise `DEMO_KEY`) |
| Open Food Facts | packaged products and barcodes: allergens, traces, values, Nutri-Score | ODbL (database), DbCL (contents); attribution "© Open Food Facts contributors" in every answer | cache `CHEF_DATA_DIR/cache/off` (14 days) | API on request, declared User-Agent |
| Pairings table (`chef_agent/data/abbinamenti.json`) | pairings with the why and classic dishes | MIT | package | — |
| FlavorGraph (Park et al., *Scientific Reports* 2021, github.com/lamypark/FlavorGraph) | ingredient pairs by co-occurrence in recipes and shared aroma compounds | Apache-2.0 (repository) | table `fg_pairs` in the DB | `build_manuale` downloads `nodes_191120.csv` and `edges_191120.csv` |

Sources evaluated and **not** used:

- *The Flavor Bible* and similar books: protected text, not copied.
- Ahn et al. 2011 (*Flavor network and the principles of food pairing*): article
  and supplementary data CC BY-NC-SA, not compatible with a public release
  without constraints; cited only as an idea (note "Pairing principles").
- The text of D. Baldwin's guide (CC BY-NC-SA): link only.

Note on FlavorGraph: the repository is Apache-2.0; the data derive from public
recipes (Recipe1M) and from FlavorDB. We use only the graph's structure
(pairs, scores, number of shared compounds), not recipe texts. If
a distribution with no doubt at all is needed, build with
`--no-flavorgraph` and the curated pairings remain.

## Rebuilding

```sh
docker exec chef-agent python -m chef_agent.build_manuale          # everything
docker exec chef-agent python -m chef_agent.build_manuale --solo-seme
```

Each source is replaced as a whole: re-running does not duplicate. Without a network
the service works anyway with the seed.

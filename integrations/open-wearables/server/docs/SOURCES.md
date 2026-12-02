# ERI Health: sources of knowledge and licences

Every answer of `cerca_manuale_salute`, `interazioni` and `sintomi_triage`
carries its source, so that the model can cite it. No copyrighted text
is copied: where the source cannot be reused we summarise it in
our own words and put only the link. The curated manual notes are data for the assistant and are in Italian on purpose.

| Source | What we take | Licence | Where it lives | How it arrives |
|---|---|---|---|---|
| ERI Health curated notes (`health_agent/data/manuale/*.md`) | Original texts in Italian: reading blood tests, supplements (evidence, doses, EFSA limits, interactions), sleep, HRV and recovery, training and nutrition, symptoms and red flags, over-the-counter medicines and access to care in Italy and France | MIT (like the repository) | in the package (seed) | ingested on first use if the DB is missing or the seed changed |
| NIH Office of Dietary Supplements, fact sheets | doses, drug interactions, deficiencies: **our own summaries** with a link to the sheet | public domain (US government) | seed and interactions table | — (the site and API are behind a Cloudflare check: 403 on 2026-10-13, so no download) |
| NCCIH (NIH), herb and supplement sheets | St John's wort, ginkgo, turmeric, melatonin, ashwagandha, red yeast rice, berberine: our own summaries | public domain | interactions table, seed | — |
| FDA (biotin safety communication 2017/2019; ibuprofen and aspirin 2006; grapefruit) | our own summaries | public domain | table and seed | — |
| EFSA (tolerable upper levels, DRV, caffeine) | numbers summarised with a link | reuse allowed with citation of the source | seed | — |
| ESC/EAS 2019, ADA, KDIGO, Endocrine Society 2024, WHO 2020, AASM 2015, CREA 2018, ISSN guidelines | thresholds and recommendations **cited**, not copied | — | seed (`labs.py` for the indicative ranges) | — |
| MedlinePlus Health Topics (NLM) | English summaries of health topics (~1,000), one or more passages per topic, with title and URL | public domain (NLM); we cite MedlinePlus as the source. The A.D.A.M. encyclopedia (protected) is NOT in the file and is not used | DB in `HEALTH_DATA_DIR` | `build_manuale` downloads the latest `mplus_topics_YYYY-MM-DD.xml` from medlineplus.gov/xml.html |
| NHS website content API | hand-picked "conditions" pages (flu, sore throat, fever, sepsis, stroke…) | Open Government Licence v3.0 ("Contains public sector information licensed under the OGL v3.0"); third-party images and content excluded | DB | `build_manuale`, ONLY with `NHS_API_KEY` (free, developer.api.service.nhs.uk) |
| openFDA drug labels | the "Drug interactions" section of the US label of an active ingredient, searched by the other product's English names | public domain / CC0 (open.fda.gov/license) | disk cache `HEALTH_DATA_DIR/cache/openfda` (30 days) | API on request, only the **generic name** (never who asks); **opt-in**: off by default, `HEALTH_OPENFDA=on` turns it on |
| Triage (`health_agent/triage.py`) | red flags and advice: our own summaries from NHS 111 / NHS inform (OGL v3), MedlinePlus, CDC (BE-FAST, sepsis), NICE NG51/NG143, McIsaac score | MIT (our text) | package | — |

Sources evaluated and **not** used:

- Examine.com, UpToDate, Medscape, MSD Manuals, Natural Medicines (also
  MedlinePlus's "Herbs and Supplements" pages, which belong to them): protected
  contents. Not copied.
- NLM RxNav Drug Interaction API: withdrawn by NLM on 2 January 2024.
- Wikipedia: useful but not needed here; it can be added as in ERI Chef
  (CC BY-SA, per-page attribution) if more Italian is needed.

## Rebuilding

```sh
docker exec health-agent python -m health_agent.build_manuale              # seed + MedlinePlus (+ NHS with the key)
docker exec health-agent python -m health_agent.build_manuale --solo-seme  # offline
```

Each source is replaced as a whole: re-running does not duplicate. Without a network the
service works with the seed. The embeddings (`HEALTH_EMBED_URL`,
`HEALTH_EMBED_MODEL`) must point ONLY at a local model (e.g. LiteLLM
`eri-embed` served at home): the user's questions pass through there.

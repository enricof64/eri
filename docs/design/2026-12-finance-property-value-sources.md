# Free sources for a property value indicator (2026-12-29)

Status: research only; the one thing built is the typed «market indicator» of section 5. Companion of `2026-12-finance-assets.md` (section 8) and SPEC §922.6.
Figures and facts below were read on the publishers' own pages on 2026-12-29 unless marked «not verified». Nothing here is a valuation.

## 1. France: DVF («demandes de valeurs foncières»)

| Question | Answer |
|---|---|
| What it is | The land registry's list of real-estate sales of the last five years (from notarial deeds and cadastral data), as text files with `|` as separator |
| What it gives | Individual **sales**: date, price, kind of property, built surface and land surface, commune and parcel. These are **comparables**, not an estimate: ERI would still have to pick similar sales and compute a median per square metre |
| Licence | Open Licence version 2.0 (attribution) |
| Update | Twice a year (April and October); each delivery deletes and replaces all earlier files. The latest delivery noted on the page was 12 October 2026 |
| Coverage | Metropolitan France and the overseas departments, **except Alsace, Moselle and Mayotte** |
| Reliability | Not stated by the publisher. New sales are added to earlier years at each delivery, so recent months are incomplete. A sale can bundle several lots or a whole building, which makes a per-m2 figure wrong unless filtered |
| Privacy | The publisher says the files contain personal data and that reuse must not allow indirect re-identification of people or indexing by search engines. ERI must therefore never show a single sale with its parcel to anyone: only an aggregate (median per m2 over many sales of one commune) |
| Cost of using it | Large files (national, per year). A per-commune extract needs a download plus a filter job on the host, or a third-party API (not verified: terms, uptime and licence of such mirrors are theirs) |

## 2. Italy: OMI («Osservatorio del Mercato Immobiliare», Agenzia delle Entrate)

| Question | Answer |
|---|---|
| What it gives | For each OMI zone of each commune: a **minimum and maximum value per m2**, for market value and for rent, by kind of property and condition |
| Licence | The page names **no formal open licence**. It requires the source to be cited as «Agenzia delle Entrate – OMI». A third-party article states Creative Commons Attribution for the new open-data catalogue (not verified on the agency's own page): treat the licence as unconfirmed until read there |
| Update | Every six months. The latest period on the page was the first half of 2026 (page updated 15 October 2026); downloads go back to 2004 |
| Reliability | The agency itself says the quotations are only a rough indication («indicazioni di valore di larga massima») and **cannot replace a specific appraisal** |
| Hard part | A property has to be put in a **zone**: that needs an address geocoded to a polygon (zone geometry is a separate download) or the person typing the zone code. Without it the figure is for the wrong place |

## 3. What this means for ERI

- Both sources give **ranges or comparables per area**, never the value of a given flat. They are useful as a sanity check beside the value the person declared, not as a value.
- Neither is a safe default for an automatic call: DVF is a multi-gigabyte data job with a re-identification rule, OMI needs a zone lookup and has no confirmed licence text.
- Sending an address to a geocoder to find the zone would send personal data to a third party. §922.6 allows a provider to receive only the descriptive attributes the person typed; an address is not one by default.

## 4. Decision

No network adapter is built now. If the owner wants one later, the shape that respects §922.6 is a `ValuationProvider` adapter that reads a **local, pre-aggregated table** (commune or zone code → median or min/max per m2, source and date) that the installer loads from the open data; the person gives only the commune or zone code. It would return a **range**, labelled «market range, not an appraisal», and be displayed beside the declared value, never stored as an accepted valuation.

## 5. Built: the typed market indicator

The simple, safe part that is built: on a real-estate asset the person may type the **area** and a **reference price per m2** (and where it comes from, for example the median of the open sales data of their commune that they looked up themselves). ERI shows `area × price` as «Market indicator (optional)» next to the declared value, with the difference in percent.

- Off by default: it exists only when the person typed both numbers; removing them removes it.
- Display only: it is computed when the asset is read, never stored as a valuation, never in a total, never a pending estimate (so it can never be accepted in place of the declared value).
- No network call and no data leaves the server.

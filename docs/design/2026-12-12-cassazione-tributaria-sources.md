# Tax case law of the Corte di cassazione for the fiscal assistant: which sources can be used, and how

Status: research and plan, no code, no flag, no data loaded. Date: 2026-12-12. Scope: the fiscal assistant (`rag-fiscale`, the tax tools of `brain-assist`).
Nothing in this document is legal advice: it records what each source's own terms say, with the passage, and where a term could not be read it says so.

## Riepilogo in italiano

Le sentenze della Cassazione tributaria **non si possono scaricare in blocco** da SentenzeWeb/Italgiure: le note legali vietano diffusione, riproduzione, elaborazione e reimpiego «anche con sistemi di Intelligenza Artificiale» e gli accessi massivi con spider. Andare più piano non cambia il divieto, perché la frase non parla di velocità ma di che cosa si può fare con i documenti. Non esiste un'API né un open data della Cassazione.

Si può invece costruire una base solida con tre livelli:
- **A, caricamento completo, licenza che lo consente**: Corte costituzionale (CC BY-SA 3.0, il sottoinsieme tributario), giurisprudenza UE su EUR-Lex (riuso anche commerciale), leggi da Normattiva (già in uso).
- **B, solo puntatori e citazioni** con il link ufficiale: le rassegne del Massimario della Cassazione, la banca dati di merito del MEF e il Massimario tributario nazionale, la prassi dell'Agenzia delle Entrate, dopo aver letto i loro termini.
- **C, a richiesta**: per una sentenza di Cassazione precisa, ERI dà gli estremi e il link ufficiale; la legge la persona. Le sentenze dei propri contenziosi sono documenti propri e vanno in Paperless.

Per avere di più serve **chiedere l'autorizzazione** al CED della Cassazione. Una bozza è nella sezione 7.

## 1. The constraint, stated once

The Corte di cassazione's own legal notes, read on 2026-12-12 at `cortedicassazione.it/it/note_legali.page`, have two parts that matter:

- **General part of the site** (section «Regime di utilizzazione dei materiali»): the site and its data «possono essere utilizzati solo per uso personale»; «La riproduzione dei testi forniti nel formato elettronico è consentita purchè venga menzionata la fonte»; the user may not use them or let third parties use them for commercial purposes. No open licence is named.
- **SentenzeWeb / Italgiure, case-law database** (section 1.2): diffusion «con qualsiasi mezzo, anche gratuita» is forbidden, and so are «la loro riproduzione nonché l'elaborazione ed il loro reimpiego, anche con sistemi di Intelligenza Artificiale»; «accessi massivi» through automatic extraction tools («spider») are inhibited; the administration monitors access; use is non-commercial and for the user's own purposes.

Consequence: a slow crawl of SentenzeWeb is still reproduction, processing and re-use by an AI system. The rate is not the rule. This plan therefore never fetches SentenzeWeb in bulk, and never feeds its texts to the assistant's index.
An earlier check (2026-12-11) found the Italgiure host unreachable from this server (connection refused), and the Corte's Ufficio CED answered an academic enquiry in February 2026 that crawling and scraping are not allowed without authorisation and that no re-use procedure exists (reported by a secondary source, see the table; not re-verified at the source).

## 2. Sources checked

«Verified» = the passage was read at the source on 2026-12-12 (or 2026-12-11 for the Cassazione notes). «Secondary» = reported by a third party. «Not verified» = the page could not be read, so no claim is made.

| # | Source | What it really contains | Tax coverage | Terms (passage) | Format and volume | Status |
|---|---|---|---|---|---|---|
| 1 | SentenzeWeb / Italgiure (Cassazione) | Full text of Cassazione decisions, all subjects | Complete for tax | Forbidden to reproduce, process or re-use with AI; no mass access (section 1) | Web search interface; no API; no open data | Verified. **Not usable** |
| 2 | Cassazione site, Massimario documents (annual tax rassegna, monthly civil rassegna) | Curated summaries (massime) with references to the decisions, written by the Ufficio del Massimario | Annual tax rassegna in five parts (general, direct, indirect, local taxes, procedure), per a secondary report on the 2020 edition; current years not located | General part: personal use only, reproduction with source allowed, no commercial use by third parties (section 1) | PDF, one file per period, a few hundred pages | Terms verified; list of current PDFs **not verified** |
| 3 | MEF, Giustizia tributaria, merit case-law database (`bancadatigiurisprudenza.giustiziatributaria.gov.it`) | Decisions of the first and second instance tax courts, native digital, pseudonymised | Merit level only, **not Cassazione**; extension to legitimacy judgments is described by the press as a plan | Page returned HTTP 403 to our fetch. An academic article in the Rivista di diritto tributario (2026) is reported, in an earlier note, to mention SPID access and a non-commercial licence: not re-read, the PDF text was not extractable | Web; about 430,000 decisions until 30/06/2024 per MEF as reported by the press | Terms **not verified** |
| 4 | Portale del Massimario Tributario Nazionale (`massimario.giustizia-tributaria.it`, Consiglio di Presidenza della Giustizia tributaria) | Massime of merit courts and yearly «rassegne» by topic (IRES, IVA, accertamento, riscossione, sanzioni...). Some entries cite Cassazione orders | Merit, with citations of Cassazione | Portal needs JavaScript, a PDF returned 404: terms **not read** | PDF per topic | Not verified |
| 5 | Corte costituzionale open data (`dati.cortecostituzionale.it`) | About 20,000 decisions since 1956, the massime, pending norms | Only constitutional rulings on tax law (a subset, to be selected by subject) | «rilasciati con licenza Creative Commons (CC BY SA 3.0) per il libero riuso» | XML, JSON, CSV; SPARQL endpoint | Verified |
| 6 | EUR-Lex (Court of Justice, tax and VAT case law) | EU legislation and case law | VAT, customs, state aid, free movement with tax effects, which Italian courts apply | «you can re-use the legal documents published in EUR-Lex for commercial or non-commercial purposes» (Decision 2011/833/EU); editorial content CC BY 4.0, metadata CC0. The page has no judgment-specific condition | Official publication office APIs and downloads | Verified |
| 7 | Normattiva (legislation) | Statutes and decrees, non-official versions | Tax statutes | «La riproduzione dei testi forniti nel formato elettronico è consentita purchè venga menzionata la fonte»; texts «al solo scopo informativo»; the only official text is the Gazzetta Ufficiale. The open-data site's licence **was not read** | Web; open-data site `dati.normattiva.it` | Notice verified; open-data licence not verified |
| 8 | OpenGA (administrative justice open data) | Statistics and datasets of TAR and Consiglio di Stato (appeals, measures, opinions) | Almost none for tax | Dataset pages sampled show CC BY 4.0; a site-wide statement was not found, so check each dataset | CSV | Sampled only |
| 9 | Agenzia delle Entrate, prassi (circolari, risoluzioni, risposte a interpello) | Administrative guidance, often citing Cassazione | Direct and indirect taxes | The site's legal notice could not be fetched (404). Known: the cadastral cartography moved to CC BY 4.0 in 2020, which says nothing about prassi | PDF and web | Terms **not verified** |
| 10 | Hugging Face datasets | No Cassazione tax dataset found. `ITA-CaseHold` is Apache-2.0 but is administrative-justice material from 2019-2022 and its card says the terms of the original datasets apply | None | See left | Parquet | Searched; nothing usable |
| 11 | Gazzetta Ufficiale | Official text of statutes | Tax statutes | The portal's notice was not found | Web | Not verified |

Commercial legal databases (DeJure, Italgiure's paid tiers, Leggi d'Italia) are out of scope: their licences forbid it and they are not open services.

## 3. Plan in three levels

**Level A, full ingest, because the licence allows it** (small, can start now):
- Corte costituzionale: the decisions and massime on tax subjects, from the open-data service. Because the licence is ShareAlike, the loaded index is kept on the install and is **never** shipped in the repository.
- EUR-Lex: Court of Justice decisions on VAT, customs and state aid, selected by the official subject classification, from the official APIs (not by crawling pages).
- Normattiva statutes, already part of the fiscal index.

**Level B, pointers and citations only, with the official link** (a record per decision, no copied text unless the source's terms allow it):
- Per decision: court, section, number, year, date, subject, a one-line indication of what the decision settles in our own words, and the official link where the person can read the full text. «In our own words» means a short original summary, not a copy of the Massimario's.
- Where it comes from: the Cassazione Massimario rassegne (a handful of PDFs per year, so no mass access and personal use matches the household install), the Massimario Tributario Nazionale and the MEF merit database **after** their terms are read, and the Agenzia delle Entrate prassi after its notice is read.
- The assistant then says: «the Cassazione has held X (Sez. 5, n. N/Y), see the official text here» and does not quote or reason over text it was not allowed to keep.

**Level C, on request, one decision at a time**:
- A tool takes the details (section, number, year) and returns the official link and, if level B has the record, the summary. It reads nothing from SentenzeWeb.
- A person's **own** judgments (decisions in disputes they are party to) are their documents: they go in Paperless like any letter and the assistant may read them.
- Open question for the owner's adviser: whether a person may give the assistant a decision they downloaded themselves from SentenzeWeb. The notice's wording («elaborazione ... anche con sistemi di Intelligenza Artificiale») suggests not. Until it is clarified the assistant will not offer it.

## 4. What this gives the fiscal assistant

- Statutes (Normattiva) plus prassi pointers plus constitutional and EU case law in full, plus a citation index of Cassazione's tax positions.
- It can say **what the Cassazione's position is** and **where to read it**, and it must say when it only has the citation.
- It cannot read a Cassazione sentence it was not given by its owner as a document of their own dispute.

## 5. Risks and limits

- A pointer index can be wrong or stale: each record carries the date it was read and the source link.
- ShareAlike (Corte costituzionale) and attribution duties travel with the loaded data: store the licence name and source per record.
- The Massimario rassegne are personal-use material under the general part of the notes. The project is open source and every install ingests its own copy: the repository ships only the fetch script and the schema, never the PDFs or the index.
- This is a reading of public notices, not a legal opinion. Before level B goes live for anyone other than the household, have an adviser read sections 1 and 2.

## 6. Order of work

1. Read the missing terms: MEF merit database, Massimario Tributario Nazionale, Agenzia delle Entrate notice, `dati.normattiva.it` (30 minutes, with a normal browser).
2. Level A for Corte costituzionale and EUR-Lex (about 2 agent-days with tests and the golden questions).
3. Level B schema and the Massimario rassegne index (about 2 agent-days).
4. The level C lookup tool (about 1 agent-day).

## 7. Asking for authorisation

The only route to full texts is the one the notes themselves leave open: ask. A short request to the Ufficio CED of the Corte di cassazione, from the owner as a private person, stating that the use is personal, non-commercial, for a household tax assistant on their own server, asking for (a) written authorisation to process the texts of tax decisions with AI for that personal use, and (b) the supported way to obtain them in volume. Without an answer in writing, nothing here changes. A second, shorter question to the Dipartimento della Giustizia tributaria: whether and when Cassazione decisions will join the open merit database and under which licence.

## Sources read

- Corte di cassazione, legal notes: https://www.cortedicassazione.it/it/note_legali.page
- Corte costituzionale, open data service: https://dati.cortecostituzionale.it and https://www.cortecostituzionale.it/contenuti/rapporti-cittadini/open-data
- EUR-Lex legal notice: https://eur-lex.europa.eu/content/legal-notice/legal-notice.html
- Normattiva, legal notice: https://www.normattiva.it/staticPage/legal
- OpenGA: https://openga.giustizia-amministrativa.it
- Secondary: Rivista di diritto tributario, 2026 article on judicial data (https://www.rivistadirittotributario.it/wp-content/uploads/2026/01/20260212_Didoni.pdf, text not extractable on the date of reading), the Giustizia tributaria pages on the merit database, and the Ufficio del Massimario's annual tax rassegna as described by trade press.

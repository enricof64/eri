## 916. Finance: statement import without a column mapping (2026-12-13, branch `fin-csv`)

The statement fallback of §904 (CSV, OFX, QIF) needed an explicit column mapping for every CSV, which made it unusable for a person with no developer at hand.
`importer.parse(..., mapping=None)` now **guesses the mapping from the header**; an explicit mapping still wins. Server only; nothing deployed.

### 916.1 Contract

- `guess_mapping(text)` looks for the header in the first 20 lines (exports often start with a preamble: `skip_lines`), accepts `;` `,` or tab, and recognises the usual
  header words in English, Italian, French, German and Spanish (exact word first, then a cell containing one; the operation date is preferred to the value date).
  It needs a date column and either one amount column or a debit and a credit column, and at least a description or a counterparty. Up to three description
  columns are joined. The decimal separator is read from the amount cells (`1.000,00` is comma, `1,000.00` is dot). Ambiguous dates are day first, as everywhere in the importer.
- Nothing recognised: the import is refused with «the columns of this CSV could not be recognised: give a column mapping», never guessed wrongly into the store.
  Movements keep their fingerprint, so importing the same guessed file twice counts nothing twice.

### 916.2 Tests and what is verified

`tests/test_native_importer.py` (+5): a French debit/credit export with decimal commas and a BOM, an English export with a preamble and a thousands comma, an Italian
export with two dates, an unreadable header refused while an explicit mapping still wins, and the same file imported twice through `import_statement`. All data invented.
**Not verified**: a real bank's export (headers differ; the guess fails closed). **Not done**: the HTTP endpoint and the upload screen (they need the approval card and a write path; §904).

## 435. ERI creates Word, Excel and PowerPoint files (2026-11-22, branch `feat/convert-office-out`)

ERI could only produce PDF (`convert_file`, §81). The person asks for «a spreadsheet of these expenses», «a Word letter», «a short deck»: the file must be a real .xlsx/.docx/.pptx, downloadable from the chat on the web and in the apps.

### 435.1 Why not `convert_file`
Its converter is Gotenberg (§81): the LibreOffice route reads docx/xlsx/pptx but only WRITES PDF, and nothing is installed in the brain-assist image. Extending it to other outputs would need a different LibreOffice front end and would give poor spreadsheets (a table pasted as HTML has no numbers, formulas or sheets). So office files are built natively; `convert_file` is unchanged (office → PDF still goes through Gotenberg).

### 435.2 The tool `create_office_file`
`create_office_file(format, title, markdown | sheets | slides)`, offered right after `artifact` (and `convert_file`) to the same chat clients, always (it needs no service), so the cached tool prefix is constant per client. The model passes the content ONCE; the file is built in memory (`assist/office/build.py`) and stored as a binary artifact (§81); the model gets one line («Artifact art_… v1 created (xlsx, «Title») … It has a Download button») and never reads the bytes back.
- `docx`: `markdown` — `#`..`####` headings, paragraphs, `-`/`1.` lists (two-space nesting), `**bold**`, `*italic*`, `` `code` ``, fenced code, `>` quote, pipe tables (header row bold), `---` page break. `title` is the document Title.
- `xlsx`: `sheets` = `[{name, rows: [[cell…]…], header?}]`. Row 1 is a bold, frozen header (unless `header:false`); cell = text, number, boolean, null, or a formula string starting `=` (stored as a formula, calculated when opened). Numbers are real numbers; text such as `+1` or `@x` stays text. Column widths fit the content. Sheet names are cleaned (31 characters, no `[]:*?/\`) and made unique.
- `pptx`: `slides` = `[{title, bullets?, table?, notes?}]` or `{title, subtitle}` for a title slide; 16:9, default theme, bullet levels from two-space `- ` indent or `{text, level}`, speaker notes.
Libraries: python-docx, openpyxl, python-pptx (MIT, already in `THIRD_PARTY_NOTICES.md` for mem0-ingest; same pins, now also in `brain-assist/requirements.lock` and `code-sandbox/requirements.lock`; adds lxml, et-xmlfile, XlsxWriter).

### 435.3 Safety
- **Own space only**: the artifact belongs to the conversation and owner of the turn (`ToolContext`); download is the existing `GET /v1/artifacts/{id}/download` (visibility rules of §18, always an attachment, CSP sandbox, `nosniff`). The tool takes no path and no URL: nothing is read from or written to the file system.
- **Untrusted content is data**: nothing is fetched, evaluated or opened. The one active thing a workbook can carry is a formula: formulas with external workbook links, `http(s):`/`file:` references, UNC paths, `|` (DDE) or the functions WEBSERVICE, FILTERXML, HYPERLINK, DDE, CALL, REGISTER, EXEC, RTD, IMPORT*, IMAGE are refused with an error. Control characters are stripped.
- **Caps** (env, see configuration): `OFFICE_MAX_CHARS` 200000, `OFFICE_MAX_SHEETS` 20, `OFFICE_MAX_CELLS` 100000, `OFFICE_MAX_SLIDES` 60, 30 bullets and 30 table rows per slide, 500 rows per docx table, output ≤ `ARTIFACT_MAX_FILE_BYTES` (20 MB), 50 artifacts per conversation. The build runs in a worker thread with a 30 s timeout.
- **Errors say what, why, what to do** (`NOT created: …`): e.g. «the formula reaches outside the workbook (external link, web or DDE function): use only formulas over this workbook's own cells».
- The loop guard (§81) stops a third identical call and answers in the person's language (`loop_hint_office`).

### 435.4 Clients and agents
New artifact types `docx`, `xlsx`, `pptx` (`spec.FILE_TYPES`, MIME `application/vnd.openxmlformats-officedocument.*`, `GET /v1/artifacts/{id}` → `binary:true`, `content` = a one-line summary in the person's language `user_texts.office_summary`). The server-rendered card (`render.py`) shows a coloured DOCX/XLSX/PPTX icon with size and sheets/slides count. Web: type list, icon, label (`tab.chat.artifacts.type.docx|xlsx|pptx`, en/it) and download as for PDF. Android/iOS: the types are carried as wire strings and `binary:true` makes the Download button work; the type label falls back to the generic «Artifact» until the enum gains the three values (not done here: Kotlin was not compiled in this change).
Agents: `create_office_file` is in `ALWAYS` (like `convert_file`), in `SPACE_TOOLS`, and blocked for a consulted agent (`CONSULT_BLOCKED`); an agent's `tools` list may name it. NO_EFFECT in the undo log and `natural` for idempotency: it only creates an artifact of the conversation.

### 435.5 Tests
`brain-assist/tests/test_office_files.py`: golden checks that re-open each produced file with python-docx / openpyxl / python-pptx (styles, lists, table, bold, formulas, data types, sheet-name cleaning, slides, notes, table), refused formulas, caps, precise errors, control characters, and the chat path (offered after `artifact`, download with the right MIME and file name, another user refused, invalid spec error). `test_artifacts.py` (`ALWAYS`), `test_idempotency_declarations.py`.

### 435.6 Not verified
Opening the files in real Word/Excel/PowerPoint/LibreOffice (only python re-opening them); the Kotlin enum and iOS label; the production image build with the new wheels (lock generated with `scripts/lock-requirements.sh`, installs with `--require-hashes`).

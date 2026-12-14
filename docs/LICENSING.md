# Licensing in practice

ERI is licensed under the **Mozilla Public License 2.0** ([`LICENSE`](../LICENSE), holder named in
[`NOTICE`](../NOTICE)). This page says what that means for people who use, host, modify or contribute to
ERI. It is a plain-language guide, **not legal advice**; the licence text is what binds. The reasoning
and the audit behind it are in [`legal/licensing-notes.md`](legal/licensing-notes.md) and
[ADR 0011](adr/0011-mpl-2-no-dco-no-cla.md).

## The idea: copyleft per file

MPL-2.0 is a **file-level** copyleft. The unit is the *file* (the "Covered Software"), not the whole
program:

- If you **distribute** a file of ERI, or a file derived from one, in any form (source, an image, an app),
  that file stays under MPL-2.0 and you must make **its source** available to the people you gave it to.
- Files you **add** are yours. They may be under any licence you like (including proprietary), as long as
  you do not misrepresent what the MPL files are. Together they form a "Larger Work".
- **Running** ERI, modified or not, for yourself, your family, your company or as a hosted service does
  not oblige you to publish anything. There is no network clause: publishing is triggered by
  *distributing*, not by letting people connect.

## If you use or host ERI

- Run it as is, configure it, plug your own connectors in: nothing to do.
- Keep the licence text and the notices ([`NOTICE`](../NOTICE), [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md))
  when you pass copies on.
- A modified copy that you give to others (a fork, a package, an image, an app) must carry the modified MPL
  files' source with it, or a way to get it.

## If you contribute

- There is **nothing to sign**: no sign-off line, no CLA. By submitting a change you offer it under the
  licence of the files it touches (**inbound = outbound**, MPL-2.0 section 2), and you keep your copyright.
- **A file you modify stays MPL-2.0.** You cannot move a modified file to another licence.
- **A new file may carry another licence**, if it is compatible with distribution next to MPL-2.0 code
  (permissive licences such as MIT, BSD, Apache-2.0, or MPL-2.0 itself) and says so with an SPDX line
  (`SPDX-License-Identifier: <id>`). Default: `MPL-2.0`. Do not add GPL/AGPL or source-available code
  without asking first (see below), and add third-party code with its own notice in
  [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
- **Every first-party source file starts with the SPDX line** (`// SPDX-License-Identifier: MPL-2.0` or
  `# ...` in the file's comment syntax). `python3 scripts/spdx-headers.py --fix` adds it;
  `python3 scripts/spdx-headers.py --changed` checks only the files your branch touches (it runs in
  `scripts/precheck.sh` and in the `checks` workflow). The check does not need the full MPL boilerplate
  header: the SPDX line plus [`LICENSE`](../LICENSE) are enough.
- Only submit what you wrote or may submit under MPL-2.0. If an AI tool helped, you still answer for it.
- Commit and PR text stays subject to the hygiene rules in [`CONTRIBUTING.md`](../CONTRIBUTING.md) and the
  privacy rules (no personal data).

## Third-party code and other licences

Third-party code, fonts and data keep their own licences (listed in
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)); the SPDX tool leaves files with their own notice
alone. MPL-2.0 can be combined with GPL-2.0+, LGPL and AGPL code in a Larger Work (section 3.3), which is why
the two GPL-3.0 images (`wa-bridge`, `vdirsyncer`) are possible; those images are GPL-3.0 as a whole.
Licences that cannot ship next to MPL code in a distribution (proprietary, non-commercial, "source-available"
such as SSPL, BUSL, Elastic, PolyForm) are caught by `.github/scripts/licence-check.py`.

## Earlier versions

Releases published under MIT or AGPL-3.0-only stay available under that licence to whoever obtained them
(texts: [`LICENSES/MIT-pre-agpl.txt`](../LICENSES/MIT-pre-agpl.txt) and, in the git history, the AGPL
`LICENSE`).

## What this is not

- Not a trademark licence: the names "ERI", "Brain", "Chat" and the logos are not granted by the MPL
  (section 2.3).
- Not a patent shield beyond MPL section 2.1 (each contributor grants a patent licence for their own
  contribution).
- Not relicensable by one person: moving the files to another licence later needs every contributor's consent.

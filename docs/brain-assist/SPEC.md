# Brain Assist — contract between the apps and the server

This is the **source of truth** for whoever works on the server (`brain-assist/`)
and on the clients (`apps/`, `eri-brain-dashboard/`): if one side needs to change
the contract, it changes it here, in the same commit, and says so. Where the
product guidelines and this contract diverge, this contract wins.

## How it is organised

The SPEC is **one file per numbered section** in [`spec/`](spec/), named
`NNNN-slug.md` (zero-padded number, `NNNNb-` for a «-bis» section). The `§`
numbers are stable and never reused: `SPEC §180`, `§54.5` or «see §0» all
resolve to the file `spec/0180-*.md` (`spec/0054-*.md`, `spec/0000-*.md`).
Find one with `python3 scripts/spec-sections.py --find 180`. Sub-sections
(`### 54.5`) live inside their section's file. Sections are in no particular
topical order; the folder listing on GitHub, sorted by number, is the table of
contents, and `python3 scripts/spec-sections.py --index` writes a readable one
to `spec/INDEX.md` (generated, git-ignored, never committed).

A superseded decision stays where it is, with a note «Superseded by §X».

## Adding a section

```
python3 scripts/spec-new.py "short-slug"      # next free number, file from a template
$EDITOR docs/brain-assist/spec/NNNN-short-slug.md
python3 scripts/spec-sections.py              # the CI check, locally
```

Never edit this file or any index to add a section: two PRs that each add a
new file never conflict. If two PRs picked the same number, CI reports a
**duplicate number**; the later one renumbers with
`python3 scripts/spec-renumber.py <number>` (it renames the file, fixes the
heading and the references added by your branch).

A branch that was started before the split and appended a section to the old
monolithic file: `python3 scripts/spec-rescue.py` (see CONTRIBUTING.md).

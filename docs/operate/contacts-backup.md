# A copy of your contacts that any app can read (operator runbook)

Whatever happens to the server, a person should be able to get **all their contacts back** into any phone or computer. This page
describes the nightly copy that makes that possible, and how to use it. Names and paths below are invented.

## What is saved

One folder per person, `contacts-backup/<person>/`, with these files:

| File | What it is |
|---|---|
| `contacts-<person>-<YYYY-MM-DD>.vcf` | every contact in **one** standard vCard 4.0 file |
| `contacts-<person>-<YYYY-MM-DD>.csv` | the same facts as a spreadsheet (UTF-8, comma separated, one row per contact) |
| `contacts-<person>-latest.vcf` / `.csv` | the newest copy under a name that never changes |

In each contact: names and nickname, organisation and title, phones, emails, addresses, birthday and anniversary, web addresses,
categories, the note on the card, the **confirmed** notes ERI keeps about the person, and the relations (as `RELATED`, by name).

Left out on purpose: every image (no photo bytes, no photo links), every vendor or ERI extension property, lists of people (groups),
and any note that is sensitive or still waiting for your review. A contact without any name is skipped; the answer says how many.

## How it is made

- The job `contacts-backup` of the assistant runs at night. For each person in `CONTACTS_BACKUP_USERS` (default: the primary person)
  it reads the address book through `GET /v1/crm/export` and writes the files.
- Files are written **atomically** (a temporary file in the same folder, then renamed): a crash leaves the previous copy whole.
  Files are `0600`, folders `0700`.
- The last **14** dated copies are kept (`CONTACTS_BACKUP_KEEP`); older ones are removed. The `latest` files are always replaced.
- A copy is **never replaced by an empty one**, nor by one that has lost more than half of the contacts of the previous copy: the job
  reports an error instead, so a fault is seen, not rotated in.
- Where: `CONTACTS_BACKUP_DIR`, default `/data/contacts-backup` inside the assistant's data folder. That folder is part of the
  application data the host's backups already copy (local and remote), so the files travel with them: no extra include line is needed
  when the host backs up the whole application-data tree. If your backup lists folders one by one, add this one.

## Switching it on

1. Contacts must be served by the native contacts service (`CRM_BACKEND=pim`); the export is not available on the old backend.
2. Add the person list to the assistant's environment if it is more than the primary person: `CONTACTS_BACKUP_USERS=nova,luna`.
3. Add one line to the host's cron (the same wrapper as the other assistant jobs), for example at 03:30 every night:

   ```
   30 3 * * * bash /path/to/brain-assist/cron-job.sh contacts-backup >/dev/null 2>&1
   ```

   Run it once by hand and look at the answer (`status: ok`, a count per person), or ask for a dry run, which counts and writes
   nothing: `POST /v1/internal/jobs/contacts-backup` with `{"dry_run": true}`.

## Download it from the contacts page

On the contacts page, **Export all contacts** offers the vCard and the CSV straight to your browser, built at that moment (the same
files, no server folder involved).

## Getting your contacts back (restore)

The `.vcf` file is the standard format every contacts app reads. Nothing needs ERI to be running.

- **Android phone**: open the Contacts app, Settings, **Import**, choose the `.vcf` file (or open the file from the Files app and pick
  Contacts). Choose which account the contacts go to.
- **iPhone**: send the `.vcf` to yourself (mail or a file share) and open it; tap **Add all contacts**. Or import it on a Mac in the
  Contacts app with File, **Import**, then let the cloud account sync it to the phone.
- **Mac**: Contacts app, File, **Import**, pick the file.
- **Windows or any webmail address book**: use its **Import contacts** function and the `.vcf` file (the CSV also works where the
  vCard does not).

- **Back into ERI**: the contacts page has **Import vCard** (preview first, nothing written until you confirm); see
  [bringing your contacts into ERI](../guide/importing-contacts.md).

The CSV is meant for a spreadsheet or an import wizard that asks for columns; if you open it in a spreadsheet, check the first column
before you save it back.

## Checking that it works

- The newest `contacts-<person>-latest.vcf` should have as many `BEGIN:VCARD` lines as you have contacts (the job's answer says the same).
- Once in a while, open one `.vcf` in a text editor and import it into a scratch address book: a backup you never tried to restore is a
  hope, not a backup.

## What the file does not replace

It holds the address book, not the whole of ERI's memory of people (interactions, commitments, photo links, sensitive notes). Those are
in the database dumps and the folder backups the host already makes.

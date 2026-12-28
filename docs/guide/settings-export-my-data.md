# Settings: export my data

Where: web dashboard, **Settings, Memory** (below the retention card), block **Export my data**.

Press **Download my data**. ERI prepares one ZIP of JSON Lines files with what it holds about you: profile, memories, journal,
coding sessions, notes, indexed documents, chats, calls, messages and settings. A `MANIFEST.json` lists what was included and any
part that could not be read (the file is still delivered, with the gap stated). Passwords, tokens and keys are left out, and so are
the original files in connected services: export those from the service itself.

Rules:

- It exports **your own** data only, and only when you are signed in through the normal sign-in. On the local network address
  and while an administrator is acting as someone else, the server refuses and the page says to sign in as yourself.
- Every export is recorded (who, when, which parts, never the content).
- The file is for you: keep it private.
- An administrator exporting for someone else uses `GET /v1/admin/export/user/<id>` (see `docs/operate/`); it is not on this page.

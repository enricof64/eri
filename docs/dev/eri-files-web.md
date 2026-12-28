# ERI Files in the web dashboard

`files.html` is the web page of ERI Files (`eri-brain-dashboard/js/files/*`). It talks to the Files server only through the
authenticated `/files-api/` prefix of the dashboard's nginx (identity port, no cross-origin, no bearer from the browser): every
route named below is reachable through it already, so none of these screens needs an `nginx.conf` change. The short address
`/files` redirects to the page.

## Menu entry

The dashboard menu has a "File" section (knowledge group, after "Documents"; on a phone it is in the "More" sheet). The page takes
over the whole window and has no shell, so the section does not mount it: it asks `GET /files-api/v1/files/spaces`, lists the
space names and links to `files.html` (opens in a new tab). It never redirects, because the shell remembers the last section
(`sb-tab`) and a redirect would bounce the person on every later visit. States: ready, no space, not allowed (401/403), not
available (no Files server). Code: `js/tabs/files.js` (DOM), `js/tabs/files-entry-model.js` (pure, tested).

The universal search palette (⌘K) has no list of destinations: it maps the layers of `POST /v1/ask` to sections, and files are
not an `ask` layer, so there is no palette entry to add.

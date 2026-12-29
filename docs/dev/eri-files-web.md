# ERI Files in the web dashboard

`files.html` is the web page of ERI Files (`eri-brain-dashboard/js/files/*`). It talks to the Files server only through the
authenticated `/files-api/` prefix of the dashboard's nginx (identity port, no cross-origin, no bearer from the browser): every
route named below is reachable through it already, so none of these screens needs an `nginx.conf` change. The short address
`/files` redirects to the page.

## Wiring it up (operator)

1. A private Docker network (`internal: true`, explicit /24) shared ONLY by the Files server and the dashboard; fixed address for the server.
2. Files server: `ERI_FILES_INTERNAL_LISTEN=<its address on that network>:8796`, `ERI_FILES_IDENTITY_MAP_FILE` (read-only mount of
   `{"person@example.org":"scope"}`: the e-mails the sign-in proxy puts in `X-Forwarded-Email`, keys compared in lower case),
   `ERI_FILES_IDENTITY_SHARED_SCOPES=family`, and the optional `ERI_FILES_INTERNAL_SECRET_FILE` / `ERI_FILES_INTERNAL_PEERS`.
3. Dashboard: join the same network; `FILES_PROXY_SECRET` (same value as the secret); `OFFICE_EDITOR_ORIGIN` for editing.
4. Who sees what: a person gets their own scope plus the shared scopes, nothing else. A space of another scope is not listed and answers 404.
   An e-mail that is not in the map is a 401. The identity never carries admin rights.

## Menu entry

The dashboard menu has a "File" section (knowledge group, after "Documents"; on a phone it is in the "More" sheet). The page takes
over the whole window and has no shell, so the section does not mount it: it asks `GET /files-api/v1/files/spaces`, lists the
space names and links to `files.html` (opens in a new tab). It never redirects, because the shell remembers the last section
(`sb-tab`) and a redirect would bounce the person on every later visit. States: ready, no space, not allowed (401/403), not
available (no Files server). Code: `js/tabs/files.js` (DOM), `js/tabs/files-entry-model.js` (pure, tested).

The universal search palette (⌘K) has no list of destinations: it maps the layers of `POST /v1/ask` to sections, and files are
not an `ask` layer, so there is no palette entry to add.

# ERI Files in the web dashboard: admin

Part of [eri-files-web.md](eri-files-web.md). The routes are reached through the authenticated `/files-api/` prefix: no `nginx.conf` change.

The "Admin" section is listed only where `GET /v1/files/stats` answers 200 (it is 403 for everybody but the administrator of the Files
server). It has three blocks:

* **Server**: the counters and the job table of that route, read only.
* **Anomalies** of the open space: `GET /v1/files/{space}/anomalies`, newest first; "Accept as it is" (`POST .../anomalies/{id}/accept`)
  is offered where the person can write: the file stays as it is now and the old content stays as a version.
* **Public links: settings**: `GET|PATCH|DELETE /v1/share-links/settings`. The form shows what runs now with the server's default beside
  each value; only the fields that changed are sent, a stored value can be given back one by one ("Use default", a `null` in the patch) or all
  at once. The page checks the ceilings the server reports before sending. The virus scan can only be switched ON here (the server refuses the
  other way). Public links off on the server is a state ("not switched on"), not an error.

"Read again" (`POST /v1/files/{space}/docs/{uid}/reprocess`, 202) is a button on the documents of the Archive and Review lists, offered where
the person can write. Code: `js/files/admin-model.js` (pure, tested), `js/files/admin.js`; tests in `tests/files-admin.test.mjs`.

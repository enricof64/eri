# ERI Files in the web dashboard: held links and access report

Part of [eri-files-web.md](eri-files-web.md). The routes are reached through the authenticated `/files-api/` prefix: no `nginx.conf` change.

In the "Public links" section a link somebody reported through the public page shows "On hold" with the date. Nobody can open it until its
owner (or a manager of the space, or the administrator) releases it: "Release" asks first, then `POST /v1/share-links/{id}/release`
(409 `not_active` when the link is over). Every link has an "Access" button: `GET /v1/share-links/{id}/report` (visits, zip downloads, wrong
passwords, the 200 most recent events with the network prefix of the visitor, and what was done to the link). The public page writes that
log, so the dialog says it helps but is not proof. Code: `isHeld`, `readReport` in `js/files/share-model.js`; tests in
`tests/files-held-links.test.mjs`.

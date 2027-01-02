# ERI Files in the web dashboard: versions

Part of [eri-files-web.md](eri-files-web.md). The routes are reached through the authenticated `/files-api/` prefix: no `nginx.conf` change.

Browse has a "Versions" button for the selected file. The dialog (`js/files/versions.js`, pure part `versions-model.js`) lists what
`GET /v1/files/{space}/items/{uid}/versions` returns, newest first (revision, date in UTC, size). A person who can write in the space
also gets "Restore": it asks first, says that the current content stays as a version, then `POST /v1/files/{space}/versions/{id}/restore`
and the folder list is read again. A reader sees the list without the button (the server answers 403 to a restore anyway). The server can now stream an old version
(`GET /v1/files/{space}/versions/{vid}/content`, with `Range`); the dialog does not offer a download yet.

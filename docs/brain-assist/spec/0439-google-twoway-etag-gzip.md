## 439. Google two-way: the ETag of a re-read event keeps its `-gzip` suffix (2026-11-23, branch `fix/google-etag-gzip`)

First live run of §317 (the first person to switch a calendar to Two-way): 101 of 102 events were skipped with `dav.conflict`
on every run, so nothing was written to Nextcloud. Cause: the Nextcloud front (Apache, mod_deflate) answers a GET with the ETag
suffixed `-gzip`, while PROPFIND and `If-Match` use the bare value. The planner prefers the ETag of the re-read object (§317.4),
so the conditional PUT carried a value the server did not know and answered 412.

`Dav.get` now returns the bare ETag (quotes and the `-gzip` / `-br` / `-deflate` suffix removed, `google_dav._etag`).
Nothing else changes: writes to Google are untouched, and the dry-run preview and approval of §317 stay as they are.
Test: `mem0-api/tests/test_google_dav_etag.py`.

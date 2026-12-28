# ERI Files over WebDAV: what a phone editor app needs

Companion of [eri-files.md](eri-files.md). The WebDAV bridge (`/dav/<space>/...`, and the Nextcloud-shaped
`/remote.php/dav/files/<alias>/...`) is what generic file and editor apps talk to. This page records what was
checked, on invented files, against a throwaway server and a real Android editor app on an emulator.

## What works (tests: `rust/bins/eri-files-server/tests/dav_editors.rs`)

| Need | Behaviour |
|---|---|
| Sign in | `Basic`, any user name, a device token (`erif_...`) as the password. No credentials: `401` with `WWW-Authenticate: Basic`. A wrong password: `401`. |
| Change detection | every file has a strong `ETag`; `PUT` returns the new one |
| Conflict | `If-Match` with a stale ETag: `412`, nothing written. `If-None-Match: *` on an existing name: `412`. A weak ETag never matches `If-Match` (RFC 7232, strong comparison) |
| History | every `PUT` that replaces content keeps the previous content as a version |
| Locks | `OPTIONS` advertises class 2; `LOCK` / refresh / `UNLOCK` with the `If` header; a write without the token while locked: `423`. Locks live in memory, are capped (10000 total, 500 per person) and last at most 10 minutes (exclusive) |
| Reading | `Range` (`206`, `Content-Range`), `HEAD`, `Accept-Ranges: bytes` |
| Listing | `PROPFIND` depth 0 and 1: `getetag`, `getcontentlength`, `getlastmodified`, `getcontenttype`, `resourcetype`, `supportedlock`. `Depth: infinity` is refused (`403`) |
| Space left | `quota-used-bytes` and, when the space has a quota, `quota-available-bytes` (new in this change) |

## What a real editor app does (checked with an Android editor app, generic WebDAV connector)

The app was pointed at `http://<host>/dav/<space>/` with a device token as the password.

1. `PROPFIND` depth 0, then depth 1 to list. It also probes `GET <folder>/api/2.0/settings/version/build`
   (a portal API it expects from its own cloud): the `401`/`404` answer is harmless.
2. Open a file: `GET`. The document opens in the app; edits are made on the local copy.
3. Close and confirm "save changes": a single `PUT` with the whole file. **No `If-Match`, no `LOCK`.**

Consequence: such an app is last-writer-wins. If two people edit the same file, the later save replaces the
earlier one. Nothing is lost for good, because the replaced content stays as a version, but the server cannot
refuse the write. Editors that use `LOCK` or `If-Match` (or the WOPI route) do get conflict protection.

The app refused plain `http://` for the ERI Files app itself (it signs in over `https` only); a WebDAV connection
from the editor app over plain `http` worked on a test network. Use `https` for anything real.

## Not done on purpose

* `X-OC-Mtime` (Nextcloud clients keeping the file's own modification time) is ignored: the stored time is the
  server's. A Nextcloud-style sync client needs it; an editor app does not.
* `oc:` / `nc:` properties (`fileid`, `permissions`, `size`) are not served on the native root.
* A refresh of a lock cannot ask for more than 10 minutes (an upper bound of the vendored WebDAV engine).

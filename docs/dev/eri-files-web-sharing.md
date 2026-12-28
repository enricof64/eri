# ERI Files in the web dashboard: sharing with people

Part of [eri-files-web.md](eri-files-web.md). Routes below are reached through the authenticated `/files-api/` prefix: no `nginx.conf` change.

The "Shared" section of `files.html` (always listed; folder sharing being off is shown as a state, not an error) has five blocks, each one
call to the Files server:

| Block | Route | What the person can do |
|---|---|---|
| Waiting for your answer | `GET /v1/files/invitations` (`received`) | accept or decline (`POST .../invitations/{id}/accept`, `.../decline`) |
| Shared with you | `GET /v1/files/shared` (`with_me`) | open the space or the folder in Browse (a person who holds only folders starts at that folder) |
| Shared by you | `GET /v1/files/shared` (`by_me`) | open "Who has it" for that space or folder |
| Offers you sent | `GET /v1/files/invitations` (`sent`) | withdraw a pending one (`DELETE .../invitations/{id}`) |
| Your devices | `GET`, `POST /v1/files/devices`, `DELETE .../devices/{id}` | create (name, scope, read only) and revoke |

`GET /v1/files/shared` answers 404 while `ERI_FILES_FOLDER_SHARING` is off; the offers and the devices do not depend on it, so the section
still works for space offers and devices. A new device's key is shown once, in its dialog, and is never stored in the browser; the dialog
removes it from the page when it closes. A session that may not create devices (it needs a step-up) is told so.

Browse has a "Share with people" button for the owner of the space: the selected folder, else the open folder, else the whole space.
The dialog lists who has it directly (change the role, remove) and, for a folder, who has it through a parent (read only, with where it
comes from). A person is added with an offer (they answer) or with "Give access now" (the direct members routes: for a group such as a
household, which cannot answer). A folder takes `read`, `write` or `admin`; a space takes `read` or `write`. The server decides who may
(the owner of the space or an admin of the folder) and answers 404 to a folder it does not show; the page maps each status to its own
words and never prints the server's text.

Code: `js/files/sharing-model.js` (pure, tested), `js/files/sharing.js` (DOM); tests in `tests/files-sharing.test.mjs`.
Not on this screen: a folder admin who is not the owner of the space does not get the "Share with people" button (the page only offers it
where it knows the person manages the space); the server would accept them.

## One file

The same dialog works on a single file: the selected file in Browse gets "Share with people" too. The server grants and offers on a file
exactly as on a folder (`.../items/{uid}/members`, `.../invitations` with `item`), but a file takes `read` or `write`, never `admin`, so
the role list has no "can manage" for it and the page refuses it before sending. A person who was given one file sees it in "Shared with
you" as a file, with a download link (the same-origin content route) instead of "Open", because there is no folder to open. In "Shared by
you" it appears with its people like any other share. Tests: `tests/files-file-grant.test.mjs`.

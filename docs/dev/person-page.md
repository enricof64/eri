# The person page (apps)

The contacts of a person live in the address book of their phone (synced with the server by CardDAV): the apps do not
build a second address book. The **person page** shows what the phone cannot: summary, family tree and proposals,
timeline, commitments, a year of contact (heatmap), photos together, possible duplicates with a merge preview, and the
"this is me" mark. Names and numbers are edited in the phone's own contact editor; the page has a button that hands over to it.

## Where it is

| Piece | Where |
|---|---|
| Door on the server | `brain-assist/assist/people_page.py`: `/v1/app/people/...`, an allowlist towards eri-brain-api (`/v1/people/{id}/card|summary|photos`, the `/v1/pim` pass-through, `PIM_API=on`). Person's own scope only; a part the server has off answers 404 `people_page.unavailable`. |
| Client | `core:network` `PeopleApi` (a path and a body in, JSON out) |
| Pure model, controller, screens | `core:phone`, package `people` (Compose Multiplatform, so iOS gets it): `PersonPageModel`, `PeopleDirectory`, `PersonPageController`, `PersonPageScreen` |
| ERI Phone | a button on the contact sheet (not on a locked phone, not about oneself) |
| ERI Brain | the Contatti detail has the same button; `brain://person/<id>` opens the page |
| iOS | the page is common code; the hand-over to `CNContactViewController` is `IosContactEditor` (unverified) |

## Rules

- **Nothing writes by itself.** A proposal is confirmed, a summary pinned, "this is me" set and a merge made by one tap each; a
  merge always previews first (`confirm` false) and needs a second tap; it cannot be undone.
- **Each part loads alone.** A part the server has off (404, or 403 in a work space) disappears; the others stay.
- **Locked phone: nothing private** is loaded or drawn (the rule of `lock-screen-assist.md`). The card is kept for offline
  only in the encrypted secret storage, per profile.
- The card header is drawn from `PersonCards` (the call screen's rule), so the page and the call screen cannot disagree.
- Duplicates are computed on the phone from the contacts list and the number index (the same reasons and order as the web page).
- Photos together are counts and dates only (references, never the photos themselves).

Fictional people only in tests and docs.

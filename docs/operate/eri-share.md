[Index](README.md)

# ERI Share: operator overview

What a person sees is in the [user guide](../guide/eri-share.md). This page is the short map for the person who runs the server;
the details are in the pages it links. Hosts are invented (`share.example`).

## The four parts

| Part | Job | Page |
|---|---|---|
| ERI Files server | makes the snapshot, scans it, keeps the list, applies the limits | [share-gateway.md](share-gateway.md), section 2 |
| `eri-share` gateway | the only public piece: password page, download, ZIP, report link. No credential of any other service | [share-gateway.md](share-gateway.md) |
| Attachment gate | the virus scan of every file | [share-gateway.md](share-gateway.md), section 2.1 |
| Assistant tools | `share_stage`, `share_create`, `share_list`, `share_revoke`, with `SHARE_PROVIDER=eri` | [share-links.md](share-links.md) |

Off until you set `ERI_FILES_PUBLIC_LINKS=1` on the Files server and run the gateway.

## Settings you decide (all on the Files server)

| Question | Setting | Default |
|---|---|---|
| Longest life of a link, in days (1 to 90, can only be lowered) | `ERI_FILES_SHARE_MAX_LIFE_DAYS` | 90; a link lasts 7 unless asked |
| Largest snapshot, links per person, bytes per person | `ERI_FILES_SHARE_MAX_MB`, `_MAX_ACTIVE`, `_QUOTA_MB` | no limit (`0`) |
| Different limits for one person | `ERI_FILES_SHARE_PERSON_LIMITS` | none |
| Links one person may create in an hour | `ERI_FILES_SHARE_RATE_PER_HOUR` | 120 |
| Scan | `ERI_FILES_SHARE_SCAN` | on, fails closed |
| A file the scanner cannot take | `ERI_FILES_SHARE_SCAN_OVER_LIMIT` | `allow_unscanned` (marked), or `block` |
| Tell the creator about an extension or a report | `ERI_FILES_SHARE_NOTIFY_URL`, `_TOKEN` | off |

Limits are policy, off by default; the scan and the free-space floor are not policy.

## Abuse and holds

Set `ERI_SHARE_CONTACT` to a real address and put something behind it: [share-abuse.md](share-abuse.md). A report on a link page
holds the link at once (10 reports an hour per visitor address); the owner, a manager of the space or the administrator releases
or revokes it. Details: [share-gateway.md](share-gateway.md), section 10.

## Checks after a change

1. Make a link to a small file with a password; open it in a private window; download.
2. Report it from the page: the page shows the neutral notice, the owner is notified, release it, it opens again.
3. Revoke it and reload: the page answers as for an unknown link.
4. Stop the scanner: creating a link must fail with a clear message, not publish.

## Roll back

Unset `ERI_FILES_PUBLIC_LINKS`: the routes answer 404. Stop `eri-share`: links open nowhere. Existing snapshots are not deleted
until they expire or are revoked. Update the gateway before the Files server when upgrading
([share-gateway.md](share-gateway.md), section 2.1).

## 836. Where the native wiki lives (2026-12-02, branch `wiki-placement`)

Owner decision after §806 shipped: the native wiki had been mounted inside Notes on the web. It belongs where the old Wiki was.

| Surface | Wiki | Notes |
|---|---|---|
| Web dashboard | **Knowledge → Wiki** (`js/tabs/wiki.js`, the §806 view). ERI Note on the web is notes only | Note tab |
| ERI Note (phone) | Wiki section inside the app (unchanged: the rule is «Note app = notes + wiki») | yes |
| ERI Brain (Android) | **Wiki** section in Knowledge, where the old one was: the native module (`WikiSection`); the SiYuan view stays as the fallback when the server has the native wiki off | n/a |
| ERI Brain (iOS) | Not changed: its shell still hosts the SiYuan view; the native host for iOS Brain is a follow-up (needs a Mac to verify) | n/a |

- Addresses: `#wp/<page>` (native) and `#wiki/<id>` (SiYuan) both open the Wiki section; the old Notes-wiki address keeps working because it is the same `#wp` hash.
- SiYuan is a legacy source: the Wiki tab asks `GET /v1/siyuan/status` (owner only, always 200, cached 30 s, 2 s probe) and offers «SiYuan (legacy)» as a second tab only when it is configured and answering. Nothing SiYuan is requested otherwise, so a stopped SiYuan no longer produces 502s from the dashboard.
- Documents tab: a source whose connector does not feed it any more is labelled («not updated for N days», «source not connected»). UI only: nothing is deleted; `DELETE /v1/source` stays service-only.
- The `wiki` RAG source: `WikiService._rag_push` posts every created/edited/moved page to eri-rag-api `/v1/ingest` as source `wiki` (scope = the person for `personal:`, the group for `shared:`; Work-space wikis are not pushed); the nightly `scan_all(resync=True)` (03:00) pushes everything again, and external edits are picked up by the 5-minute scan. `WIKI_RAG=0` turns it off.

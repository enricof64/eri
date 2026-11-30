## 782. QuERI offline mode and an advisor on the person's own API model (2026-11-30, branch `queri-offline`)

Part (d) of QuERI without the ERI server (model sources: §776, keys: §777, local doctor: §780). With the server off, behind a VPN that is not up, or simply not wanted, `eri` must start at once, say nothing alarming, and still do its job; the Brain stays what the standing decision says: optional, there when there is a network and a login, absent without a trace otherwise («CLI oriented to the work, Brain optional if there is a network, personal off»).

### 782.1 Contract

- **No waiting for a server that is not needed.** With another source ready (a local model, an endpoint of the person's in `models.json`, a provider key), the start-up model list of the server is asked with a 1.5 s timeout instead of 5 s. `--offline`, `PI_OFFLINE=1` or `ERI_OFFLINE=1` ask the server nothing at all.
- **A server that does not answer switches off everything that talks to it in this run**: the Brain (no probe, no «brain offline» retries), the session mirror, remote control and the update notice. Nothing is queued and nothing prints an error for them; the next start tries again. An offline run chosen on purpose (`ERI_OFFLINE=1`) prints no «unreachable» warning either.
- **`eri doctor` / `/doctor`**: «not connected to ERI» is information, not a failure, when a local model, an endpoint or a provider key is set up (it was so only for a local model).
- **Advisor.** OFF by default and never called on its own, as in §480. What changes is that it no longer needs the server:
  - with no API model from a server, `pi-advisor` is still loaded (its tool stays inactive while it is off), so `/advisor on PROVIDER/MODEL` sets up the person's own model, e.g. a Claude Sonnet through their Anthropic key (`eri key set anthropic`, §777);
  - an `advisor.json` naming a provider other than the ERI server is kept exactly as written, server or no server, when that provider has a key here (variable, `auth.json`, keychain entry). Without the key it is treated as before: repaired when a server offers models, otherwise the explaining stub of `/advisor`;
  - the paid-consultation consent is unchanged: the first consultation of a session asks once («every consultation is paid, the context leaves this computer»); a headless run with the file on is the consent.
  - `ERI_NO_ADVISOR=1` still turns it all off.

### 782.2 Not done on purpose

- No offline queue of Brain writes or sync uploads: a run without the server simply has no Brain.
- The first-start model choice when the saved model is a server one and the server is down is §776 (`chooseStart`), not repeated here.
- No new advisor command: `/advisor` is `pi-advisor`'s own.

### 782.3 Tests and what is verified

Unit and run-level tests with no network (`cli/test/offline.test.ts`, `core/test/advisor.test.ts`): the other-source detection (local, endpoint, variable, `auth.json`, keychain command), the three offline switches, `ERI_OFFLINE=1` asks the server nothing, the advisor loaded with no server and left OFF, an advisor choice on the person's key kept byte for byte, a choice without a key repaired or stubbed, `ERI_NO_ADVISOR`, `eri doctor` exit 0 with a key and no server. Not verified: a real Sonnet consultation through the person's Anthropic key (the consultation path is pi-advisor's, unchanged and covered by §480's end-to-end test); the Brain/mirror/remote switches inside a live TUI session (they are options handed to the extension, covered by their own tests).

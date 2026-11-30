# Driving a running `eri` session from the phone (design only, nothing implemented)

Date: 2026-11-25. Status: **proposal for the owner; no code.** Refines §4 («Feature B») of
`2026-11-16-eri-cli-sync-remote-and-integration.md` with phases, estimates and a read-only first step. SPEC numbers it will need:
reserve one per phase when started.

## Sintesi in italiano

Pilotare `eri` dal telefono significa far **eseguire comandi sul computer del proprietario da un'app**: è la superficie più pericolosa
dell'intero progetto (un'injection in una chat, in una pagina web o in un file del repository diventa esecuzione di codice con i suoi permessi).
Quindi: nessuna porta in ingresso sul computer (la CLI apre un canale **in uscita** verso il server), il telefono manda prompt e approvazioni
**firmati con una chiave che il computer ha già fissato** (pinning fuori banda, non fidandosi del server), un turno remoto gira **sempre in Ask**
(mai Auto/Bypass), le approvazioni passano da Face ID/impronta con il comando mostrato per intero, e tutto si spegne con un interruttore sul computer.
Si parte da ciò che non comanda nulla: **stato live in sola lettura** (in corso / in attesa di te / finito) nel visualizzatore delle sessioni
già presente nelle app (SPEC 495) e una notifica «eri ti aspetta». Stime: fase 0 ~2 giorni, fasi 1-4 ~18 giorni, più una verifica esterna.
Raccomandazione: fare la fase 0 subito; decidere le altre dopo qualche settimana di uso reale.

## 1. What exists, what this adds

| Exists | Where |
|---|---|
| The CLI mirrors its sessions, read only, to the server (events, machine name, project) | SPEC 253, 481 |
| Android/iOS list those sessions and open a read-only viewer that polls every 10 s while on screen | SPEC 495 |
| Approvals with a phone card, a nonce and a biometric prompt (`BIOMETRIC_STRONG`), executed by a broker | SPEC 15, 26 |
| The CLI's own approval policy (4 modes, deny list, exfiltration guard) | `eri-pi/core/src/policy.ts` |
| Push (UnifiedPush/ntfy, APNs) from brain-assist | `notify()` |

Not existing: any path from the server **to** the CLI. Today the CLI only ever calls out and the server only ever answers; remote control
adds the first message that travels in the other direction, and it is a message that can cause execution. Everything below is shaped by that.

## 2. Security model

**Non-negotiables** (any one missing = do not ship):

1. **No inbound port, no listener, no tunnel on the computer.** The CLI opens one outbound WebSocket (`wss://<server>/v1/code/cli/machines/<id>/ws`),
   only after `eri remote enable` on that machine (explicit, per machine, refused with `-p`, in a pipe or with `ERI_TOKEN`). Without it nothing is opened.
2. **The trust root is on the computer, not on the server.** At `enable` the terminal shows a short code and the server host, which the person types.
   The app then registers *its* device public key bound to that code, and **both screens show the key fingerprint** that the person compares. The CLI
   pins that key. From then on **only a frame signed by that key is acted on** (prompt, approval, grant, stop), carrying a session id, a per-connection
   nonce and a monotonic counter (replay-proof). A compromised or hostile server can read what it relays, delay or drop frames and deny service;
   it cannot make the machine run anything. Skipping the comparison is a variant we do not ship.
3. **A remote turn always runs in Ask.** Whatever mode the terminal was in (Auto and Bypass included), a turn that started from the phone asks for every
   execution, edit outside the project, network use and destructive action; the deny list is never overridden. No «always allow» over remote.
4. **Approvals come from a different surface than the prompt**: the phone shows the exact command or diff and the rule that asked; the approval is a
   signed frame bound to (session, question id, hash of the command text). A different command text, a stale nonce or a second answer is refused.
   The approval is released by **Face ID / fingerprint** (the same biometric-bound key mechanism as SPEC 15), so a stolen unlocked phone is not enough.
5. **Fail closed.** No answer = refusal (as the runner's gate does). Prompts for an offline machine are **refused, never queued**: nothing runs unattended
   an hour later. One controller per session; a second takes over only with a confirmation on the machine.
6. **Kill switches everywhere.** On the computer: `eri remote disable`, `/remote off`, a key chord, closing the CLI; the footer shows `remote ●/○` while
   enabled. In the app: «Disconnect» and «Revoke machine» (the server drops the socket and invalidates the machine token within seconds).
7. **Audit.** Server side append-only record (who, which app, machine, session, frame type, decision; no content); locally `eri remote log`.
8. **Bounds.** Frame types are a closed list with strict schemas; 64 KB per frame; rate limits per session and per machine; no frame carries a
   command to run (a prompt is text for the model, an approval answers a question the local policy already asked).

**Threats this design is built around:** (a) prompt injection that tries to turn a remote chat into code execution on the laptop (confused deputy):
Ask-only plus the signed per-command approval plus a human reading the card; (b) a stolen machine token: bound to machine and person, 0600,
revocable, a second connection kicks the first and alerts; (c) a stolen phone: biometric-bound approval key, revocation from another device;
(d) a hostile server: pinned phone key, nothing executable is accepted without it; (e) the person approving without reading: residual, mitigated by showing
the full command, a short expiry on approvals and a visible count of what remote has done in this session.

**Biggest residual risk, said plainly:** a person who taps «Approve» on a command they did not read. Technology cannot fix that; the card design and
the Ask-only rule keep the number of approvals small and each one readable.

## 3. Phases, estimates and what each one ships

Days are focused engineering days including tests; the external review is calendar time we do not control.

| Phase | Ships | Needs | Days |
|---|---|---|---|
| **0 — Live state, read only** | The viewer shows what the session is doing now: *running*, *idle*, *waiting for you on the computer* (an approval question is open), *finished*, last activity; one push «eri is waiting for you · project» (opt-in per machine, rate-limited). | A small `live` heartbeat in the existing ingest (state + since + question kind, no content); a field in the sessions list/viewer (SPEC 495 rows); strings. **No new channel into the computer.** | **2** |
| **1 — Machine registry and presence** | `eri remote enable/disable/status`; machine list in the app (online/offline, last seen, revoke); the outbound socket carries only ping/pong and `live` (still read only); pairing with the code and the fingerprint comparison; the pinned phone key stored on the machine. | Machine token and registry, WS route with auth, ping/offline logic, pairing UI on both sides, audit table. | **5** |
| **2 — Prompts (Plan mode)** | From the phone: send a prompt to a session that is idle; it runs in **Plan (read-only)**; the answer streams to the viewer. No execution is possible. | Signed-frame verification on the CLI, session grants (nonce, expiry), composer in the viewer, rate limits. | **4** |
| **3 — Approvals with Face ID** | Raise a session's grant to Ask-mode editing/execution; the phone card shows the command; biometric-signed approval; fail-closed timeouts; «N approved from the phone» counter. | Approval frame and binding to the command hash, biometric-bound key on Android/iOS, card UI, tests with a hostile relay. | **6** |
| **4 — Hardening** | Fuzzing of frame parsers, soak with sleep/offline, load, kill-switch drills, external review of §2 before anything is announced. | Reviewer, a week of real use | **3** + review |

Total: about **20 days** of work (2 for phase 0), plus the review. Phases 1 to 3 should not start until phase 0 has been used for a few weeks:
if «eri is waiting for you» already covers the real need (not leaving the computer for a yes/no), the rest can wait or stay unbuilt.

## 4. UI in the apps (reusing what is there)

- **Sessions list (SPEC 495):** the QuERI rows already show the machine. Phase 0 adds a small state dot and the word *running / waiting for you / idle*.
  Phase 1 adds a «Machines» screen (name, online, last seen, «Revoke»).
- **Viewer:** the read-only transcript stays; the status chip sits above it. Phase 2 adds a composer that is **visibly different** from a normal chat
  (a banner «this runs on <machine>, read only» in phase 2; «asks before it acts» in phase 3), disabled when the machine is offline.
- **Approvals:** the existing approval card (SPEC 26) with the command in monospace, the rule that asked, the project folder, and one button that opens the
  biometric prompt; «Deny» needs no biometric. Expired cards cannot be answered.
- **Never in the app:** no «always allow», no auto mode toggle for a remote session, no editing of the deny list.

## 5. What can be built first, read only (phase 0 in detail)

The CLI already knows when it is asking an approval question and when a turn is running (the activity line and the policy gate). A heartbeat every
≤ 30 s and on each state change — `{state: running|idle|waiting, since, question: "execute"|"edit"|"network"|null}` — goes to the same server routes the
mirror uses, under the same consent as `eri sync` (same off switches: `.eri/no-sync`, `ERI_TOKEN`, other providers). It carries **no command text**:
the phone learns *that* eri waits, not *what* it waits for (the command stays on the computer until phase 3). The push is the value: «eri is waiting for
you in ACME» when away from the keyboard. Everything is a read of state; the server cannot send anything back. This also gives the offline/stale
logic (a state older than 2 minutes shows as *unknown*) that phase 1 will need.

## 6. Decisions for the owner

1. Is *«eri is waiting for you»* (phase 0) enough for now? Proposed: yes, build it, then decide.
2. If phases 1-3 go ahead: **Plan-only first** (phase 2) and a few weeks of use before approvals exist (proposed, not negotiable in my view).
3. Allow remote only for machines paired in person (the fingerprint comparison), never from a link or a QR sent over a chat (proposed).
4. Work-space sessions: personal space only at first; a work space needs the space's `code` permission and its own policy (later).

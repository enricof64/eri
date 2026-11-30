## 785. QuERI remote session, apps: implementation log (2026-11-30, branch `feat/queri-remote-p1-apps`)

Phase 1d of SPEC §771, kept in its own section so the PRs of §771 never conflict on one file.


Shared KMP code (Android, iOS, desktop ERI Chat): `core/model` `CodeRemote.kt` (view rules, closed message bodies, stream frames, the request as ERI Code's own approval card), `core/network` `CodeApi` (`remoteConfig/Machines/Requests/Message/Revoke`, `cliStream` SSE with the `event:` name), `core/chatui` `CodeViewModel` (state, stream with reconnect from the last seq and the 3 s poll as fallback, send, Stop, mode, answer, «Scollega», the Machines list) and `CodeCliUi.kt` (`CliRemoteBar`, `CliMachinesList`; strings IT/EN in `code_cli_strings.xml`).
Nothing is added to the screens unless the server offers remote control and knows the session's machine: the Android viewer is unchanged for everybody else (parity). On a driven session: a state chip, `InlineApprovalCard` for each open request (Yes / Yes for this session / No, with the card's own countdown and unlock), ERI Code's four modes (a confirmation first for Semi-auto and Full-auto), Stop, the composer, «Scollega». The Code home gets a «Macchine» button only when machines are known.
Not verified: the iOS and desktop builds (checked by a person on the device); a real phone against a real machine.

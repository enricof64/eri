# Changelog

What changed in each release, generated from the tags and the commit subjects of the merged pull requests (`scripts/changelog.py`). Only features, fixes, performance and security changes are listed; the full history is `git log`. The Android and desktop apps are released with the same tags (`vX.Y.Z`).


## Unreleased

- **feat(hub):** ERI finds a skill or agent in the public Hub and offers it (SPEC §852) (#1139) (94c5c5355)

## v1.1.11 (2026-12-08)

- **feat(voice):** test sessions go to the server while the test switch is on (SPEC §850.6) (#1136) (1917bd637)
- **feat(voice):** one voice profile per person on all their devices (SPEC §850.6) (#1137) (cfef48598)

## v1.1.10 (2026-12-08)

- **feat(voice):** answer from the lock screen when the owner's voice is recognised (SPEC §850.5) (#1135) (4c167fd0a)

## v1.1.9 (2026-12-08)

- **feat(voice):** speaker gate for noisy rooms, multilingual enrollment, test recordings (SPEC §850) (#1130) (154ce342f)
- **feat(image-gen):** edit or replicate a photo (source_image, IMAGE_EDIT_MODEL) (#1132) (f2af49424)
- **feat(capture):** on by default for QuERI and ERI Code, one-command installer for other CLIs (#1131) (e52ecc0b3)
- **feat(skills):** web Studio screens for skills with scripts: warning, explicit yes, per-skill switch (SPEC §184.9) (#1129) (0688484ce)
- **feat(skills):** hub skills install their whole folder, scripts off until confirmed (#1126) (50f1d9f0b)
- **feat(skills):** learned procedures need a trigger, evidence and no private details; design for code lessons and cross-CLI resume (#1127) (b64988b2a)
- **fix(whatsapp):** one alarm per outage, kept across restarts, with a reconnected notice (#1125) (4f452404f)
- **feat(mail):** mail_show puts a message in the side panel without giving its text to the model (#1124) (e79470ce5)
- **fix(history):** the mail notice that opens a chat reaches the model (#1122) (07996b00d)
- **feat(whatsapp):** archived chats in sync with ERI Chat, both ways (#1121) (69831e4f8)
- **fix(notify):** a chat the person archived no longer pushes (#1120) (953755bf6)
- **feat(mail-profiles):** owner notification opens a chat (#1119) (3c36d7f14)
- **feat(mail-profiles):** download attachments into the quarantine gate, better repo search (#1118) (77de25624)
- **fix(websearch):** ask SearXNG's news category for recent events (#1117) (bd69df1aa)

## v1.1.8 (2026-12-06)

- **fix(chat):** model picker sheet ignores drags until it has finished opening (#1081) (46fa1e496)
- **feat(dashboard):** project Home card "What this project is" (SPEC §846.3) (#1114) (535ea14ab)
- **feat(connectors):** plugin interface, conformance suite and read-only Google Drive (SPEC §848) (#1113) (73d0c766e)
- **feat(brain-assist):** project agents, memory policy enforced in code (SPEC §847) (#1112) (bc3212ee6)
- **feat(projects):** faces API with idempotent template application (SPEC §846) (#1111) (7d32ad0b9)
- **feat(brain-assist):** configurable mail profiles for the assistant mailboxes (#1105) (8f61fbcc1)
- **feat(projects):** faces and templates, migration 0029, design review (#1107) (ad9ef658d)
- **fix(brain-assist):** English error text for a job reaped without heartbeat (#1115) (df3acf32d)
- **feat(brain-assist):** durable background jobs, saved steps and heartbeat (SPEC §843.6) (#1104) (35f079171)
- **feat(brain-assist):** loop eval on cassettes, runnable in CI (SPEC §843.5) (#1103) (ff68d9348)
- **feat(brain-assist):** cassettes, a recorder and player for loop tests (SPEC §843.4) (#1102) (a2f1d48b6)
- **feat(brain-assist):** declarative retry for read-only tools (SPEC §843.3) (#1101) (becca7cf3)
- **fix(brain-assist):** harden the mail auto-reply (state loss, fail-closed auth, discard log) (#1096) (cd2b2a0cb)
- **feat(brain-assist):** typed stream events with additive v and seq (SPEC §843.2) (#1100) (446519482)
- **fix(install):** eri-rag-api gets BRAIN_REST_TOKEN, so the stack's own bearer works on a fresh install (#1108) (89670bb79)
- **feat(attachments):** quarantine, antivirus and sandbox for inbound mail attachments (SPEC §844) (#1099) (e37cf3917)
- **feat(brain-assist):** trace id and dispatcher hooks (SPEC §843.1) (#1098) (dd547c414)
- **fix(cli):** the session mirror is opt-in until `eri sync enable` (SPEC 253.5) (#1097) (207b12d90)
- **fix(dashboard):** brand subtitle MEMORY LAYER & PERSONAL AGENT (#1095) (a417136ef)
- **fix(mem0-api):** switch off mem0 telemetry by default (#1093) (64c73d9e9)
- **fix(install):** first-run blockers found by the essential smoke test (#1092) (a2ca4e9e6)
- **fix(consult):** specialists never name the person in the third person (#1080) (b886efe1d)
- **feat(browser):** browser_look show=true puts the screenshot in the chat (#1079) (b8863ae69)
- **feat(sampling):** per-model sampling record and the chat Style slider (SPEC 842) (#1078) (830f72f99)
- **fix(llm):** LLM quality, tools and cost audit fixes (SPEC 841) (#1077) (00b6d917b)
- **fix(privacy):** erasure, export, model gate, retention and compliance documents (audit 2026-12-04) (#1076) (18dda4788)
- **fix(security):** close the 2026-12-04 audit findings that live in the repository (#1075) (14d4df8b4)
- **fix(reliability):** audit 2026-12-04 repo-fixable weaknesses (#1074) (20aed533d)
- **fix(clients):** UX/accessibility audit fixes (contrast, i18n, reasoning labels, attachments, 48 dp) (#1072) (8c12a60dd)
- **feat(models):** per-job model and thinking for background jobs (SPEC 840) (#1071) (9896c4541)

## v1.1.7 (2026-12-04)

- **feat(reasoning):** server-driven reasoning levels and the Qwen4 profile (SPEC 839) (#1070) (8666f3d1b)

## v1.1.6 (2026-12-04)

- **fix(phone):** equal-size Preferiti tiles (#1068) (2b9059170)

## v1.1.5 (2026-12-03)

- **fix(phone):** contact card, favourites and contact edit fixes (#1067) (f918646d1)
- **feat(apps):** shared pure core of the secure setup card for Android and iOS (phase 6, first slice) (#1066) (f787e4231)
- **feat(setup):** secret card, project secrets and typed host changes, all off by default (SPEC; contains #1058, #1059, #1060, #1061, #1062, #1063, #1064) (#1065) (e9ab4d74a)
- **feat(distill):** wire the source nature and source_project from the pipeline (SPEC 827.10) (#1057) (b390a0ab6)
- **feat(spaces):** own cloud key and personal memory view for solo projects, cutoff on project memories (SPEC 53.11, 53.12; contains #1055) (#1056) (de9b532bd)
- **feat(spaces):** the work prompt follows the gate (SPEC 53.10) (#1054) (0d3d61aa4)
- **feat(spaces):** read-only personal tools in a project nobody else reads (SPEC 53.9) (#1053) (f21397212)
- **feat(spaces):** personal tools run as the person and taint the turn (SPEC 53.8) (#1051) (68668de24)
- **feat(spaces):** an invitation shares what comes after, or the full history (SPEC 53.7) (#1049) (a1c4981fe)
- **feat(distill):** source-aware extraction prompts (SPEC 827.9) (#1048) (7c3290dc3)
- **feat(docs):** project documents in the personal space, drop docs.work_only (#1050) (94093b394)
- **feat(tickets):** the personal space has tickets, drop tickets.work_only (SPEC 58.7) (#1046) (25e2d4003)
- **feat(spaces):** sharing predicate and its privacy tests (SPEC 53.6) (#1045) (946cff2b9)

## v1.1.4 (2026-12-03)

- **fix(clients):** security audit V7 on the Android, iOS and desktop clients (#1031) (d6bc3f45b)
- **fix(security):** brain-assist runtime audit, MCP risk pins, packs race, map CDN, ops whitelists from env (#1023) (d365f2832)
- **fix(security):** review of shell scripts, Dockerfiles and the vdirsyncer sidecar (sec-infra) (#1032) (2a28c340c)
- **fix(tool-servers):** audit V3 - signed identity for chef, SSRF-safe fetching, safe path ids, one-call writes (#1026) (60dd0fef8)
- **fix(dashboard):** security headers on every nginx location, PDF blob frame validated, push tag clipped, referrer meta (#1029) (5a8c9c2a4)
- **fix(wiki):** close cross-tenant page takeover, harden imports, project moves, secret guard and mirror (V6-C1, V6-C2, V6-H2) (#1028) (1cc0887e1)
- **fix(security):** audit hardening (config.js escaping, cross-origin port/scheme, capture /end atomicity, netguard pin, docker-proxy tmpfs, trusted client IP, replay guard) (#1018) (729619948)
- **fix(security):** reader grant no longer opens live personal services; SSRF guard on connector URLs; fail-closed memory guard (#1017) (f5ae56521)
- **fix(auth):** MCP bridge trusts the token's own person, write rights and deactivation (audit C1, C2, H1, H3) (#1019) (d4358545a)
- **fix(rag):** a successful distill completion no longer raises (classification belongs to DistillCandidateCompleteRequest) (#1021) (9b77f3463)
- **fix(auth):** a flood of unknown bearer tokens no longer freezes the event loop or exhausts Postgres (#1015) (eccc64e8a)
- **feat(monica-sync):** tag instead of drop, one note per fact, exposure guard, forget cascade (SPEC 190.4-190.6) (#1004) (37dd7f49c)
- **feat(mail):** read Gmail (read only) through «Connect Google», no app password (SPEC §824) (#1010) (e1090b312)
- **feat(brain-assist):** mail-triage read-only noise/spam filter (dry run, off by default) (#1003) (8dd6b63cf)
- **fix(dashboard):** 3D graph draws again (render loop crash), presentable defaults, SPEC 808.8 (#1002) (2cf90ffc1)
- **feat(connectors):** local_folder, index a folder of notes with no other service (#1001) (312e2a05c)
- **feat(install):** optional bundled models (compose profile models), SPEC §819 (#1000) (ed768e7e9)
- **fix(mcp):** get_document pages and says when it truncates (SPEC §818) (#997) (61f31e231)
- **feat(chat):** the model picker says why a work project lists no personal cloud model (SPEC §73.2) (#989) (5d6dda868)

## v1.1.3 (2026-12-02)

- (no feature or fix subjects)

## v1.1.2 (2026-12-02)

- (no feature or fix subjects)

## v1.1.1 (2026-12-01)

- (no feature or fix subjects)

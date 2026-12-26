# Duplicates and dead code: report (2026-12-19)

How it was measured (tools run outside the repo, nothing added to it):

- duplicates: `jscpd` 4 (min 25 lines / 200 tokens) over Python, Kotlin, Swift, TypeScript, JavaScript;
  `difflib` similarity on the normalised files where jscpd was not enough;
- dead Python: `vulture` (confidence 60) plus `pyflakes`, then every name re-checked with
  `git grep -w` over the whole tree (code, tests, compose, YAML, docs, strings): a name was removed
  only when it appeared exactly once (its own definition);
- dead Kotlin/Swift/TypeScript: same word-count method over `apps/` and `apps/eri-cli/` (no compiler-based
  tool is installed on the server), then a compile check.

Result: 57 clones, 0.45 % of 3664 files. The repo is not copy-pasted at large; the duplication that
exists is concentrated in a few places and is mostly deliberate (see the "must stay independent" rule).

## Rule that decides everything: deploy independence

A service image is built from its own folder plus, at most, the files of `packages/brain_core` that its
Dockerfile copies one by one (the three add-ons copy only `__init__.py` and `broker.py`; the Chef add-on
also `netguard.py`). A service never imports another service. So a copy between two services is
legitimate unless the code can move into `packages/brain_core` AND each Dockerfile copies that file.
`packages/brain_core` already is the shared package; nothing else is.

## 1. Python duplicates

### 1.1 `identity.py` in the three add-ons (finance, chef, health)

| A | B | similarity (names normalised) |
|---|---|---|
| `integrations/portfolio-tracker/server/finance_agent/identity.py` (155 lines) | `integrations/open-wearables/server/health_agent/identity.py` (161) | 73 % |
| `.../finance_agent/identity.py` | `integrations/mealie/server/chef_agent/identity.py` (168) | 56 % |
| `.../chef_agent/identity.py` | `.../health_agent/identity.py` | 54 % |

Same skeleton in each: `_secret`/`secret` (env or `_FILE`), `check_key` (service bearer), `_decode_bundle`
(base64url connectors), `_jwks`/`reset`/`unsigned_allowed`/`startup_check`, `identify`. They differ in the
env prefix (`FINANCE_`, `CHEF_`, `HEALTH_`), in the connector they accept (wealthfolio / mealie /
wearables), in the primary-user fallback (finance only), in the legacy §30.6 headers and the one-time
`jti` replay guard (chef only), and in the failure mode of `_secret` (see 1.4).

The other `identity.py` files are NOT forks of these: `eri-brain-api/brain_api/identity.py` (627 lines),
`brain-assist/assist/channels/identity.py` and `integrations/hermes/second-brain/identity.py` score 1-5 %
against them (different job: registry, scopes, channels).

Recommendation: they must stay deployable alone, and the only shared file they all already copy is
`brain_core/broker.py`. The right consolidation is a small `brain_core/addon_identity.py` (prefix-driven:
`make_identity(prefix, connector, ...)`) that each Dockerfile would copy, but it changes the auth path of
three services at once and PR #68 (`fix/audit-auth`) is open on auth. Not done here; do it after #68,
with one parametrised test file replacing the three copies of the same cases. Risk if left: a fix to
signature handling must be applied three times (this already happened once, see the `jti` guard that only
chef has).

### 1.2 `sapere.py`: Chef vs Health

`integrations/mealie/server/chef_agent/sapere.py` (666) vs `integrations/open-wearables/server/health_agent/sapere.py`
(656): 87 % identical, jscpd finds blocks of 207, 144, 101 and 56 identical lines. It is the same
"knowledge pack" loader/searcher with different data directories. Not shared today because the two images
share nothing but `broker.py`. Recommendation: move the common engine to `brain_core` (file copied by both
Dockerfiles), keep only the data and the two thin wrappers per add-on. Medium risk (retrieval ranking,
tests exist for both); not done in this PR because it needs the pair of test suites rewritten against one
module.

### 1.3 `kiwix.py`: coding MCP vs brain-assist

`eri-coding-mcp/kiwix.py` (402) vs `brain-assist/assist/tools/kiwix.py` (482): 63 % similar, blocks of 58
and 33 lines identical (HTML-to-text parser, search/read client). Two services, two images: must stay
independent unless the parser moves to `brain_core`. Low value (about 90 lines); leave, but if one is
changed, change both.

### 1.4 helpers copied on purpose (do not merge)

- `secret(name)` (env or `<NAME>_FILE`), 11 copies: attachment-gate, browser-agent, chef `identity` and
  `video`, health `identity`, brain-assist `webpush`, and four host-side scripts. They are NOT equal:
  some swallow `OSError` and return `""` (fail closed in `identity`), some raise (scripts, wanted), one
  gives the env var priority over the file (`webpush`), one checks `isfile`. Merging would silently change
  the failure mode of an auth path. Leave.
- HMAC signing: 12 `sign`/`verify` pairs (`agents/triggers.py`, `approvals_pkg/rules.py`,
  `attachment_files.py`, `internal.py`, `tickets/sync/hooks.py`, `code_runner/tokens.py`, `hostd.py`,
  ...). Each signs a different payload with a different key and message layout; they only look alike.
  Leave.
- `_iso(v)` (16 copies, 3 in `eri-brain-api` alone: `spaces.py`, `project_docs.py`, `project_move.py`,
  `ticket_sync.py`, `ticketing/common.py` are the same one-liner `v.isoformat() if hasattr(...)`). Trivial;
  inside `eri-brain-api` they could import one, but the saving is five lines. Leave.
- `integrations/mealie/scripts/register.py` vs `integrations/portfolio-tracker/scripts/register.py` (26 lines),
  and `scripts/memory-chain-flatten.py` vs `scripts/memory-factkey-restore.py` (34 lines): operator
  one-shot scripts, kept self-contained on purpose.

## 2. Android / iOS / KMP duplicates

### 2.1 ERI Auto vs ERI Chat car code

`app-auto/.../car/AutoCarCall.kt` vs `app-chat/.../car/ChatCarCall.kt` (180 + 57 + 41 lines identical),
`AutoCarAppService` vs `ChatCarAppService` (38), `AutoCarScreens` vs `ChatCarScreens` (35),
`CarInstallSource.kt` (32, byte-identical). Two applications (the Play companion app and ERI Chat), two
package names, same Android Auto screens. This is the biggest real duplicate in the repo (about 350 lines).
Recommendation: move the shared part into `core/assist` (`.../assist/car`, which already holds
`CarVoiceConfirmer`, `CarAudioFocus`, `CarMicCapture`) and keep in each app only the `CarAppService`
subclass and the manifest wiring. Needs an Android build and a car-simulator run, so not done blind.

### 2.2 Same-named screens between the old phone app and the split apps

`androidApp/.../notifications/PushOffBanner.kt` vs `app-chat/.../ui/PushOffBanner.kt` (39 lines),
`app-notes/.../ui/NotificationsSection.kt` vs `app-tasks/.../ui/NotificationsSection.kt` (28),
`app-notes/.../MainActivity.kt` vs `app-tasks/.../MainActivity.kt` (34). Each app owns its entry point;
the notification section could move to a core module. Cosmetic, leave.

### 2.3 Tests that exist twice

- `core/chatui/.../chat/ArtifactViewModelTest.kt` vs `.../chatui/artifacts/ArtifactViewerModelTest.kt`
  (159 identical lines; only the package and one import order differ) and `.../chat/ArtifactCardChannelTest.kt`
  vs `.../chatui/artifacts/ArtifactCardChannelTest.kt` (67 lines; the copies use a different URL
  encoder: `+` for space in one, `%20` in the other). Looks like a move that left the old test behind. The
  old ones are the stale copies (package `chat`, class under test now in `chatui.artifacts`). Not deleted
  here: the two encoders disagree, so one of the two asserts something different and a human must pick
  which behaviour is the contract.
- `core/tasks/.../CommonSyncEngineTest.kt` vs `SyncEngineTest.kt` (162 lines, same class body, doc comment
  says they are meant to be the same cases on the common engine): same situation.
- `VoiceOrbMotionTest` / `VoiceOrbSmoothingCommonTest` / `EriOrbMotionTest` / `VoiceOrbMotionCommonTest`
  (107 + 72 + 45 + 35 lines): the android-only and the common copy of the same orb math tests.
- `parity/Parity.kt` x6 (app-tasks, app-notes, app-chat, app-phone, androidApp, app-messaggi: 50-65 lines
  each) and `PureCommonMainTest.kt` x3: per-app test harness copies. A shared test-fixtures module would
  remove about 300 lines.

### 2.4 Tooling scripts

`app-chat/tools/move_strings_to_chatui.py`, `app-phone/tools/move_strings_to_phone.py`,
`androidApp/tools/move_strings_to_shared.py`, `app-messaggi/tools/move_strings_to_core_messaggi.py`: four
copies of the same one-shot "move strings to a module" script (126 + 92 + 54 + 38 lines identical). They
are migration tools whose job is done (strings already moved). Candidates for deletion by the owner of the
Android tree; not deleted here because they sit outside any importer and I cannot tell whether a migration
is still pending.

### 2.5 iOS

`app-ios-brain/.../IosOfflineStorage.kt` vs `app-ios-chat/.../IosOfflineStorage.kt` (30) and
`DevLaunchConfig.kt` (26): two iOS apps, same bootstrap copied. `VoiceOrbPlatform.android.kt` vs `.ios.kt`
(26) is an expect/actual pair, fine.

### 2.6 `core/network` API clients

`CrewsApi`, `SafetyApi`, `AutomationApi`, `HistoryApi`, `AgendaApi`, `AgentsApi`, `SkillsApi`,
`SharedFoldersApi`, `ProjectFoldersApi`, `GithubApi`, `MailCardsHttp`: 11 pairs with 29-37 identical lines each
(the `send(...)`+`serializer` call pattern). A generated or inline-helper client would cut ~350 lines; this is
a design change of the HTTP layer, not a cleanup.

## 3. Dead code

### 3.1 Removed in this PR (each name had exactly one occurrence in the whole tree, tests included)

Python:
- `brain-assist/assist/tools/wiki.py`: `_unconfirmed`
- `eri-brain-api/brain_api/google_drive.py`: `_available`
- `eri-brain-api/brain_api/google_store.py`: `drop_state`, `drop_feature`
- `eri-brain-api/brain_api/identity.py`: `_owns_integrations`
- `eri-brain-api/brain_api/overview.py`: `_cached_async`
- `eri-brain-api/spaces.py`: `hide_space_scopes`
- `integrations/portfolio-tracker/.../app.py`: `_link_ref`; `assets/valuation.py`: `installed_for`;
  `plan/merchants.py`: `extend_person_words`; `plan/subscriptions.py`: `_clamped_gap`;
  `view/entities_routes.py`: `held_note`
- `packages/brain_core/facts/lineage.py`: `same_lineage`; `retention.py`: `merge_reports` (and the
  `Iterable` import it left unused)
- `scripts/env-audit.py`: `families_table`

TypeScript (`apps/eri-cli/core`): `estimateTextTokens`, `hasPermissionsFile` (and the `existsSync` import).

Kotlin (KMP common code): `SearchLoader`, `SectionFrame`, `EmptyText`, `ChatCacheKeys`, `NoSafetySource`,
`inlineMarkdown`, `BoardRank.neighbourAt`.

### 3.2 Found, NOT removed (and why)

- Methods called by name or by a framework, which a word search cannot prove dead: `google_twoway._do_*`
  (dispatched with `getattr("_do_" + ...)`), `schedules/capability._pin_*` (same), the HTML parser hooks
  `handle_comment/handle_decl/handle_pi/unknown_decl/handle_startendtag`, Android callbacks
  (`onBindingDied`, `onTimeout`, ...), Swift delegate methods. vulture flags them; they are alive.
- Plugin classes loaded by reflection from `packages/brain_core/connectors/` (`HermesPush`, `HomeAssistant`,
  `Sabnzbd`, `Slskd`): vulture says unused, the registry imports the package.
- `Protocol` classes (`PaperlessSink`, `AssetHintSink`, `ApprovalSink`, `AddressResolver`): type
  contracts, used structurally.
- Store/repository methods that complete an API and have no caller today (`count_versions`,
  `outbox_counts`, `pending_migration`, `gate_done`): removing them narrows a class that has fakes in tests;
  decision for the owner.
- Kotlin API-client and ViewModel entry points with no caller (`setProjectColor`, `voiceTestList`,
  `setPermission`, `HistoryViewModel.setSpace`, `refreshCode`, `revokeHostAccess`, `CodeRules.newRequest/isLive`,
  `ChatSpaceRules.namesShown`): server endpoint exists; an unused client
  call is a missing screen, not dead code. Also unused composables `CategoryChipsRow`, `StarterPrompts`,
  `SpaceSwitcher`, `SharedChatBanner`, `SharedAuthorLabel`, `SpaceChatMarker`, `AccountPage`, `PromptLine`,
  `InCallPad`, `OpenEditionAction`: UI that was written for a screen; deleting UI the owner did not
  ask to remove is a product decision.
- `@Preview` functions (about 60, all `*Preview`): used by the IDE only.
- `QUERI_LINES` (eri-pi): a sibling of `QUERI_COLS` that completes the pair.
- `pyflakes` unused imports: `eri-brain-api/server.py` imports about 40 names that are re-exported for
  tests and shims (`from server import ...`), `eri-brain-ingest/ingest.py` and `ingest_core/cycle.py`
  likewise; the wealthfolio add-on has about 25 genuinely unused imports (`typing.List`, `os`, `math`, ...).
  Removing imports is harmless for those but noisy; left for a lint-clean-up PR with `ruff F401` in CI.

### 3.3 Unused resources

399 of 5747 string/plural/array keys in `apps/brain-android` are never referenced outside the XML
(`add_no_list`, `agent_picker_*`, `chat_paid_*`, ...; most of them in `core/chatui`, then `core/brainshell`).
No `getIdentifier`/`allStringResources` lookup exists in the code, so they look dead, but they exist in
up to seven locale files each (about 2800 lines) and Weblate owns those files: deleting keys should be
done through Weblate (or with its component config) to avoid a conflicting upstream. Not touched.

### 3.4 `eri-rag-api`, `eri-brain-ingest`, `integrations/`

`eri-rag-api`: only `cls` of pydantic validators flagged (false positives). `eri-pi`: only the two
functions above. `integrations/`: the removals above; `unused variable plan_account_refs` in
`native/rawledger.py` (3 hits) is a parameter kept for a uniform signature.

## 4. Suggested follow-ups, in order of value

1. Car code shared between ERI Auto and ERI Chat (about 350 lines), after an Android build.
2. `addon_identity` in `brain_core` for finance/chef/health, after PR #68.
3. One `sapere` engine in `brain_core`.
4. Resolve the duplicated Kotlin tests (2.3) by deciding which URL-encoding contract is right.
5. Add `ruff F401` for `integrations/` and `packages/` to CI.

## 797. Mac writing tools text transform (2026-11-30, branch `track/writing-tools`)

«ERI Writing Tools»: select text in any Mac app, ask ERI to fix, rewrite or translate it. Two
levels share one server endpoint: level 1 (macOS Quick Actions / Services, `apps/eri-desktop/writing-tools/`)
replaces the selection in place; level 2 (a native panel with a before/after preview, a later PR) uses
the same API. This section is the server half and the level-1 client.

### 797.1 Contract

`POST /v1/text/transform`, `Authorization: Bearer sbmcp_*` (the person's app token, like every route).
Body `{action, text, target_lang?, tone?}`; answer `{text, model, tokens}`.

- `action`: `correct` (spelling/grammar only), `rewrite`, `formal`, `shorter`, `friendlier`, `summarize`,
  `translate` (needs `target_lang` = `en` or `it`). `tone` is an optional short plain phrase, `rewrite` only.
- The answer is ONLY the transformed text: same language unless `translate`, formatting kept, the
  selection's leading/trailing whitespace kept, an echoed `<text>` envelope or code fence stripped.
- Errors (`{"error": {code, message}}`): 401 no token, 413 `text.too_long` (default 20000 chars,
  `TEXT_MAX_CHARS`), 422 `text.bad_action|empty|bad_lang|bad_tone`, 429 `text.rate_limited`
  (30/min per person, `TEXT_RATE_PER_MIN`), 502 `text.upstream|empty_result`.

**Routing (decision).** `correct` -> `locale-1-tastiera` (`TEXT_FIX_MODEL`): the same parameters as the
`eri-tastiera` alias the Android keyboard uses (qwen38-27b, `enable_thinking:false`, `cache_prompt:false`;
verified in LiteLLM's `config.yaml`), under the compliant name: `eri*` is reserved to the ERI Brain model,
the base model is `locale-*`. Everything else -> `locale-1-low` (`TEXT_REWRITE_MODEL`): the thinking model
at `reasoning_effort: low`. Not `-medium` (measured on 17/08: medium injects no phrase and is the most
verbose) and not `-high` (too slow for a selection); `max_tokens` leaves 6144 tokens of room for the thought.
Both aliases are also checked at startup by `alias_check`.

**Untrusted text.** The text travels inside `<text>…</text>` in the USER message, never in the system
prompt; the system prompt says it is data; the request carries no tools. A prompt injected in the text is
transformed like any other words.

**Privacy.** Text and result are never logged, stored, put in the conversation history or in an error
message (upstream errors are replaced by a fixed message). The log has only action, model, token count.

### 797.2 Level-1 client (`apps/eri-desktop/writing-tools/`)

`eri-text` (POSIX shell, `curl` + `security find-generic-password -s eri-writing-tools`, JSON by
`osascript -l JavaScript`, no dependencies) reads stdin, prints the result on stdout. If the ERI server does
not answer (connection error/timeout, not an HTTP refusal) it uses an OpenAI-compatible server on
`127.0.0.1:8181` (llama.cpp of the recovery kit) with the same prompt. 7 Quick Actions `.workflow`
(Services, «Output replaces selected text») are generated from one template by `build-workflows.sh`;
`install.sh` copies them to `~/Library/Services`. A failure shows a notification and leaves the selection
untouched. Limits (apps with partial Services support: some Chrome fields, Electron apps) are in the README.

### 797.3 Level-2 app (`apps/eri-desktop/writing-tools/app/`)

A separate Swift/SwiftUI app (SwiftPM, menu bar, `LSUIElement`), NOT inside the Tauri project: the tool is a
menu-bar agent with a global hotkey, a non-activating panel, `NSServices`, CGEvent and Accessibility, all AppKit;
the Tauri apps are web UIs. Own release tag `writing-tools-v*` (so the `desktop-v*` update feed never announces
it), same Apple secrets as `desktop-release.yml`. Same API and same Keychain item as level 1. The selection comes
from Cmd+C posted to the frontmost app (Accessibility) or from the Services entry; Accept pastes with Cmd+V and
restores the whole previous clipboard; without Accessibility the result is left on the clipboard. The panel shows a
word-level before/after diff. The offline prompts are `Prompts.swift`, generated from this module like `prompts.sh`.

### 797.4 Tests and what is verified

`brain-assist/tests/test_text_transform.py` (fake model): auth, routing per action, translate language,
validation, size limit, per-person rate limit, injection stays in the envelope with no tools, no text in
logs/errors. `eri-text` is tested by `writing-tools/test/test-eri-text.sh` against a local fake server (on
Linux: the JSON helper has a `python3` path for tests). Level 2: `swift test` (client, offline fallback with the same prompt, no local retry of a refusal, diff). NOT verified: the workflows inside macOS
(Services menu, shortcuts), the panel's look and the Cmd+C/Cmd+V round trip in real apps (the Accessibility permission has to be granted by hand), notarization (no Developer ID here), and the real model's output quality; to be done by hand on the Mac.

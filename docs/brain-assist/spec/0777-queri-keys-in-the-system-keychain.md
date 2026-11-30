## 777. QuERI API keys in the system keychain (2026-11-30, branch `queri-keychain`)

Part (b) of QuERI without the ERI server (see §776 for the model sources). A person who uses QuERI with their own OpenRouter, Anthropic, Google Gemini, Mistral or OpenAI key needs the key stored somewhere that is not the repository, a log, a transcript or a shell variable the model's bash tool would inherit. This section fixes where and how.

### 777.1 Contract

- **Store.** macOS: the login Keychain, through `security`. Linux: the Secret Service, through `secret-tool`, when the session has a D-Bus session bus and the tool works. Otherwise (Termux, Windows, Linux without a bus, a missing tool, a store that refused): Pi's own `auth.json`, mode 0600 in the 0700 agent directory. The fallback is said plainly (`eri key status`, `eri doctor`, and in the message of `eri key set`), never silent.
- **How Pi reads it.** `eri key set` writes `auth.json` `{"PROVIDER": {"type": "api_key", "key": "!security find-generic-password -s eri-pi -a PROVIDER -w"}}` (or the `secret-tool lookup` equivalent): Pi's documented «key from a command». Pi runs it when it first needs the credential. The key is not in any eri file, and it is never put in `ANTHROPIC_API_KEY`-style environment variables, so the bash tool's children do not inherit it.
- **How a key gets in.** Typed on the terminal without echo, or one line on stdin (`--stdin`, also used by scripts). Never an argument: `eri key set PROVIDER KEY` is refused and the refusal does not repeat the value. Towards the store it travels on stdin too (`security -i`, `secret-tool store`), so `ps` does not show it. A key must be 8-512 characters of `A-Za-z0-9 . _ ~ + / = : -` starting with a letter or digit: that set needs no quoting in the `security -i` line and cannot carry a shell metacharacter.
- **Verified, not assumed.** `security -i` exits 0 even when a command failed, so after storing, eri looks the item up (existence only, never its value); if it is not there the file takes the key and the message says so.
- **No way to print a key.** `eri key` has `set`, `rm`, `status`; none shows a value. `status` lists providers and where each key lives; `eri doctor` adds a line per key and flags a key that vanished from the keychain or an `auth.json` readable by others.
- **The model cannot read the keychain.** The local policy (`core/src/policy.ts`, TypeScript only, not in the shared `rules.json`: the runner's sandbox has no keychain) refuses bash commands that read or write the system store: `security find-generic-password / dump-keychain / export / add-… / -i`, `secret-tool lookup|search|store|clear`, `kwallet-query`, `cmdkey`. `auth.json` is already a protected agent file.
- `eri key rm PROVIDER` deletes the item, the `auth.json` entry and eri's index entry (`eri-keys.json`, no secret: provider, store, date).

### 777.2 Not done on purpose

- No Windows Credential Manager: Windows uses the 0600 file (ACL-restricted by the user profile); a later change if wanted.
- No migration of keys the person already put in `auth.json` or in a variable: they keep working as before (`eri model` reports them as «key found»). `eri key set` is how a key moves to the keychain.
- No key for the ERI server: that login keeps `eri-credentials.json` (0600), unchanged.
- Pi's own `--api-key` flag puts a key in argv: documented as «do not use».

### 777.3 Tests and what is verified

Unit tests with a fake `security` / `secret-tool` (`cli/test/keystore.test.ts`): key only on stdin and never in argv, `auth.json` holds a command and not the key, `security -i` exiting 0 on a refusal falls back to the file, other `auth.json` entries kept, removal, a key deleted behind eri's back is found, key format, Secret Service and file backends, argument parsing that does not echo a pasted key, no command prints a key; policy tests for the keychain denial. Not verified: a real macOS Keychain (including whether `security` run by Pi reads the item without a prompt, and the first-use dialog), a real GNOME Keyring or KWallet.

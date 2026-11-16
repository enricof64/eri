## 138. Internet after a private read: public downloads, «Consenti internet per questa sessione» (2026-11-02, branch `feat/code-net-session`)

Incident (2026-10-31): a full-access ERI Code session had read private data (host tools,
private MCP), so the exfiltration guard (§83.2) made every outbound request a phone
approval that is never auto-approved. At night the owner did not see the card; `curl -sI
https://github.com` came back «Not approved by the owner (network tool: this session has
read private data (exfiltration guard))», the agent concluded «the network is blocked in
this session» and deferred downloading public model weights. The guard stays; three
changes make it smarter.

### 138.1 Public downloads keep their normal decision

After a private read, a call that only **downloads from a public artifact host** is decided
as if no private data had been read (`netguard.public_download`, applied by the runner in
`Manager._guard_on`; `policy.py` and the eri CLI are unchanged). In Classic that is still a
tap («network tool», which may be approved for the session, §97.5); in Semi-/Full-auto it
runs. Hosts (suffix match), `CODE_EXFIL_DOWNLOAD_HOSTS` (comma list replaces it, `none` =
no host): github.com, codeload.github.com, objects/raw/release-assets.githubusercontent.com,
huggingface.co, hf.co (`cdn-lfs*.hf.co`), pypi.org, files.pythonhosted.org,
registry.npmjs.org, repo1.maven.org, repo.maven.apache.org, maven.google.com,
dl.google.com, proxy.golang.org, static.rust-lang.org, crates.io, static.crates.io,
drive.google.com (`/uc`, `/file/d/`), drive.usercontent.google.com (`/download`, `/u/`).

What counts as a download (anything else, or any doubt, keeps the guard — fail closed):

- `curl -q …` (`-q`/`--disable` as the FIRST argument: the agent can write `~/.curlrc`
  with `data = @file`) and `wget --no-config …` (same for `~/.wgetrc`), with only known
  read-only options (`-sSLfOJI`, `-o FILE`, `-C -`, `--retry N`, `-X GET|HEAD`,
  `-H 'Accept: …'` only, …). Refused: `-d/--data*`, `-F`, `-T/--upload-file`, `-X
  POST|PUT|PATCH`, other headers, `-u`, `-b`, `-K`, proxies, `--resolve`, unknown options;
- every URL https, no userinfo, no port, no fragment, an allowlisted host, and a query of
  ordinary download parameters only (`download`, `id`, `export`, `confirm`, `ref`, … with
  short plain values);
- `git clone [--depth N] [-b X] [--single-branch] [-q] https://<forge>/<owner>/<repo>[.git]
  [dir]`, only while the session's global git config (agent dir) is still the runner's own
  (`[safe]`/`[user]`): an `http.extraHeader` or `url.insteadOf` written by the agent could
  carry data out. `git fetch|pull` of a named remote was already free (§97.2);
- `fetch_content` of allowlisted URLs with no extra arguments;
- around it, only local commands (`mkdir`, `cd`, `tar`, `sha256sum`, `mv`, …) chained with
  `&&`/`;`/`||`, output redirections, and pipes from the download INTO a local filter
  (`| tar xz`, `| sha256sum`). Refused: `$`/backticks, `<`, input pipes into the network
  tool, `| sh`, `&`, subshells, interpreters, installs.

Package installs are not downloads: they run the packages' install scripts, which can read
and send anything, so they keep the guard.

### 138.2 «Consenti internet per questa sessione»

The first guarded card (`approval_pending` with `remember: true`, `net_session: true`)
offers two choices: «Consenti solo questo» (as before) and «Consenti internet per questa
sessione». The second sets `meta.net_ok = {by, at, approval}` (who: the approving token's
name, relayed by brain-assist as `by`), emits `net_access {state: on, by, at}` and the
timeline step `{kind: net_access, state: on}` («Internet consentito per questa sessione»),
and also approves the request's own kind for the session (§97.5) so Classic does not ask
again for the same kind. From then on the guard is off: decisions are the normal ones.

- **Leaving it:** «Revoca internet» (app and web, `POST /v1/code/sessions/{id}/net-access
  {enable: false}` → runner `POST /sessions/{id}/net-access`), no approval (it only takes
  power away): step `net_access` `state: off`; or the end of the session. Turning it on
  is only possible from the card (`enable: true` → 403).
- **Modes:** every mode; Full-auto still asks the first guarded request towards an unknown
  host; Plan stays read-only (its refusal comes first).
- **Session state:** `net_access` in the session: `open` (no private read yet), `guarded`
  (every outbound request asks), `on` (`by`, `at`); null outside full access. The welcome
  banner's access line says «internet consentito per questa sessione» / «internet su
  approvazione (letti dati privati)».
- The push card (approve-only) says the Code screen also offers the session.

### 138.3 What the agent reads

`netguard.refusal`: an unanswered or expired request (`no answer in time`, `approval not
possible (…)`) is reported as **«Not approved by the owner yet … waiting for the owner's
approval»**, not as a denial; a guarded one adds «The network is NOT down — do not
conclude it is blocked», and asks the agent to tell the user to approve on the phone or to
allow internet for the session, then continue with work that needs no network. A denial
says so and «do not retry this request». `FULL_ACCESS_NOTE` tells the agent the same and
the download forms that pass (`curl -q`, `wget --no-config`, `git clone https://github.com/…`).

### 138.4 Clients (parity)

Web (`mem0-dashboard`): banner access line + «Revoca internet» button, the card's hint,
the `net_access` step, the `net_access` event (live state). Android (`app-chat`): the card's
«Consenti solo questo» / «Consenti internet per questa sessione», the banner line,
«Revoca internet» under the banner, the `net_access` step, `net_session`/`remember` kept in
the live reducer. brain-assist passes `net_access` and the step's `state` through.

Code: `code-runner/code_runner/netguard.py`, `sessions.py` (`_guard_on`, `grant_net`,
`revoke_net`, `net_access`, `net_access_public`, `_ask_owner(net_offer)`), `api.py`,
`config.py` (`CODE_EXFIL_DOWNLOAD_HOSTS`), `engine.py` (`FULL_ACCESS_NOTE`);
`brain-assist/assist/code/service.py`, `routes.py`, `texts.py`, `assist/steps.py`;
`mem0-dashboard/js/chat/code.js`, `code-ui.js`, `steps.js`, `js/tabs/chat.js`,
`locales/*.json`; `apps/brain-android/core/model/.../Code.kt`, `History.kt`,
`core/network/.../CodeApi.kt`, `app-chat/.../code/CodeModel.kt`, `CodeViewModel.kt`,
`conversation/StepTimeline.kt`, `ui/CodeScreens.kt`, `ui/CodeTerminalUi.kt`,
`ui/StepTimelineView.kt`. Tests: `code-runner/tests/test_net_session.py`,
`brain-assist/tests/test_code_pr_merge.py`, `mem0-dashboard/tests/steps.test.mjs`,
`code-activity.test.mjs`, `app-chat/src/test/.../CodeModesTest.kt` (`CodeNetSessionTest`).


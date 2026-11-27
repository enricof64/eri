## 672. QuERI on Windows: fixes and tests from Linux CI (2026-11-27, branch `feat/queri-windows-tests`)

Nobody has run `eri` on a real Windows machine yet. This section closes what could be found by reading the code and drives the rest from Linux CI: spawn plans, path comparisons and the permission layer are pure functions with an injected platform. It adds no promise of «supported on Windows».

### 672.1 Contract

- **Fixes found by the tests.**
  - The built-in agents folder was read with `new URL(...).pathname`: a folder name with a space became `%20` (on any system) and a Windows drive `/C:/…`. It now uses `fileURLToPath`.
  - Killing a process tree on Windows: `kill` of a `cmd.exe` leaves its children. Hooks (timeout) and sub-agent children (abort) now use `taskkill /pid N /T /F` there and the process group on POSIX (`core/src/proc.ts`).
  - The permission layer expanded `%USERPROFILE%`, `$env:…` and `~` from the process's own environment, not the one the extension was given, and `home` ignored `USERPROFILE`: now the same environment and home are used everywhere; a trailing `\` on the agent folder is dropped like a trailing `/`.
  - A sub-agent project folder trusted in `subagents.json` was compared with `/` and case-sensitively: `isUnder` compares per platform (either slash, no case on Windows).
  - Signing in opened no browser on Windows: `rundll32 url.dll,FileProtocolHandler <url>` (no shell, no `start`), https URLs only as before.
- **What the tests pin.** `killPlan`, `isUnder`, `browserCommand` for each platform; the agent folder stays protected whatever the spelling in a command (`C:\…`, `C:/…`, `/c/…`, `~`, `$HOME`, `%USERPROFILE%`, other letter case, trailing separators); a write in the project passes in any spelling, one outside or into the agent folder does not; the built-in agents folder is a real path. The earlier tests of §624/§638 (canonical paths) and of `eri update` (`npm.cmd`) stay.
- **Not done, on purpose.** No Windows job in CI (a runner that nobody has watched would email on every failure); no claim about Git Bash vs PowerShell quoting of the model's commands; very long task briefs are passed on the child's command line (about 32 000 characters on Windows) as before.

### 672.2 Tests and what is verified

`core/test/windows.test.ts` (new). Not verified: a real Windows machine, `taskkill` and `rundll32` themselves, npm shims, ConPTY/terminal behaviour, antivirus, long paths.

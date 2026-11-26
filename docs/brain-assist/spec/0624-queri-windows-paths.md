## 624. QuERI: Windows paths in the permission layer (2026-11-26, branch `fix/queri-windows-paths`)

The local policy (`eri-pi/core/src/policy.ts`, shared with the runner) reasons about posix paths only, so on `C:\proj` every write counted as «outside the project» and the token folder was not protected. A layer above it (`winpath.ts`, `LocalPolicy`) now canonicalises paths first. The rules and the golden vectors are untouched.

### 624.1 Contract

- Active when the platform is `win32`, or the workspace looks like a drive/UNC path. A file-tool path that looks Windows is canonicalised even on another platform.
- Canonical form: `C:\Users\Ann\Proj` and `c:/users/ann/proj`, `\\?\C:\…`, `%USERPROFILE%\Proj`, `~\Proj`, `$env:USERPROFILE\Proj` all become `/c/users/ann/proj`; UNC `\\srv\share` becomes `/unc/srv/share`; lower-cased (case-insensitive volumes); `..` resolved. The tool still receives the original path: only the decision uses the canonical one.
- The agent directory (the token) is protected for the file tools in every spelling above, and for a bash command that names it as `C:\…`, `C:/…`, `/c/…`, `~`, `$HOME`, `%USERPROFILE%`, `$env:USERPROFILE`, any letter case, `\`, `\\` or `/`.
- Symlinks and junctions are NOT resolved in this form (`PolicyConfig.resolveLinks: false`), and a bash command is searched for the token folder only, not parsed for paths (`rm` outside the project on Windows is not detected). On purpose: both need a real Windows to do right.

### 624.2 Tests and what is verified

Pure-function tests with an injected platform run on Linux CI (`core/test/winpath.test.ts`). NOT verified on a real Windows machine.

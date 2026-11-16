## 134. Full-auto in work spaces (2026-10-30, branch `fix/full-auto-spaces`)

Since ADR 0008 / §126 the person's projects live in a work space («Progetti»), so the rule «Full-auto is never
available in a work space» (§97 availability) hid Full-auto from every project. Owner decision: Full-auto is available
in every space. What still gates it is unchanged: the operator's `CODE_PERMISSION_BYPASS=1`, never on a `direct`
folder, and one phone approval per session (approval `code`/`full_auto`), plus the fixed protections of every mode
(sandbox deny list, no credentials in the sandbox, push only through the runner, privacy guard). Test:
`code-runner/tests/test_permissions.py` (a work-space session offers `full_auto`).


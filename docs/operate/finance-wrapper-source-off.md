# ERI Finance: switching the wrapper source off

`FINANCE_WEALTHFOLIO_ENABLED` (finance service, default on) is the one switch for the external portfolio wrapper. Set it to `0`
(`false`, `no`, `off`) and no code in the finance service opens a connection to the wrapper: no login, no read, no write, no timeout,
no error line in the log. A switched-off source is a state, and every answer that used to come from it says so.

| Part | What happens at `0` |
|---|---|
| Person routes and views (`/app/view/v1/...` in wrapper mode) | `410` with "source is off" (never "link your account") |
| Tool-server operations that read or write the wrapper | `410`, same text, and a pointer to the native tools |
| Native mode, bank feed, portfolio engine | unchanged: they never used the wrapper |
| Overview of a person whose portfolio is not on the native ledger yet | the accounts the wrapper used to "fill" have no value; the overview carries a warning that names the switch, never a silent zero |
| Host jobs and CLIs (`wf_import`, `parity`, `wf_migrate`, the feed push) | refuse before any file read or network call, with one line; the feed push exits 0 |
| Native MCP writes into the wrapper | off (`wfmcp.native_url` answers empty) |

Unset or any other value keeps today's behaviour. Roll back by setting it back to `1` and recreating the service: nothing was changed or
deleted. The wrapper container, its data and the credentials stay where they are; stopping them is a separate step.

# 14. ERI Code: the secrets level is data, default "redact"

Status: proposed (stacks beside PR #175, which holds the approval matrix; this ADR does not touch it).

## Context

The approval policy of ERI Code is data: (person, mode, category) -> allow | ask | deny, with a floor nobody lowers
(PR #175, spec 996). Secrets were left as a fixed tap: a secrets file always asks, and what the agent prints may still
carry a secret into a log or an approval card.

## Decision

- One per-person level, `redact | ask | read`, stored as the document `{"version": 1, "secrets": "redact"}`.
- Default `redact`: content is readable, values are replaced by `[redacted]` in what is shown, logged and put on approval
  cards. Nothing asks. `ask` keeps today's tap. `read` shows real values and is administrator-only (a member's `read` is
  lowered to `ask`).
- Logs, audit records and approval cards are redacted at EVERY level, `read` included.
- Invalid, unknown-key or unreadable data is rejected on write (422) and resolves to `redact` on read, never to "no
  restriction".
- The secrets denylist category (`host_protected_read`) stays in the floor of #175: `redact` changes what is returned
  after the read, it does not unfloor the category for sending data out.

## Implementation

`code-runner/code_runner/secrets_policy.py` (pure, no I/O) with `validate`, `clamp`, `resolve`, `redact`,
`redact_for_log`, `shipped`; tests in `code-runner/tests/test_secrets_policy.py` (invented values only).

## Not in this change (follows once #175 is reviewed)

Wiring into hostd/runner output, the brain-assist store and `GET/PUT` route next to `/v1/app/settings/approvals`, and the
shared Chat/Code/QuERI editor. They touch files that #175 and #198 also change, so they wait for that review.

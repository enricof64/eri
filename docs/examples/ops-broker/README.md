# Host-ops broker: reference patches (example)

`stato_server` and the approve-to-act tool in brain-assist do not run anything on the host. They ask
a small broker script on the host over SSH with a dedicated key. **The broker is not part of this
repository**: it belongs to the installation (its verbs, containers, log keys and paths are yours).
The tools are generic and stay off until `OPS_SSH_TARGET` and the key are set.

The files here are reference patches written against one host's broker, kept as an example of the
contract brain-assist expects (caller name in the audit, read-only for that caller, single-use
approval token signed with HMAC over verb, argument, id and expiry):

- `hermes-ops-caller.patch`: the `--caller=<name>` argument and the audit field.
- `hermes-ops-approvazione.patch`: the phone-approved level (signed token, single use).
- `hermes-ops-test.patch`, `hermes-ops-test-chiamante`: the broker's own test suite additions.

Default paths in them are placeholders. Override with `HERMES_OPS_BROKER`, `HERMES_OPS_APPROVAL_KEY`,
`HERMES_OPS_AUDIT_DIR`, `HERMES_OPS_PYTHON`. Host-specific variants of a patch belong in your own
private overlay, not here. `tests/test_approvals.py` checks that the verbs and the signed message in
the approval patch still match `assist/approvals_pkg`.

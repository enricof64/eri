# SPDX-License-Identifier: MPL-2.0
"""The ONLY place of ERI Mail that changes a mailbox (SPEC §941.7). Reached through `write/actions.py`, nothing else imports the
provider writers. Everything outside this package is read only, and a source scan keeps it so."""

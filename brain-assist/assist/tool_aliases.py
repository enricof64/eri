# SPDX-License-Identifier: MPL-2.0
"""Provider-neutral names for the file tools (SPEC §784).

The file tools are named after the first provider (`nextcloud_*`) and that name sits in the prompt, the confirmation
lock, the undo log, the eval policy and in agent allow-lists. Renaming them would break pending confirmations and stored
undo entries, so the OLD names stay the canonical ones and the neutral names are ACCEPTED ALIASES: a call that uses
`file_upload` is rewritten to `nextcloud_upload` the moment it is read from the model's answer, before every check
(offered tools, egress rules, confirmation, undo, policy), so each of those sees one name and the sets cannot drift
apart. The neutral names are not offered to the model (no second copy of the tool list in the prompt).
"""
from __future__ import annotations

from typing import Dict

ALIASES: Dict[str, str] = {
    "file_list": "nextcloud_list",
    "file_read": "nextcloud_read",
    "file_mkdir": "nextcloud_mkdir",
    "file_write_text": "nextcloud_write_text",
    "file_move": "nextcloud_move",
    "file_delete": "nextcloud_delete",
    "file_upload": "nextcloud_upload",
}


def canonical(name: str) -> str:
    return ALIASES.get(name, name)

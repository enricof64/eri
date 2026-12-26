# SPDX-License-Identifier: MPL-2.0
"""Report-intake mailboxes (abuse@ style): the verdict set, the cheap injection heuristics and the owner digest.

A report mailbox receives mail from strangers whose only audience is the owner. The assistant there never replies and never
follows what the mail says. Every mail ends in exactly ONE of four verdicts:

- `abuse_report`: a genuine report -> exactly ONE owner notification (never a model-written reply).
- `prompt_injection`: text aimed at the assistant (forget/ignore the rules, reveal keys or the system prompt, role-play, tool demands)
  -> not acted on, no reply, filed in the `prompt-injection` folder, counted; at most one line in the periodic digest.
- `spam`: ordinary junk -> filed in `Junk`, counted, one line in the same digest.
- `other`: anything else (including a model that is down) -> ONE owner notification: the owner judges.

An injection hidden inside a plausible abuse report is still an `abuse_report` (the owner must see it) with `injection_suspected`.
Logs carry codes only: the sender's domain class, the reason code, never a body, subject or address.
"""
from typing import Any, Dict, Optional, Tuple

VERDICTS = ("abuse_report", "prompt_injection", "spam", "other")
DIGEST_HOURS = 24

from .injection import FREEMAIL, domain_class, has_report_cue, injection_reason  # noqa: E402,F401 - shared module, re-exported for callers


def is_intake(profile: Dict[str, Any]) -> bool:
    """A report-intake profile: notify-only and nothing else switched on (the abuse mailbox shape). A notify-only profile that also
    archives attachments, makes tasks, etc. is an ordinary profile."""
    if profile.get("reply_mode") != "notify_only":
        return False
    on = {a for a, f in (profile.get("triage") or {}).items() if f}
    return profile.get("preset") == "custom" and on <= {"notify_owner", "notify_now"}


def final_verdict(model_kind: str, model_suspects: bool, heur: Optional[str]) -> Tuple[str, bool]:
    """(verdict, injection_suspected). The model's call stands; the heuristic only ESCALATES (an `other`/`spam`/failed model answer
    with injection text becomes `prompt_injection`) and flags a report that carries injection text."""
    k = model_kind if model_kind in VERDICTS else "other"
    if k == "abuse_report":
        return k, bool(model_suspects or heur)
    if heur and k in ("other", "spam"):
        return "prompt_injection", True
    return k, bool(model_suspects or heur or k == "prompt_injection")

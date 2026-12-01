# SPDX-License-Identifier: AGPL-3.0-only
"""The event-funnel golden set (docs/design/2026-11-15-event-funnel-triage.md).

The dataset is the design document's synthetic one (invented senders on
reserved `.example` names, no real mail), loaded from where it lives in the
repository so there is ONE copy. The tests run on a full checkout; a missing
folder is a failure, not a skip (a skipped regression test protects nothing).
"""
import importlib.util
import json
import pathlib

ASSETS = pathlib.Path(__file__).resolve().parents[2] / "docs" / "design" / "assets" / "event-funnel"


def dataset():
    assert (ASSETS / "dataset.py").is_file(), f"design assets not found at {ASSETS}"
    spec = importlib.util.spec_from_file_location("funnel_dataset", ASSETS / "dataset.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stage0_expected():
    return json.loads((ASSETS / "stage0_result.json").read_text())


# the keyword list and prefs the design's experiment used (stage0.py)
KW = ["urgente", "scadenza", "scade", "sospetta", "urgent", "deadline", "cancelled", "annullare", "ospedale"]
PREFS = {"important_keywords": KW, "vip_senders": [], "deny_senders": [],
         "infra_benign": ["test di notifica"], "infra_critical": ["disk almost full", "alarm"]}
OWN = ("me@example.org",)


def mail_headers(i):
    """Headers of dataset mail `i` as the stage-0 rules see them."""
    lab, lang, frm, subj, body, hdr, tag = dataset().MAILS[i]
    return {"from": frm, "subject": subj, **hdr}


def infra_payload(j):
    lab, lang, src, title, body, extra = dataset().INFRA[j]
    p = {"title": title, "output": body, "status": "failed", **extra}
    if src == "hc":
        p = {"event_type": extra.get("event_type", "down"), "job": title, "last_output": body,
             **{k: v for k, v in extra.items() if k != "event_type"}}
    elif src == "msg":
        p = {"title": title, "message": body, **extra}
    elif src == "diun":
        p = {"name": "diun", "status": "update", "output": body, **extra}
    elif src == "job":
        p = {"name": title, "status": "failed", "output": body, **extra}
    return p

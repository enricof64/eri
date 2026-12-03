# SPDX-License-Identifier: AGPL-3.0-only
"""The CLA check logic (.github/scripts/cla-check.py): who must agree, who counts as agreed."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("cla_check", ROOT / ".github/scripts/cla-check.py")
cla = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cla)

OWNER = "ownerlogin"
V = "1.0"


def pr(login="dev1", assoc="NONE", body="", utype="User"):
    return {"user": {"login": login, "type": utype}, "author_association": assoc, "body": body}


def commit(login):
    return {"author": {"login": login, "type": "User"} if login else None}


def comment(login, body, utype="User"):
    return {"user": {"login": login, "type": utype}, "body": body}


def signers(*names, version=V, exempt=()):
    return {"exempt": list(exempt), "signers": [{"login": n, "cla_version": version} for n in names]}


def miss(p, commits=(), comments=(), s=None):
    return cla.missing(p, list(commits), list(comments), s or signers(), OWNER, V)


def test_phrase_matching():
    for ok in ["I have read the CLA and agree", "  I have read the CLA and agree.  ",
               "thanks\nI have read the CLA and agree\nbye", "- [x] I have read the CLA and agree"]:
        assert cla.agreed(ok), ok
    for bad in ["- [ ] I have read the CLA and agree", "i have read the cla and agree",
                "I have read the CLA and agree to nothing", "I have read the CLA", "", None]:
        assert not cla.agreed(bad), bad


def test_outsider_must_agree():
    assert miss(pr()) == ["dev1"]
    assert miss(pr(), comments=[comment("dev1", cla.PHRASE)]) == []
    assert miss(pr(body="- [x] " + cla.PHRASE)) == []


def test_someone_else_cannot_agree_for_you():
    assert miss(pr(), comments=[comment("maintainer", cla.PHRASE)]) == ["dev1"]
    assert miss(pr(), comments=[comment("DEV1", cla.PHRASE, "Bot")]) == ["dev1"]


def test_owner_bots_and_trusted_are_never_blocked():
    assert miss(pr(OWNER)) == []
    assert miss(pr("OwnerLogin")) == []
    assert miss(pr("renovate[bot]", utype="Bot")) == []
    assert miss(pr("someone", utype="Bot")) == []
    assert miss(pr("colleague", assoc="COLLABORATOR")) == []
    assert miss(pr("colleague", assoc="MEMBER")) == []
    assert miss(pr(OWNER), commits=[commit(OWNER), commit(None)]) == []


def test_commit_author_who_is_not_the_pr_author_must_agree_too():
    assert miss(pr(OWNER), commits=[commit("dev2")]) == ["dev2"]
    assert miss(pr(OWNER), commits=[commit("dev2")], comments=[comment("dev2", cla.PHRASE)]) == []
    assert miss(pr("dev1"), commits=[commit("dev1"), commit("dev1")]) == ["dev1"]


def test_listed_signer_counts_only_for_the_current_version():
    assert miss(pr(), s=signers("dev1")) == []
    assert miss(pr(), s=signers("DEV1")) == []
    assert miss(pr(), s=signers("dev1", version="0.9")) == ["dev1"]


def test_exempt_list():
    assert miss(pr("friend"), s=signers(exempt=["Friend"])) == []


def test_record_adds_replaces_and_keeps_only_minimal_data():
    out = cla.record(signers("zed", version="0.9"), ["Zed", "amy"], V, "abc", "2026-12-03")
    assert [s["login"] for s in out["signers"]] == ["amy", "Zed"]
    assert all(set(s) == {"login", "date", "cla_version", "cla_sha256"} for s in out["signers"])
    assert out["signers"][1]["cla_version"] == V


def test_the_shipped_cla_and_list_are_consistent():
    text = (ROOT / "docs/legal/CLA.md").read_text()
    assert cla.cla_version(text) == "1.0"
    import json
    data = json.loads((ROOT / ".github/cla-signers.json").read_text())
    assert isinstance(data["signers"], list) and isinstance(data["exempt"], list)
    assert len(text.splitlines()) < 70  # "under about one page"

# SPDX-License-Identifier: MPL-2.0
"""Shared ownership: an external counterpart is a label owned by the author, never a person the system talks to. Structural guards: the shares modules import nothing that
can send (mail, push, http, sockets, notification hooks) and a share row has no field for a contact."""
import dataclasses
import pathlib
import re

from finance_agent.shares.model import Item, Share

ROOT = pathlib.Path(__file__).resolve().parent.parent / "finance_agent"
FILES = sorted((ROOT / "shares").glob("*.py")) + [ROOT / "view" / "shares_routes.py"]
FORBIDDEN = re.compile(r"^\s*(?:import|from)\s+(?:httpx|requests|urllib|smtplib|email|socket|aiohttp|asyncio\.subprocess|subprocess)\b|notify|push_|webhook|ntfy", re.M)


def test_the_shares_code_cannot_send_anything():
    for f in FILES:
        hits = [m.group(0).strip() for m in FORBIDDEN.finditer(f.read_text())]
        assert not hits, (f.name, hits)


def test_a_share_has_no_field_for_contact_details():
    names = {f.name for f in dataclasses.fields(Share)} | {f.name for f in dataclasses.fields(Item)}
    assert not names & {"email", "phone", "address", "contact", "url", "link", "token", "invite"}
    assert "label" in names                                         # a free label, optional, and nothing else about the person

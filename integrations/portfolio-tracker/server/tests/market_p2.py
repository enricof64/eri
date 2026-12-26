# SPDX-License-Identifier: MPL-2.0
"""Helpers for the market registry/adapter tests (SPEC 942, slice P2): mocked HTTP only, invented fixtures."""
import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent.market import core

FIX = Path(__file__).parent / "fixtures" / "market_p2"
KEY = "SECRETKEY-abc123-DO-NOT-LEAK"


def run(c):
    return asyncio.run(c)


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class Net:
    """A scripted network: `routes` is a list of (predicate(request) -> bool, response factory)."""

    def __init__(self):
        self.requests = []
        self.script = []              # list of callables(request) -> httpx.Response, consumed in order, last repeats
        self.fixed = None

    def reply(self, *responses):
        self.script = list(responses)
        return self

    def __call__(self, request):
        self.requests.append(request)
        if self.script:
            r = self.script.pop(0) if len(self.script) > 1 else self.script[0]
            return r(request) if callable(r) else r
        raise httpx.ConnectError("no route", request=request)


def ok(text, status=200):
    return httpx.Response(status, text=text)


def install(net: Net) -> core.MarketHttp:
    h = core.MarketHttp(core.Cache(":memory:"), transport=httpx.MockTransport(net), backoff=0.0)
    core.set_http(h)
    return h


@pytest.fixture(autouse=True)
def hosts_reset():
    before = set(core._EXTRA_HOSTS)
    yield
    core._EXTRA_HOSTS.clear()
    core._EXTRA_HOSTS.update(before)


def key_file(tmp_path, name="k", value=KEY, mode=0o600) -> str:
    p = tmp_path / name
    p.write_text(value + "\n", encoding="utf-8")
    p.chmod(mode)
    return str(p)


def whole(request) -> str:
    """Everything an observer of the wire (and of our logs) could see of the request except the secret header."""
    return f"{request.method} {request.url}"

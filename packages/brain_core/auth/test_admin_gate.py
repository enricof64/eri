# SPDX-License-Identifier: MPL-2.0
import pytest
from fastapi import HTTPException

from brain_core.auth import admin_gate as g
from brain_core.auth.actor import ActorResolver, AuthConfig
from brain_core.auth.test_auth import ADMIN_TOKEN, reader


def res():
    return ActorResolver(reader, config=AuthConfig(admin_token=ADMIN_TOKEN))


H = {"x-admin-token": ADMIN_TOKEN}


def test_source_classes():
    assert g.source_class({}, "127.0.0.1") == "private"
    assert g.source_class({}, "172.20.0.5") == "private"
    assert g.source_class({}, "100.88.1.2") == "private"  # overlay VPN
    assert g.source_class({}, "8.8.8.8") == "public"
    assert g.source_class({}, "") == "unknown"
    assert g.source_class({}, "::ffff:192.168.1.4") == "private"
    assert g.source_class({}, "fd00::1") == "private"


def test_one_public_hop_is_enough():
    h = {"x-forwarded-for": "192.168.1.5, 8.8.8.8"}  # forged private first hop, real client appended
    assert g.source_class(h, "172.20.0.2") == "public"
    assert g.source_class({"cf-connecting-ip": "1.1.1.1"}, "172.20.0.2") == "public"


def test_public_source_refused_even_with_the_right_secret():
    with pytest.raises(HTTPException) as e:
        res().resolve_headers(H, "/v1/x", peer="8.8.8.8")
    assert e.value.status_code == 403


def test_private_and_unknown_sources_pass():
    assert res().resolve_headers(H, "/v1/x", peer="192.168.1.20").is_admin
    assert res().resolve_headers(H, "/v1/x").is_admin  # headers-only caller: no invented refusal
    assert res().resolve_headers({**H, "x-forwarded-for": "10.0.0.4"}, "/v1/x", peer="172.18.0.3").is_admin


def test_flag_allows_public():
    assert not g.refuse_source({}, "8.8.8.8", {"BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC": "1"})
    assert g.refuse_source({}, "8.8.8.8", {})


def test_not_fresh_when_policy_on():
    assert g.counts_as_fresh({})
    assert g.counts_as_fresh({"ERI_REQUIRE_2FA": "garbage"})
    assert not g.counts_as_fresh({"ERI_REQUIRE_2FA": "admins"})
    assert not g.counts_as_fresh({"ERI_REQUIRE_2FA": "all"})


def test_log_use_is_ids_only(caplog):
    caplog.set_level("INFO")
    g._last_log = 0.0
    g.log_use("/v1/x", "private", now=1000.0)
    assert ADMIN_TOKEN not in caplog.text and "admin-token used path=/v1/x source=private" in caplog.text

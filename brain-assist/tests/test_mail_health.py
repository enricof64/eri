# SPDX-License-Identifier: MPL-2.0
"""The per-mailbox health a banner shows: derived from the sync state, so it clears itself. Invented data only."""
from assist.mailclient import service as V

NOW = 1_800_000_000.0


def test_a_good_recent_sync_is_ok():
    assert V.health_of("idle", "", NOW - 600, 0, NOW) == {"level": "ok", "code": "ok"}


def test_a_revoked_or_refused_login_is_an_error_with_its_own_code():
    assert V.health_of("error", "mail.needs_reauth", NOW - 100, 0, NOW) == {"level": "error", "code": "reauth"}
    assert V.health_of("error", "mail.login_failed", NOW - 100, 0, NOW) == {"level": "error", "code": "login_failed"}


def test_other_errors_warn_and_keep_the_stable_code():
    assert V.health_of("error", "mail.rate_limited", NOW - 100, 0, NOW) == {"level": "warn", "code": "mail.rate_limited"}


def test_no_good_sync_for_six_hours_is_stale_but_a_running_sync_is_not():
    assert V.health_of("idle", "", NOW - 6 * 3600 - 1, 0, NOW)["code"] == "stale"
    assert V.health_of("idle", "", NOW - 6 * 3600 + 60, 0, NOW)["code"] == "ok"
    assert V.health_of("syncing", "", NOW - 9 * 3600, 0, NOW)["code"] == "ok"
    assert V.health_of("idle", "", 0.0, 0, NOW)["code"] == "ok"           # never synced: nothing to call stale yet


def test_unreadable_messages_are_an_info_with_the_count():
    assert V.health_of("idle", "", NOW - 60, 3, NOW) == {"level": "info", "code": "gaps", "count": 3}


def test_the_status_carries_it_and_the_next_good_sync_clears_it(tmp_path, monkeypatch):
    import base64, os, secrets
    from assist.mailclient import store as S
    kf = tmp_path / "key"
    kf.write_text("# k\n" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    for k, v in (("MAIL_STORE_ALLOW_ROOTFS", "1"), ("MAIL_STORE_MIN_FREE_GB", "0"), ("MAIL_STORE_KEY_FILE", str(kf)),
                 ("MAIL_STORE_DIR", str(tmp_path / "store"))):
        monkeypatch.setenv(k, v)
    st = S.MailStore("erin", "box")
    st.set_state(state="error", error="mail.needs_reauth")
    assert V.status_of(st, now=NOW)["health"]["code"] == "reauth"
    st.set_state(state="idle", error="", last_sync=str(int(NOW)), last_ok=str(int(NOW)))
    assert V.status_of(st, now=NOW)["health"]["code"] == "ok"

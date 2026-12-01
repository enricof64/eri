# SPDX-License-Identifier: AGPL-3.0-only
"""server_texts: every key has en/it/fr with the same placeholders; `it` keeps the old wording."""
import re

import pytest

from assist import server_texts as st

PH = re.compile(r"\{(\w+)\}")


@pytest.mark.parametrize("key", sorted(st.TEXTS))
def test_languages_and_placeholders(key):
    d = st.TEXTS[key]
    assert {"it", "en", "fr"} <= set(d)
    assert {frozenset(PH.findall(d[c])) for c in ("it", "en", "fr")} == {frozenset(PH.findall(d["it"]))}


def test_language_choice(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "it")
    assert st.t("ci_yes") == "✅ Segnato, grazie."
    assert st.t("ci_yes", "en") == "✅ Noted, thanks."
    assert st.t("bd_line", name="Erin", age=st.t("bd_age", age=40)) == "Oggi compie gli anni Erin (40 anni)."
    monkeypatch.setenv("ASSIST_LANG", "en")
    assert st.t("ci_yes") == "✅ Noted, thanks."
    assert st.t("ci_yes", "xx") == "✅ Noted, thanks."

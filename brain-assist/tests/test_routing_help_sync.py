# SPDX-License-Identifier: AGPL-3.0-only
"""La guida «Come ragiona ERI» dell'app elenca le frasi che fanno ragionare il
server: devono essere ESATTAMENTE quelle della regex `DEEP` di router.py.
Se si cambia una delle due, questo test lo dice prima che la guida menta."""
import re
from pathlib import Path

import pytest
from assist.router import DEEP, route

KT = (Path(__file__).resolve().parents[2] / "apps/brain-android/core/assist/src/commonMain/kotlin/"
      "io/github/enricof64/eri/shared/assist/local/TierRouter.kt")


def _kotlin_server_phrases() -> list:
    src = KT.read_text(encoding="utf-8")
    m = re.search(r"val serverThinkingPhrases: List<String> = listOf\((.*?)\)", src, re.DOTALL)
    assert m, "serverThinkingPhrases non trovata in TierRouter.kt"
    return re.findall(r'"([^"]+)"', m.group(1))


def _server_phrases() -> list:
    inner = re.search(r"\(\?:(.*)\)$", DEEP.pattern).group(1)
    return inner.split("|")


@pytest.mark.skipif(not KT.exists(), reason="app Android non presente in questo checkout")
def test_app_help_lists_exactly_the_server_deep_phrases():
    assert sorted(_kotlin_server_phrases()) == sorted(_server_phrases())


@pytest.mark.skipif(not KT.exists(), reason="app Android non presente in questo checkout")
def test_each_listed_phrase_escalates_on_server():
    for p in _kotlin_server_phrases():
        assert route(f"{p.capitalize()}: conviene il mutuo fisso?").deep, p
    assert not route("che tempo fa domani?").deep

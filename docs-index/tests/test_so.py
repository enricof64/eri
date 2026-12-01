# SPDX-License-Identifier: AGPL-3.0-only
from conftest import so_html
from docs_index.so import page_to_unit, parse_so_page, parse_date, tag_language
from datetime import date


def test_tag_language_matches_base_and_dash_variants():
    assert tag_language("kotlin") == "kotlin" and tag_language("kotlin-coroutines") == "kotlin"
    assert tag_language("git-rebase") == "git" and tag_language("github") is None
    assert tag_language("python-3.x") == "python" and tag_language("ktor-client") == "ktor"
    assert tag_language("oracle-database") is None and tag_language("jetpack-compose") == "kotlin"


def test_parse_date_formats():
    assert parse_date("asked Feb 21 '18 at 09:24") == date(2018, 2, 21)
    assert parse_date("answered Mar 3, 2023 at 8:00") == date(2023, 3, 3)
    assert parse_date("2018-02-21T10:19:13.360") == date(2018, 2, 21)


def _page(**kw):
    ans = kw.pop("answers", [("11", 0, False, "Ann", "<p>Use <code>x</code>.</p>", "Feb 22 '18 at 10:00")])
    return parse_so_page(so_html(kw.pop("qid", "1"), kw.pop("title", "How to X"), kw.pop("tags", ["kotlin"]),
                                 "<p>question body</p>", ans, **kw), "questions/1/how")


def test_filter_accepted_or_score_ge_5():
    assert not _page().passes()
    assert _page(answers=[("11", 1, True, "Ann", "<p>a</p>", "Feb 22 '18 at 10:00")]).passes()
    assert _page(answers=[("11", 5, False, "Ann", "<p>a</p>", "Feb 22 '18 at 10:00")]).passes()
    assert not _page(answers=[("11", 4, False, "Ann", "<p>a</p>", "Feb 22 '18 at 10:00")]).passes()


def test_unit_best_answer_licence_author_hot():
    p = _page(answers=[("11", 40, False, "Low", "<p>second</p>", "Feb 22 '18 at 10:00"),
                       ("12", 12, True, "Acc", "<p>accepted <code>y()</code></p>", "Jun 1 '20 at 10:00")])
    u = page_to_unit(p)
    assert u["author"] == "Acc" and u["accepted"] == 1 and u["answer_id"] == "12"
    assert u["licence"] == "CC BY-SA 4.0" and u["hot"] == 1 and u["year"] == 2020
    assert "A2 (+40)" in u["text"]                       # a second answer with score >= 20 is included
    assert "`y()`" in u["text"]


def test_old_post_is_cc_by_sa_3():
    u = page_to_unit(_page(answers=[("11", 9, True, "Old", "<p>a</p>", "Mar 3 '12 at 10:00")]))
    assert u["licence"] == "CC BY-SA 3.0"


def test_not_a_question_page():
    assert parse_so_page("<html><body><p>hi</p></body></html>") is None

"""Tests for the quality loop module (SPEC §111)."""
import asyncio
import os

import pytest

from assist import config, quality


def _env(monkeypatch, **env):
    """Set environment variables and reset config."""
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.reset()


class TestBigRequest:
    """Test big_request heuristic."""

    def test_empty_text_returns_false(self):
        assert quality.big_request("") is False
        assert quality.big_request("   ") is False

    def test_two_distinct_words_returns_true(self):
        assert quality.big_request("fammi un piano completo e dettagliato") is True

    def test_one_word_short_text_returns_false(self):
        assert quality.big_request("piano") is False

    def test_one_word_long_text_returns_true(self):
        text = "piano " + "x " * 100
        assert quality.big_request(text) is True

    def test_short_text_with_one_word_below_hint_min_chars_returns_false(self, monkeypatch):
        _env(monkeypatch, QUALITY_HINT_MIN_CHARS="150")
        text = "piano della casa"  # ~16 chars
        assert quality.big_request(text) is False

    def test_wildcard_matching(self):
        # "pianific*" should match "pianificazione", "piano" matches exactly
        assert quality.big_request("come pianificazione e piano per il progetto") is True

    def test_custom_hint_words_from_env(self, monkeypatch):
        _env(monkeypatch, QUALITY_HINT_WORDS="app scanner , analizza")
        # "app scanner" and "analizza" are two distinct words
        assert quality.big_request("un'app scanner Android che analizza testo") is True

    def test_case_insensitive(self):
        # "report" and "in dettaglio" should match in uppercase
        assert quality.big_request("fai un REPORT IN DETTAGLIO") is True


class TestHintBlock:
    """Test hint_block function."""

    def test_hint_disabled_returns_empty(self, monkeypatch):
        _env(monkeypatch, QUALITY_HINT="0")
        assert quality.hint_block("fammi un piano completo") == ""

    def test_hint_enabled_for_big_request(self, monkeypatch):
        _env(monkeypatch, QUALITY_HINT="1")
        text = "fammi un piano completo e dettagliato"
        result = quality.hint_block(text)
        assert result == quality.HINT_BLOCK

    def test_hint_disabled_for_small_request(self, monkeypatch):
        _env(monkeypatch, QUALITY_HINT="1")
        assert quality.hint_block("che ore sono?") == ""
        assert quality.hint_block("piano terra") == ""


class TestUserTexts:
    """Test user_texts extraction."""

    def test_skip_assistant_messages(self):
        history = [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "reply"},
            {"role": "user", "content": "second"},
        ]
        result = quality.user_texts(history)
        assert result == ["first", "second"]

    def test_skip_non_string_content(self):
        history = [
            {"role": "user", "content": "text"},
            {"role": "user", "content": [{"type": "image"}]},
        ]
        result = quality.user_texts(history)
        assert result == ["text"]

    def test_skip_long_job_note(self):
        history = [
            {"role": "user", "content": "normal message"},
            {"role": "user", "content": "Lavoro lungo · subtask 1"},
        ]
        result = quality.user_texts(history)
        assert result == ["normal message"]

    def test_skip_blank_messages(self):
        history = [
            {"role": "user", "content": "text"},
            {"role": "user", "content": "   "},
        ]
        result = quality.user_texts(history)
        assert result == ["text"]

    def test_append_current_if_non_blank(self):
        history = [{"role": "user", "content": "first"}]
        result = quality.user_texts(history, current="second")
        assert result == ["first", "second"]

    def test_not_append_current_if_duplicate_of_last(self):
        history = [{"role": "user", "content": "first"}]
        result = quality.user_texts(history, current="first")
        assert result == ["first"]

    def test_keep_last_n(self):
        history = [{"role": "user", "content": f"msg{i}"} for i in range(20)]
        result = quality.user_texts(history, n=5)
        assert len(result) == 5
        assert result[0] == "msg15"

    def test_clip_to_chars(self):
        history = [{"role": "user", "content": "x" * 3000}]
        result = quality.user_texts(history, chars=100)
        assert len(result[0]) == 100


class TestParseLedger:
    """Test parse_ledger function."""

    def test_valid_json_with_requirements(self):
        raw = '{"requirements": [{"req": "app scanner", "weight": "normal", "quote": "scanner per Android"}]}'
        result = quality.parse_ledger(raw)
        assert len(result) == 1
        assert result[0]["req"] == "app scanner"

    def test_upgrade_weight_on_focus_quote(self):
        raw = '{"requirements": [{"req": "feature", "weight": "normal", "quote": "il vero focus"}]}'
        result = quality.parse_ledger(raw)
        assert result[0]["weight"] == "high"

    def test_upgrade_weight_on_uppercase(self):
        raw = '{"requirements": [{"req": "feature", "weight": "normal", "quote": "IMPORTANTE sempre"}]}'
        result = quality.parse_ledger(raw)
        assert result[0]["weight"] == "high"

    def test_dedupe_by_req_lowercase(self):
        raw = '{"requirements": [' \
              '{"req": "feature", "weight": "normal", "quote": "x"},' \
              '{"req": "Feature", "weight": "high", "quote": "y"}' \
              ']}'
        result = quality.parse_ledger(raw)
        assert len(result) == 1

    def test_cap_max_n(self):
        raw = '{"requirements": [' + \
              ",".join(f'{{"req": "req{i}", "weight": "normal", "quote": "q"}}' for i in range(20)) + \
              ']}'
        result = quality.parse_ledger(raw, max_n=5)
        assert len(result) == 5

    def test_garbage_returns_empty_list(self):
        assert quality.parse_ledger("not json") == []
        assert quality.parse_ledger("{not: valid json}") == []
        assert quality.parse_ledger("") == []

    def test_skip_items_without_req(self):
        raw = '{"requirements": [' \
              '{"req": "", "weight": "normal", "quote": "x"},' \
              '{"req": "valid", "weight": "normal", "quote": "y"}' \
              ']}'
        result = quality.parse_ledger(raw)
        assert len(result) == 1
        assert result[0]["req"] == "valid"

    def test_collapse_whitespace_in_req(self):
        raw = '{"requirements": [{"req": "app  scanner   Android", "weight": "normal", "quote": ""}]}'
        result = quality.parse_ledger(raw)
        assert result[0]["req"] == "app scanner Android"


class TestParseReview:
    """Test parse_review function."""

    def test_valid_review_json(self):
        raw = '{"coverage": [{"req": "app", "where": "section 1", "status": "ok"}], "gaps": []}'
        result = quality.parse_review(raw)
        assert result is not None
        assert len(result["coverage"]) == 1
        assert result["coverage"][0]["status"] == "ok"

    def test_invalid_status_defaults_to_partial(self):
        raw = '{"coverage": [{"req": "app", "where": "x", "status": "unknown"}], "gaps": []}'
        result = quality.parse_review(raw)
        assert result["coverage"][0]["status"] == "partial"

    def test_gaps_weight_normalized(self):
        raw = '{"coverage": [], "gaps": [{"issue": "missing", "weight": "normal", "fix": "add"}]}'
        result = quality.parse_review(raw)
        assert result["gaps"][0]["weight"] == "normal"

    def test_garbage_returns_none(self):
        assert quality.parse_review("not json") is None
        assert quality.parse_review("") is None

    def test_skip_items_without_req_or_issue(self):
        raw = '{"coverage": [{"req": "", "where": "x", "status": "ok"}], "gaps": []}'
        result = quality.parse_review(raw)
        assert result is None or len(result.get("coverage", [])) == 0


class TestNeedsRevision:
    """Test needs_revision function."""

    def test_high_gap_returns_true(self):
        review = {
            "coverage": [],
            "gaps": [{"issue": "missing", "weight": "high", "fix": "add"}],
        }
        ledger = []
        assert quality.needs_revision(review, ledger) is True

    def test_high_req_unmatched_returns_true(self):
        review = {"coverage": [], "gaps": []}
        ledger = [{"req": "feature", "weight": "high", "quote": "x"}]
        assert quality.needs_revision(review, ledger) is True

    def test_high_req_partial_returns_true(self):
        review = {
            "coverage": [{"req": "feature", "where": "x", "status": "partial"}],
            "gaps": [],
        }
        ledger = [{"req": "feature", "weight": "high", "quote": "x"}]
        assert quality.needs_revision(review, ledger) is True

    def test_high_req_ok_returns_false(self):
        review = {
            "coverage": [{"req": "feature", "where": "x", "status": "ok"}],
            "gaps": [],
        }
        ledger = [{"req": "feature", "weight": "high", "quote": "x"}]
        assert quality.needs_revision(review, ledger) is False

    def test_normal_gaps_ok_returns_false(self):
        review = {
            "coverage": [{"req": "feature", "where": "x", "status": "ok"}],
            "gaps": [{"issue": "minor", "weight": "normal", "fix": "add"}],
        }
        ledger = [{"req": "feature", "weight": "normal", "quote": "x"}]
        assert quality.needs_revision(review, ledger) is False


class TestSplitRevision:
    """Test split_revision function."""

    def test_extract_json_block(self):
        raw = "Document text\n\n```json\n{\"coverage\": [{\"req\": \"app\", \"where\": \"intro\", \"status\": \"ok\"}]}\n```"
        doc, cov = quality.split_revision(raw)
        assert "Document text" in doc
        assert len(cov) == 1 and cov[0]["req"] == "app"

    def test_no_json_block_returns_full_doc(self):
        raw = "Just document text"
        doc, cov = quality.split_revision(raw)
        assert doc == "Just document text"
        assert cov is None

    def test_unwrap_markdown_fence(self):
        raw = "```markdown\n# Doc\n```\n\n```json\n{\"coverage\": []}\n```"
        doc, cov = quality.split_revision(raw)
        assert doc == "# Doc"

    def test_last_fence_wins(self):
        raw = "```json\n{\"coverage\": [{\"req\": \"old\", \"where\": \"x\", \"status\": \"ok\"}]}\n```\nMore text\n```json\n{\"coverage\": [{\"req\": \"new\", \"where\": \"y\", \"status\": \"ok\"}]}\n```"
        doc, cov = quality.split_revision(raw)
        # Last fence should have "new" requirement
        assert len(cov) == 1 and cov[0]["req"] == "new"


class TestCoverageTable:
    """Test coverage_table function."""

    def test_empty_ledger_returns_empty_string(self):
        result = quality.coverage_table([], None)
        assert result == ""

    def test_basic_table_generation(self):
        ledger = [
            {"req": "app scanner", "weight": "normal", "quote": "x"},
        ]
        coverage = [
            {"req": "app scanner", "where": "section 1", "status": "ok"},
        ]
        result = quality.coverage_table(ledger, coverage)
        assert "Richieste coperte" in result
        assert "app scanner" in result
        assert "✅" in result

    def test_high_weight_prefixed_with_star(self):
        ledger = [
            {"req": "core feature", "weight": "high", "quote": "x"},
        ]
        coverage = None
        result = quality.coverage_table(ledger, coverage)
        assert "★ core feature" in result

    def test_unmatched_gets_warning_icon(self):
        ledger = [
            {"req": "feature", "weight": "normal", "quote": "x"},
        ]
        result = quality.coverage_table(ledger, None)
        assert "⚠️" in result

    def test_pipe_escaping(self):
        ledger = [
            {"req": "feature|option", "weight": "normal", "quote": "x"},
        ]
        coverage = [
            {"req": "feature|option", "where": "section|part", "status": "ok"},
        ]
        result = quality.coverage_table(ledger, coverage)
        # Pipes should be replaced with /
        assert "feature/option" in result
        assert "section/part" in result


@pytest.mark.asyncio
async def test_extract_ledger_with_mock_llm(monkeypatch):
    """Test extract_ledger with mocked LLM."""
    _env(monkeypatch, QUALITY_LOOP="1")

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        return {
            "message": {
                "content": '{"requirements": [{"req": "feature", "weight": "normal", "quote": ""}]}'
            }
        }

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    result = await quality.extract_ledger(["user text"])
    assert len(result) == 1
    assert result[0]["req"] == "feature"


@pytest.mark.asyncio
async def test_extract_ledger_empty_texts_returns_empty(monkeypatch):
    """Test extract_ledger with empty texts."""
    _env(monkeypatch, QUALITY_LOOP="1")
    result = await quality.extract_ledger([])
    assert result == []


@pytest.mark.asyncio
async def test_extract_ledger_llm_error_returns_empty(monkeypatch):
    """Test extract_ledger handles LLM errors gracefully."""
    _env(monkeypatch, QUALITY_LOOP="1")

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        raise quality.ApiError(500, "test_error", "error")

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    result = await quality.extract_ledger(["user text"])
    assert result == []


@pytest.mark.asyncio
async def test_review_with_mock_llm(monkeypatch):
    """Test review with mocked LLM."""
    _env(monkeypatch, QUALITY_LOOP="1")

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        return {
            "message": {
                "content": '{"coverage": [{"req": "app", "where": "section", "status": "ok"}], "gaps": []}'
            }
        }

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    ledger = [{"req": "app scanner", "weight": "normal", "quote": ""}]
    result = await quality.review("Draft document", ledger, "piano")
    assert result is not None
    assert len(result["coverage"]) == 1


@pytest.mark.asyncio
async def test_revise_truncated_response(monkeypatch):
    """Test revise when LLM returns truncated response."""
    _env(monkeypatch, QUALITY_LOOP="1")

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        return {"message": {"content": "short"}, "finish_reason": "length"}

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    ledger = [{"req": "feature", "weight": "normal", "quote": ""}]
    review = {"coverage": [], "gaps": [{"issue": "missing", "weight": "normal", "fix": "add"}]}
    doc, cov = await quality.revise("x" * 1000, review, ledger, "piano")
    # Should return empty due to finish_reason == "length"
    assert doc == ""
    assert cov is None


@pytest.mark.asyncio
async def test_revise_too_short(monkeypatch):
    """Test revise when output is too short."""
    _env(monkeypatch, QUALITY_LOOP="1")

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        # Return something that is less than 60% of original draft
        return {"message": {"content": "x" * 100}}

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    ledger = [{"req": "feature", "weight": "normal", "quote": ""}]
    review = {"coverage": [], "gaps": [{"issue": "missing", "weight": "normal", "fix": "add"}]}
    doc, cov = await quality.revise("x" * 1000, review, ledger, "piano")
    # Should return empty due to length check
    assert doc == ""
    assert cov is None


@pytest.mark.asyncio
async def test_improve_no_loop_returns_draft(monkeypatch):
    """Test improve when QUALITY_LOOP is disabled."""
    _env(monkeypatch, QUALITY_LOOP="0")

    draft = "Draft document"
    ledger = [{"req": "feature", "weight": "normal", "quote": ""}]
    result_doc, record = await quality.improve(draft, ledger, "piano")

    assert result_doc == draft
    assert record["calls"] == 0
    assert record["revised"] is False


@pytest.mark.asyncio
async def test_improve_no_review_returns_draft(monkeypatch):
    """Test improve when QUALITY_REVIEW is disabled."""
    _env(monkeypatch, QUALITY_LOOP="1", QUALITY_REVIEW="0")

    draft = "Draft document"
    ledger = [{"req": "feature", "weight": "normal", "quote": ""}]
    result_doc, record = await quality.improve(draft, ledger, "piano")

    assert result_doc == draft
    assert record["calls"] == 0


@pytest.mark.asyncio
async def test_improve_already_reviewed_returns_draft(monkeypatch):
    """Test improve when draft already contains review table."""
    _env(monkeypatch, QUALITY_LOOP="1", QUALITY_REVIEW="1")

    draft = "Draft document\n## Richieste coperte\nTable"
    ledger = [{"req": "feature", "weight": "normal", "quote": ""}]
    result_doc, record = await quality.improve(draft, ledger, "piano")

    assert result_doc == draft
    assert record["calls"] == 0


@pytest.mark.asyncio
async def test_improve_full_flow_no_revision(monkeypatch):
    """Test improve with review but no revision needed."""
    _env(monkeypatch, QUALITY_LOOP="1", QUALITY_REVIEW="1")

    call_count = 0

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        nonlocal call_count
        call_count += 1
        return {
            "message": {
                "content": '{"coverage": [{"req": "app scanner", "where": "intro", "status": "ok"}], "gaps": []}'
            }
        }

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    draft = "This is a draft about app scanner."
    ledger = [{"req": "app scanner", "weight": "normal", "quote": "scanner"}]
    result_doc, record = await quality.improve(draft, ledger, "piano")

    assert record["calls"] == 1
    assert record["revised"] is False
    assert "Richieste coperte" in result_doc


@pytest.mark.asyncio
async def test_improve_full_flow_with_revision(monkeypatch):
    """Test improve with review and revision."""
    _env(monkeypatch, QUALITY_LOOP="1", QUALITY_REVIEW="1")

    call_count = 0

    async def mock_chat(messages, tools, model, max_tokens, timeout=None):
        nonlocal call_count
        call_count += 1

        # First call: review finds gap
        if call_count == 1:
            return {
                "message": {
                    "content": '{"coverage": [{"req": "app scanner", "where": "x", "status": "partial"}], "gaps": [{"issue": "missing detail", "weight": "high", "fix": "add more"}]}'
                }
            }
        # Second call: revision with updated coverage
        else:
            return {
                "message": {
                    "content": "Revised document with more detail.\n\n```json\n{\"coverage\": [{\"req\": \"app scanner\", \"where\": \"section\", \"status\": \"ok\"}]}\n```"
                }
            }

    monkeypatch.setattr(quality.llm, "chat", mock_chat)

    draft = "Original draft."
    ledger = [{"req": "app scanner", "weight": "high", "quote": "important"}]
    result_doc, record = await quality.improve(draft, ledger, "piano")

    assert record["calls"] == 2
    assert record["revised"] is True
    assert "Revised document" in result_doc
    assert "Richieste coperte" in result_doc

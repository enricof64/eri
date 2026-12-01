# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for research_report module."""
import pytest
from assist.research_report import (
    extract_messages, parse_note, REPORT_SECTIONS, report_messages,
    JUDGE, strip_judge, has_section, gaps_section, finish,
)
from assist.untrusted import OPEN_PREFIX, CLOSE


class TestExtractMessages:
    """Tests for extract_messages function."""

    def test_extract_messages_returns_system_and_user(self):
        """extract_messages returns [system, user] with correct roles."""
        system = "System prompt"
        topic = "Come coltivare una pianta"
        title = "Guida alle piante"
        url = "https://example.com/piante"
        text = "Innaffiare quando il terriccio è asciutto"
        result = extract_messages(system, topic, title, url, text, 1000)

        assert len(result) == 2
        assert result[0]["role"] == "system"
        assert result[0]["content"] == system
        assert result[1]["role"] == "user"

    def test_extract_messages_includes_topic(self):
        """User prompt includes the topic as Question."""
        topic = "Come coltivare una pianta"
        result = extract_messages("system", topic, "title", "url", "text", 1000)
        assert f"Question: {topic}" in result[1]["content"]

    def test_extract_messages_wraps_page_as_untrusted(self):
        """Page is wrapped as untrusted with marker."""
        title = "Test Title"
        url = "https://test.com"
        text = "Test content"
        result = extract_messages("system", "test", title, url, text, 1000)
        content = result[1]["content"]

        # Should contain the untrusted wrapper marker
        assert OPEN_PREFIX in content
        assert CLOSE in content
        assert url in content
        assert "Test content" in content

    def test_extract_messages_includes_limit(self):
        """User prompt mentions note_chars limit."""
        limit = 500
        result = extract_messages("system", "test", "title", "url", "text", limit)
        assert f"at most {limit} characters" in result[1]["content"]


class TestParseNote:
    """Tests for parse_note function."""

    def test_parse_note_niente_variants(self):
        """parse_note returns \"\" for NIENTE variants."""
        assert parse_note("NIENTE", 100) == ""
        assert parse_note("niente", 100) == ""
        assert parse_note("- niente.", 100) == ""
        assert parse_note("**NIENTE**", 100) == ""
        assert parse_note("- NIENTE -", 100) == ""

    def test_parse_note_empty(self):
        """parse_note returns \"\" for empty or whitespace."""
        assert parse_note("", 100) == ""
        assert parse_note("   ", 100) == ""
        assert parse_note(None, 100) == ""

    def test_parse_note_truncates_to_limit(self):
        """parse_note truncates text exceeding limit."""
        text = "a" * 200
        result = parse_note(text, 100)
        assert len(result) <= 100

    def test_parse_note_cuts_on_line_boundary(self):
        """parse_note prefers to cut at line boundary when beyond limit//2."""
        text = "Line 1\nLine 2\nLine 3"
        # With a limit that should force cutting at the newline
        result = parse_note(text, 10)
        # Should cut at or near the first newline
        assert len(result) <= 10
        assert "\n" not in result or result.count("\n") < 3

    def test_parse_note_keeps_short_text(self):
        """parse_note keeps text under limit unchanged."""
        text = "Short text"
        result = parse_note(text, 100)
        assert result == text

    def test_parse_note_strips_whitespace(self):
        """parse_note strips leading/trailing whitespace."""
        text = "  Some text  "
        result = parse_note(text, 100)
        assert result == "Some text"


class TestReportSections:
    """Tests for REPORT_SECTIONS constant."""

    def test_report_sections_tuple(self):
        """REPORT_SECTIONS is a tuple of four section names in Italian."""
        assert isinstance(REPORT_SECTIONS, tuple)
        assert len(REPORT_SECTIONS) == 4
        assert REPORT_SECTIONS[0] == "In breve"
        assert REPORT_SECTIONS[1] == "Dettagli"
        assert REPORT_SECTIONS[2] == "Conoscenza generale"
        assert REPORT_SECTIONS[3] == "Punti incerti"


class TestReportMessages:
    """Tests for report_messages function."""

    def test_report_messages_returns_system_and_user(self):
        """report_messages returns [system, user] with correct roles."""
        result = report_messages("system", "topic", "bundle", "2026-10-25", 3, 2000)
        assert len(result) == 2
        assert result[0]["role"] == "system"
        assert result[1]["role"] == "user"

    def test_report_messages_includes_date_and_topic(self):
        """User prompt includes data and topic."""
        result = report_messages("system", "Come coltivare orchidee", "bundle", "2026-10-25", 3, 2000)
        content = result[1]["content"]
        assert "Date: 2026-10-25" in content
        assert "Question: Come coltivare orchidee" in content

    def test_report_messages_includes_four_sections(self):
        """User prompt mentions the four section names."""
        result = report_messages("system", "topic", "bundle", "2026-10-25", 3, 2000)
        content = result[1]["content"]
        for section in REPORT_SECTIONS:
            assert section in content

    def test_report_messages_includes_bundle(self):
        """User prompt includes the bundle at the end."""
        bundle = "Test bundle content"
        result = report_messages("system", "topic", bundle, "2026-10-25", 3, 2000)
        assert bundle in result[1]["content"]

    def test_report_messages_weak_flag_header(self):
        """With weak=True, includes weak-evidence header."""
        result = report_messages("system", "topic", "bundle", "2026-10-25", 1, 2000, weak=True)
        content = result[1]["content"]
        assert "The evidence read is scarce or weak" in content
        assert "## Cosa manca" in content

    def test_report_messages_gaps(self):
        """With gaps, includes gaps list in user prompt."""
        gaps = ["frequenza in inverno", "varietà rare"]
        result = report_messages("system", "topic", "bundle", "2026-10-25", 3, 2000, gaps=gaps)
        content = result[1]["content"]
        assert "frequenza in inverno" in content
        assert "varietà rare" in content


class TestJudge:
    """Tests for JUDGE regex pattern."""

    def test_judge_matches_italian_patterns(self):
        """JUDGE matches Italian judge sentences."""
        assert JUDGE.search("Le prove non rispondono alla domanda.")
        assert JUDGE.search("Le fonti lette non rispondono.")
        assert JUDGE.search("le pagine non permettono di rispondere")
        assert JUDGE.search("Le prove non rispondono pienamente.")
        assert JUDGE.search("fonti insufficienti")

    def test_judge_matches_english_patterns(self):
        """JUDGE matches English judge sentences."""
        assert JUDGE.search("The evidence does not answer the question.")
        assert JUDGE.search("The sources do not fully answer.")

    def test_judge_case_insensitive(self):
        """JUDGE matches regardless of case."""
        assert JUDGE.search("LE PROVE NON RISPONDONO")
        assert JUDGE.search("THE EVIDENCE DOES NOT ANSWER")


class TestStripJudge:
    """Tests for strip_judge function."""

    def test_strip_judge_removes_matching_sentences(self):
        """strip_judge removes sentences matching JUDGE."""
        text = "Le prove non rispondono pienamente alla domanda. Annaffiare quando il terriccio è asciutto."
        result = strip_judge(text)
        assert "Le prove non rispondono" not in result
        assert "Annaffiare" in result

    def test_strip_judge_keeps_other_sentences(self):
        """strip_judge keeps sentences not matching JUDGE."""
        text = "Questa è una buona pratica. I risultati sono positivi."
        result = strip_judge(text)
        assert "buona pratica" in result
        assert "positivi" in result

    def test_strip_judge_handles_multiline(self):
        """strip_judge processes each line separately."""
        text = (
            "Le prove non rispondono.\n"
            "Innaffiare regolarmente.\n"
            "Non posso rispondere con queste fonti."
        )
        result = strip_judge(text)
        assert "Innaffiare" in result

    def test_strip_judge_keeps_blank_lines(self):
        """strip_judge preserves blank lines."""
        text = "Testo 1.\n\nTesto 2."
        result = strip_judge(text)
        assert "\n\n" in result


class TestHasSection:
    """Tests for has_section function."""

    def test_has_section_detects_markdown_heading(self):
        """has_section detects markdown headings."""
        report = "# In breve\nSome content"
        assert has_section(report, "In breve")

    def test_has_section_case_insensitive(self):
        """has_section is case-insensitive."""
        report = "## IN BREVE\nContent"
        assert has_section(report, "in breve")

    def test_has_section_various_heading_levels(self):
        """has_section works with all heading levels."""
        for level in range(1, 5):
            hashes = "#" * level
            report = f"{hashes} Test Section\nContent"
            assert has_section(report, "Test Section")

    def test_has_section_returns_false_when_not_found(self):
        """has_section returns False when heading not found."""
        report = "# Some Section\nContent"
        assert not has_section(report, "Other Section")


class TestGapsSection:
    """Tests for gaps_section function."""

    def test_gaps_section_with_gaps(self):
        """gaps_section includes provided gaps."""
        gaps = ["frequenza in inverno", "varietà rare"]
        result = gaps_section(gaps)
        assert "## Cosa manca" in result
        assert "frequenza in inverno" in result
        assert "varietà rare" in result

    def test_gaps_section_without_gaps(self):
        """gaps_section provides default when no gaps."""
        result = gaps_section([])
        assert "## Cosa manca" in result
        assert "Fonti più autorevoli e specifiche" in result

    def test_gaps_section_retry_offer(self):
        """gaps_section includes retry offer."""
        result = gaps_section(["test gap"])
        assert "Posso riprovare cercando" in result


class TestFinish:
    """Tests for finish function."""

    def test_finish_strips_judge(self):
        """finish removes judge sentences."""
        report = "Le prove non rispondono pienamente. Annaffiare quando asciutto."
        result = finish(report, [], False)
        assert "Le prove non rispondono" not in result
        assert "Annaffiare" in result

    def test_finish_adds_gaps_section_when_weak(self):
        """finish adds gaps section when weak=True."""
        report = "Una risposta."
        result = finish(report, [], weak=True)
        assert "## Cosa manca" in result

    def test_finish_adds_gaps_section_when_gaps_exist(self):
        """finish adds gaps section when gaps are provided."""
        report = "Una risposta."
        gaps = ["frequenza"]
        result = finish(report, gaps, weak=False)
        assert "## Cosa manca" in result
        assert "frequenza" in result

    def test_finish_no_gaps_section_when_exists(self):
        """finish does not duplicate existing Cosa manca section."""
        report = "Una risposta.\n\n## Cosa manca\n- Existing gap"
        gaps = ["new gap"]
        result = finish(report, gaps, weak=False)
        # Should not have two Cosa manca sections
        count = result.count("## Cosa manca")
        assert count == 1

    def test_finish_weak_evidence_shape(self):
        """finish handles weak evidence correctly (test from ticket)."""
        report = (
            "Le fonti lette non rispondono alla domanda. "
            "Annaffiare quando il terriccio è asciutto [1]."
        )
        gaps = ["frequenza in inverno"]
        result = finish(report, gaps, weak=True)

        # Judge sentence should be removed
        assert "Le fonti lette non rispondono" not in result
        # Citation should remain
        assert "[1]" in result
        # Cosa manca should be present
        assert "## Cosa manca" in result
        # Gap should be present
        assert "frequenza in inverno" in result
        # Retry offer should be present
        assert "Posso riprovare" in result

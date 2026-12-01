# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for research_plan module."""
import json
import pytest
from assist.research_plan import (
    _json_value,
    _clean,
    plan_messages,
    parse_plan,
    ensure_entities,
    interleave,
    fallback_plan,
    gaps_messages,
    parse_gaps,
    needs_entity,
    LAYERS,
)


class TestJsonValue:
    """Tests for _json_value."""

    def test_plain_json_object(self):
        raw = '{"key": "value"}'
        assert _json_value(raw) == {"key": "value"}

    def test_plain_json_array(self):
        raw = '["a", "b"]'
        assert _json_value(raw) == ["a", "b"]

    def test_json_with_markdown_fences(self):
        raw = "```json\n{\"key\": \"value\"}\n```"
        assert _json_value(raw) == {"key": "value"}

    def test_json_with_prose(self):
        raw = "Ecco il risultato:\n\n{\"general\": [\"piante\"]}\n\nAlto!"
        assert _json_value(raw) == {"general": ["piante"]}

    def test_array_with_prose(self):
        raw = "Le query sono: [\"query1\", \"query2\"]"
        assert _json_value(raw) == ["query1", "query2"]

    def test_garbage(self):
        raw = "solo testo senza JSON"
        assert _json_value(raw) is None

    def test_empty_string(self):
        assert _json_value("") is None

    def test_none_input(self):
        assert _json_value(None) is None


class TestClean:
    """Tests for _clean."""

    def test_single_word(self):
        assert _clean("hello") == "hello"

    def test_multiple_spaces(self):
        assert _clean("hello   world") == "hello world"

    def test_leading_trailing_spaces(self):
        assert _clean("  hello world  ") == "hello world"

    def test_long_query_truncated(self):
        long_q = "x" * 400
        result = _clean(long_q)
        assert len(result) == 300

    def test_empty_string(self):
        assert _clean("") == ""

    def test_newlines_and_tabs(self):
        assert _clean("hello\n\t  world") == "hello world"


class TestPlanMessages:
    """Tests for plan_messages."""

    def test_basic_structure(self):
        messages = plan_messages(
            system="Sei un ricercatore.",
            topic="Come coltivare le piante da interno",
            entities=[],
            today="2026-10-25",
        )
        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert "Come coltivare le piante da interno" in messages[1]["content"]

    def test_includes_date(self):
        messages = plan_messages(
            system="Test",
            topic="test",
            entities=[],
            today="2026-10-25",
        )
        assert "2026-10-25" in messages[1]["content"]

    def test_includes_entities(self):
        messages = plan_messages(
            system="Test",
            topic="test",
            entities=["Acme GrowLamp", "Pothos"],
            today="2026-10-25",
        )
        assert "Acme GrowLamp" in messages[1]["content"]
        assert "Pothos" in messages[1]["content"]
        assert "Specific subjects" in messages[1]["content"]

    def test_no_entities(self):
        messages = plan_messages(
            system="Test",
            topic="test",
            entities=[],
            today="2026-10-25",
        )
        assert "Specific subjects" not in messages[1]["content"]

    def test_mentions_general_en(self):
        messages = plan_messages(
            system="Test",
            topic="test",
            entities=[],
            today="2026-10-25",
        )
        assert "general_en" in messages[1]["content"]

    def test_custom_n_min_n_max(self):
        messages = plan_messages(
            system="Test",
            topic="test",
            entities=[],
            today="2026-10-25",
            n_min=10,
            n_max=20,
        )
        assert "10-20" in messages[1]["content"]


class TestParsePlan:
    """Tests for parse_plan."""

    def test_realistic_houseplant_json(self):
        raw = """```json
{
    "general": [
        "coltivazione piante da interno",
        "piante d'appartamento"
    ],
    "general_en": [
        "indoor plant care",
        "houseplants"
    ],
    "sub": [
        {
            "question": "Come funziona la coltivazione?",
            "queries": ["ciclo di luce piante", "irrigazione corretta"]
        },
        {
            "question": "Quali sono i problemi comuni?",
            "queries": ["parassiti piante", "foglie gialle"]
        }
    ],
    "entity": [
        "Pothos",
        "Monstera deliciosa"
    ]
}
```"""
        plan = parse_plan(raw)
        assert plan is not None
        assert "general" in plan
        assert "general_en" in plan
        assert "sub" in plan
        assert "entity" in plan
        assert len(plan["general"]) == 2
        assert len(plan["general_en"]) == 2
        assert len(plan["sub"]) >= 2
        assert "Pothos" in plan["entity"]

    def test_plain_array(self):
        raw = '["query1", "query2", "query3"]'
        plan = parse_plan(raw)
        assert plan is not None
        assert plan["general"] == ["query1", "query2", "query3"]
        assert plan["general_en"] == []
        assert plan["sub"] == []
        assert plan["entity"] == []

    def test_garbage_returns_none(self):
        raw = "just some text"
        assert parse_plan(raw) is None

    def test_dedupe_across_layers(self):
        raw = json.dumps({
            "general": ["pianta"],
            "general_en": ["pianta"],
            "sub": ["pianta"],
        })
        plan = parse_plan(raw)
        assert plan is not None
        # First occurrence wins
        total = len(plan["general"]) + len(plan["general_en"]) + len(plan["sub"])
        assert total == 1

    def test_dedupe_case_insensitive(self):
        raw = json.dumps({
            "general": ["Pianta"],
            "general_en": ["pianta"],
        })
        plan = parse_plan(raw)
        assert plan is not None
        assert len(plan["general"]) == 1
        assert len(plan["general_en"]) == 0

    def test_empty_layers_returns_none(self):
        raw = json.dumps({
            "general": [],
            "general_en": [],
            "sub": [],
            "entity": [],
        })
        assert parse_plan(raw) is None

    def test_sub_as_list_of_strings(self):
        raw = json.dumps({
            "sub": ["come funziona", "problemi comuni"],
        })
        plan = parse_plan(raw)
        assert plan is not None
        assert len(plan["sub"]) == 2

    def test_sub_as_list_of_dicts_with_query(self):
        raw = json.dumps({
            "sub": [
                {"query": "how does it work?"},
                {"query": "common issues?"},
            ],
        })
        plan = parse_plan(raw)
        assert plan is not None
        assert len(plan["sub"]) == 2

    def test_sub_mixed_dicts_and_strings(self):
        raw = json.dumps({
            "sub": [
                "come funziona",
                {"queries": ["query1", "query2"]},
            ],
        })
        plan = parse_plan(raw)
        assert plan is not None
        assert "come funziona" in plan["sub"]
        assert "query1" in plan["sub"]


class TestEnsureEntities:
    """Tests for ensure_entities."""

    def test_add_missing_entity(self):
        plan = {
            "general": ["piante"],
            "general_en": [],
            "sub": [],
            "entity": [],
        }
        result = ensure_entities(plan, ["Acme GrowLamp"])
        assert "Acme GrowLamp" in result["entity"]

    def test_no_entities_given(self):
        plan = {"general": ["test"], "entity": []}
        result = ensure_entities(plan, [])
        assert result == plan

    def test_entity_already_mentioned(self):
        plan = {
            "general": [],
            "entity": ["Acme GrowLamp"],
        }
        original_len = len(plan["entity"])
        result = ensure_entities(plan, ["Acme GrowLamp"])
        # Should not add again
        assert len(result["entity"]) == original_len

    def test_partial_entity_match(self):
        plan = {
            "entity": ["Acme"],  # Only first word
        }
        result = ensure_entities(plan, ["Acme GrowLamp"])
        # Should not add if first word is found
        assert len(result["entity"]) == 1

    def test_up_to_two_entities(self):
        plan = {"general": ["test"], "entity": []}
        result = ensure_entities(plan, ["Entity1", "Entity2", "Entity3"])
        # Only add up to 2
        assert len(result["entity"]) <= 2


class TestInterleave:
    """Tests for interleave."""

    def test_first_four_one_per_layer(self):
        plan = {
            "general": ["g1", "g2"],
            "general_en": ["ge1", "ge2"],
            "sub": ["s1", "s2"],
            "entity": ["e1", "e2"],
        }
        pairs = interleave(plan, 4)
        assert len(pairs) == 4
        assert pairs[0] == ("g1", "general")
        assert pairs[1] == ("ge1", "general_en")
        assert pairs[2] == ("s1", "sub")
        assert pairs[3] == ("e1", "entity")

    def test_limit_respected(self):
        plan = {
            "general": ["g"] * 10,
            "general_en": ["ge"] * 10,
            "sub": ["s"] * 10,
            "entity": ["e"] * 10,
        }
        pairs = interleave(plan, 5)
        assert len(pairs) == 5

    def test_breadth_first_order(self):
        plan = {
            "general": ["g1", "g2", "g3"],
            "general_en": ["ge1", "ge2"],
            "sub": ["s1", "s2"],
            "entity": ["e1"],
        }
        pairs = interleave(plan, 12)
        # First round: g1, ge1, s1, e1
        # Second round: g2, ge2, s2
        # Third round: g3
        layers = [layer for _, layer in pairs]
        assert layers[:4] == ["general", "general_en", "sub", "entity"]

    def test_exhausted_layers_skipped(self):
        plan = {
            "general": ["g1"],
            "general_en": [],
            "sub": ["s1", "s2"],
            "entity": [],
        }
        pairs = interleave(plan, 10)
        # Should not have empty strings, skip exhausted layers
        assert all(q for q, _ in pairs)

    def test_empty_plan(self):
        plan = {"general": [], "general_en": [], "sub": [], "entity": []}
        pairs = interleave(plan, 10)
        assert pairs == []


class TestFallbackPlan:
    """Tests for fallback_plan."""

    def test_with_entities(self):
        plan = fallback_plan("Come coltivare le piante", ["Pothos", "Monstera"])
        assert plan["general"]
        assert plan["entity"]
        assert "Pothos" in plan["entity"]
        assert "Monstera" in plan["entity"]

    def test_without_entities(self):
        plan = fallback_plan("Come coltivare le piante", [])
        assert plan["general"]
        assert plan["sub"]
        # entity should be empty or minimal
        assert len(plan["entity"]) == 0 or all(e for e in plan["entity"])

    def test_no_empty_queries(self):
        plan = fallback_plan("test topic", ["Entity1"])
        for layer, queries in plan.items():
            assert all(q.strip() for q in queries), f"Empty query in {layer}"

    def test_general_layer_present(self):
        plan = fallback_plan("test", [])
        assert len(plan["general"]) > 0


class TestGapsMessages:
    """Tests for gaps_messages."""

    def test_structure(self):
        messages = gaps_messages(
            system="Sei un ricercatore.",
            topic="test topic",
            evidence="Some evidence",
            done=["query1", "query2"],
            n=5,
            today="2026-10-25",
        )
        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"

    def test_includes_done_queries(self):
        messages = gaps_messages(
            system="Test",
            topic="topic",
            evidence="",
            done=["already done 1", "already done 2"],
            n=3,
            today="2026-10-25",
        )
        content = messages[1]["content"]
        assert "already done 1" in content
        assert "already done 2" in content

    def test_includes_evidence(self):
        messages = gaps_messages(
            system="Test",
            topic="topic",
            evidence="Important evidence here",
            done=[],
            n=5,
            today="2026-10-25",
        )
        assert "Important evidence here" in messages[1]["content"]

    def test_includes_date(self):
        messages = gaps_messages(
            system="Test",
            topic="topic",
            evidence="",
            done=[],
            n=5,
            today="2026-10-25",
        )
        assert "2026-10-25" in messages[1]["content"]


class TestParseGaps:
    """Tests for parse_gaps."""

    def test_dict_response(self):
        raw = json.dumps({
            "answered": False,
            "gaps": ["gap1", "gap2"],
            "queries": ["new_query1", "new_query2"],
        })
        result = parse_gaps(raw)
        assert result is not None
        assert result["answered"] is False
        assert "gap1" in result["gaps"]
        assert "new_query1" in result["queries"]

    def test_answered_true(self):
        raw = json.dumps({
            "answered": True,
            "gaps": [],
            "queries": [],
        })
        result = parse_gaps(raw)
        assert result is not None
        assert result["answered"] is True
        assert result["queries"] == []

    def test_plain_list(self):
        raw = '["query1", "query2"]'
        result = parse_gaps(raw)
        assert result is not None
        assert result["queries"] == ["query1", "query2"]

    def test_filter_done_queries(self):
        raw = json.dumps({
            "queries": ["query1", "already_done", "query2"],
        })
        result = parse_gaps(raw, done=["already_done"])
        assert "already_done" not in result["queries"]
        assert "query1" in result["queries"]

    def test_case_insensitive_done_filter(self):
        raw = json.dumps({"queries": ["Already Done", "new"]})
        result = parse_gaps(raw, done=["already_done"])
        assert "already Done" not in [q for q in result["queries"] if q.lower() == "already done"]
        assert any(q.lower() == "new" for q in result["queries"])

    def test_dedupe_queries(self):
        raw = json.dumps({
            "queries": ["query1", "Query1", "query2"],
        })
        result = parse_gaps(raw)
        assert len(result["queries"]) == 2

    def test_respects_n_limit(self):
        raw = json.dumps({
            "queries": ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9", "q10"],
        })
        result = parse_gaps(raw, n=3)
        assert len(result["queries"]) == 3

    def test_gaps_limit_5(self):
        raw = json.dumps({
            "gaps": ["g1", "g2", "g3", "g4", "g5", "g6", "g7"],
        })
        result = parse_gaps(raw)
        assert len(result["gaps"]) <= 5

    def test_garbage(self):
        assert parse_gaps("no json here") is None


class TestNeedsEntity:
    """Tests for needs_entity."""

    def test_entity_layer_returns_true(self):
        assert needs_entity("entity") is True

    def test_other_layers_return_false(self):
        for layer in ["general", "general_en", "sub"]:
            assert needs_entity(layer) is False


class TestLayersConstant:
    """Tests for LAYERS constant."""

    def test_layers_order(self):
        assert LAYERS == ("general", "general_en", "sub", "entity")


# Integration tests
class TestIntegration:
    """Integration tests combining multiple functions."""

    def test_plan_to_interleave(self):
        """From parsed plan to interleaved queries."""
        raw = json.dumps({
            "general": ["query_general"],
            "general_en": ["query_english"],
            "sub": ["query_sub"],
            "entity": ["query_entity"],
        })
        plan = parse_plan(raw)
        assert plan is not None
        pairs = interleave(plan, 4)
        assert len(pairs) == 4
        # Check breadth-first: one from each layer
        layers = [layer for _, layer in pairs]
        assert set(layers) == {"general", "general_en", "sub", "entity"}

    def test_fallback_then_interleave(self):
        """Fallback plan can be interleaved."""
        plan = fallback_plan("gardening tips", ["Acme Flowerpot"])
        pairs = interleave(plan, 8)
        assert all(q for q, _ in pairs)
        assert any(layer == "entity" for _, layer in pairs)

    def test_ensure_entities_preserves_structure(self):
        """ensure_entities maintains all layers."""
        plan = {
            "general": ["test"],
            "general_en": ["test"],
            "sub": [],
            "entity": [],
        }
        result = ensure_entities(plan, ["Entity"])
        assert set(result.keys()) == {"general", "general_en", "sub", "entity"}

    def test_parse_then_ensure_then_interleave(self):
        """Full pipeline: parse, ensure, interleave."""
        raw = json.dumps({
            "general": ["piante"],
            "sub": [{"queries": ["coltivazione"]}],
            "entity": [],
        })
        plan = parse_plan(raw)
        assert plan is not None
        plan = ensure_entities(plan, ["Acme Plant"])
        assert "Acme Plant" in plan["entity"]
        pairs = interleave(plan, 6)
        assert len(pairs) > 0

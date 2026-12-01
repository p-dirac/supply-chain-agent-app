"""Unit tests for app/agents/llm.py. Every test mocks the Ollama client
(app.agents.llm.get_llm) instead of hitting a real Ollama instance — no
network/model dependency.
"""
import json
from types import SimpleNamespace

import pytest

from app.agents import llm


class FakeLLM:
    """Stands in for ChatOllama: .invoke(messages) -> object with .content"""
    def __init__(self, content: str | Exception):
        self._content = content

    def invoke(self, messages):
        if isinstance(self._content, Exception):
            raise self._content
        return SimpleNamespace(content=self._content)


@pytest.fixture
def fake_llm(monkeypatch):
    holder = {}

    def _set(content):
        holder["llm"] = FakeLLM(content)

    monkeypatch.setattr(llm, "get_llm", lambda: holder["llm"])
    return _set


# ---------------------------------------------------------------------------
# _extract_json
# ---------------------------------------------------------------------------

class TestExtractJson:
    def test_plain_json(self):
        assert llm._extract_json('{"a": 1}') == {"a": 1}

    def test_json_in_code_fence(self):
        text = '```json\n{"a": 1}\n```'
        assert llm._extract_json(text) == {"a": 1}

    def test_json_with_surrounding_prose(self):
        text = 'Sure, here is my answer: {"a": 1} Hope that helps!'
        assert llm._extract_json(text) == {"a": 1}

    def test_empty_text_returns_none(self):
        assert llm._extract_json("") is None
        assert llm._extract_json(None) is None

    def test_malformed_json_returns_none(self):
        assert llm._extract_json("{not valid json}") is None

    def test_non_dict_json_returns_none(self):
        assert llm._extract_json("[1, 2, 3]") is None


# ---------------------------------------------------------------------------
# narrate
# ---------------------------------------------------------------------------

class TestNarrate:
    def test_returns_stripped_model_text(self, fake_llm):
        fake_llm("  Here is the summary.  ")
        result = llm.narrate("sys", "user")
        assert result == "Here is the summary."

    def test_empty_response_falls_back_to_placeholder(self, fake_llm):
        fake_llm("   ")
        result = llm.narrate("sys", "user")
        assert result == "(no response from model)"

    def test_exception_falls_back_to_explanatory_message(self, fake_llm):
        fake_llm(ConnectionError("Ollama down"))
        result = llm.narrate("sys", "user")
        assert "LLM unavailable" in result
        assert "ConnectionError" in result
        assert "ollama serve" in result


# ---------------------------------------------------------------------------
# decide
# ---------------------------------------------------------------------------

class TestDecide:
    def test_valid_choice_returns_id_and_rationale(self, fake_llm):
        fake_llm(json.dumps({"choice_id": "5", "rationale": "Best trade-off."}))
        result = llm.decide(
            system_prompt="sys", user_prompt="user",
            valid_ids={5, 6, 7}, id_key="choice_id",
        )
        assert result == {"choice_id": 5, "rationale": "Best trade-off."}
        # returned id keeps the ORIGINAL type from valid_ids (int), not str
        assert isinstance(result["choice_id"], int)

    def test_choice_id_as_bare_number_matches_string_valid_ids(self, fake_llm):
        fake_llm(json.dumps({"choice_id": 5, "rationale": "ok"}))
        result = llm.decide(system_prompt="s", user_prompt="u", valid_ids={5, 6}, id_key="choice_id")
        assert result["choice_id"] == 5

    def test_invalid_id_returns_none(self, fake_llm):
        fake_llm(json.dumps({"choice_id": "999", "rationale": "ok"}))
        result = llm.decide(system_prompt="s", user_prompt="u", valid_ids={5, 6}, id_key="choice_id")
        assert result is None

    def test_unparseable_response_returns_none(self, fake_llm):
        fake_llm("not json at all")
        result = llm.decide(system_prompt="s", user_prompt="u", valid_ids={5}, id_key="choice_id")
        assert result is None

    def test_missing_rationale_defaults_to_placeholder(self, fake_llm):
        fake_llm(json.dumps({"choice_id": "5"}))
        result = llm.decide(system_prompt="s", user_prompt="u", valid_ids={5}, id_key="choice_id")
        assert result["rationale"] == "(no rationale given)"

    def test_exception_returns_none_never_raises(self, fake_llm):
        fake_llm(RuntimeError("boom"))
        result = llm.decide(system_prompt="s", user_prompt="u", valid_ids={5}, id_key="choice_id")
        assert result is None

    def test_log_meta_logs_success_and_failure(self, fake_llm, monkeypatch):
        calls = []
        monkeypatch.setattr(
            "app.agents.reasoning_log.log_ai_attempt",
            lambda **kw: calls.append(kw),
        )

        fake_llm(json.dumps({"choice_id": "5", "rationale": "ok"}))
        llm.decide(
            system_prompt="s", user_prompt="u", valid_ids={5}, id_key="choice_id",
            log_meta={"node": "n", "run_id": 1, "subject": "subj"},
        )
        assert len(calls) == 1
        assert "chose id 5" in calls[0]["outcome"]

        calls.clear()
        fake_llm("garbage")
        llm.decide(
            system_prompt="s", user_prompt="u", valid_ids={5}, id_key="choice_id",
            log_meta={"node": "n", "run_id": 1, "subject": "subj"},
        )
        assert len(calls) == 1
        assert "FAILED" in calls[0]["outcome"]


# ---------------------------------------------------------------------------
# extract_affected_routes
# ---------------------------------------------------------------------------

class TestExtractAffectedRoutes:
    ROUTES = [
        {"id": 1, "carrier": "Pacific Line", "origin": "Shanghai", "origin_country": "China", "destination": "West Coast Hub"},
        {"id": 2, "carrier": "Atlantic Line", "origin": "Hamburg", "origin_country": "Germany", "destination": "East Coast Hub"},
    ]

    def test_no_candidate_routes_returns_empty(self):
        assert llm.extract_affected_routes(news_text="whatever", candidate_routes=[]) == []

    def test_valid_route_ids_returned_with_reason(self, fake_llm):
        fake_llm(json.dumps({"affected_route_ids": ["1"], "reason": "Shanghai strike"}))
        result = llm.extract_affected_routes(news_text="Strike in Shanghai", candidate_routes=self.ROUTES)
        assert result == [{"route_id": 1, "reason": "Shanghai strike"}]

    def test_invents_no_route_ids_outside_candidates(self, fake_llm):
        fake_llm(json.dumps({"affected_route_ids": ["1", "999"], "reason": "r"}))
        result = llm.extract_affected_routes(news_text="x", candidate_routes=self.ROUTES)
        assert [r["route_id"] for r in result] == [1]

    def test_unparseable_response_returns_empty(self, fake_llm):
        fake_llm("not json")
        result = llm.extract_affected_routes(news_text="x", candidate_routes=self.ROUTES)
        assert result == []

    def test_exception_returns_empty(self, fake_llm):
        fake_llm(RuntimeError("down"))
        result = llm.extract_affected_routes(news_text="x", candidate_routes=self.ROUTES)
        assert result == []


# ---------------------------------------------------------------------------
# decide_forecast_adjustment
# ---------------------------------------------------------------------------

class TestDecideForecastAdjustment:
    def test_within_bounds_value_passed_through(self, fake_llm):
        fake_llm(json.dumps({"predicted_qty": 105, "confidence": 0.8, "rationale": "steady trend"}))
        result = llm.decide_forecast_adjustment(
            system_prompt="s", user_prompt="u", baseline_qty=100.0, max_deviation_pct=0.4
        )
        assert result["predicted_qty"] == 105.0
        assert result["was_clamped"] is False

    def test_value_above_upper_bound_is_clamped(self, fake_llm):
        fake_llm(json.dumps({"predicted_qty": 1000, "confidence": 0.9, "rationale": "huge spike"}))
        result = llm.decide_forecast_adjustment(
            system_prompt="s", user_prompt="u", baseline_qty=100.0, max_deviation_pct=0.4
        )
        assert result["predicted_qty"] == 140.0
        assert result["was_clamped"] is True

    def test_value_below_lower_bound_is_clamped(self, fake_llm):
        fake_llm(json.dumps({"predicted_qty": 0, "confidence": 0.9, "rationale": "crash"}))
        result = llm.decide_forecast_adjustment(
            system_prompt="s", user_prompt="u", baseline_qty=100.0, max_deviation_pct=0.4
        )
        assert result["predicted_qty"] == 60.0
        assert result["was_clamped"] is True

    def test_confidence_clamped_to_0_95_max(self, fake_llm):
        fake_llm(json.dumps({"predicted_qty": 100, "confidence": 1.5, "rationale": "r"}))
        result = llm.decide_forecast_adjustment(system_prompt="s", user_prompt="u", baseline_qty=100.0)
        assert result["confidence"] == 0.95

    def test_confidence_clamped_to_0_min(self, fake_llm):
        fake_llm(json.dumps({"predicted_qty": 100, "confidence": -5, "rationale": "r"}))
        result = llm.decide_forecast_adjustment(system_prompt="s", user_prompt="u", baseline_qty=100.0)
        assert result["confidence"] == 0.0

    def test_unparseable_response_returns_none(self, fake_llm):
        fake_llm("nonsense")
        result = llm.decide_forecast_adjustment(system_prompt="s", user_prompt="u", baseline_qty=100.0)
        assert result is None

    def test_missing_predicted_qty_returns_none(self, fake_llm):
        fake_llm(json.dumps({"confidence": 0.5, "rationale": "r"}))
        result = llm.decide_forecast_adjustment(system_prompt="s", user_prompt="u", baseline_qty=100.0)
        assert result is None

    def test_exception_returns_none(self, fake_llm):
        fake_llm(RuntimeError("down"))
        result = llm.decide_forecast_adjustment(system_prompt="s", user_prompt="u", baseline_qty=100.0)
        assert result is None

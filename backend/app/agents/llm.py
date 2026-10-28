"""Shared Ollama LLM client used by the agent pipeline.

Two kinds of calls go through here:

1. `narrate()` — ask the model for a short natural-language explanation of
   something already decided deterministically. Used by every node for its
   log-message rationale.

2. `decide_*()` — ask the model to make an actual choice (which vendor,
   which shipping route, what the demand forecast should be). These are the
   "let AI do some optimizing" entry points. Even here the model is never
   handed a free-form arithmetic problem: it always picks from (or adjusts
   within bounds around) a pre-scored, deterministically-computed candidate
   set, and its answer must come back as strict JSON referencing one of the
   given candidate ids. If the model is unreachable, times out, or returns
   something that doesn't parse or falls outside the allowed bounds, the
   caller falls back to the top deterministically-scored candidate — the
   same "never hard-fail the pipeline over the model" guarantee `narrate()`
   already gives, just applied to decisions instead of prose.
"""
import json
import re
from functools import lru_cache

from langchain_ollama import ChatOllama

from app.core.config import get_settings


@lru_cache
def get_llm() -> ChatOllama:
    settings = get_settings()
    return ChatOllama(
        base_url=settings.ollama_base_url,
        model=settings.ollama_model,
        temperature=0.2,
        num_predict=300,
    )


def narrate(system_prompt: str, user_prompt: str) -> str:
    """Ask the local model for a short explanation. Falls back to a plain
    message if Ollama isn't reachable, so the pipeline never hard-fails
    just because the model server is down.
    """
    try:
        llm = get_llm()
        resp = llm.invoke(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
        text = (resp.content or "").strip()
        return text if text else "(no response from model)"
    except Exception as exc:  # noqa: BLE001
        return (
            f"[LLM unavailable — {exc.__class__.__name__}: {exc}] "
            "Continuing with deterministic results only. "
            "Check that Ollama is running (`ollama serve`) and the model is pulled "
            "(`ollama pull qwen2.5:7b`)."
        )


def _extract_json(text: str) -> dict | None:
    """Pull the first {...} block out of a model response and parse it.
    qwen2.5:7b is generally good about returning bare JSON when asked, but
    this tolerates stray prose, markdown code fences, etc.
    """
    if not text:
        return None
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fence_match.group(1) if fence_match else None
    if candidate is None:
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        candidate = brace_match.group(0) if brace_match else None
    if candidate is None:
        return None
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def decide(
    *,
    system_prompt: str,
    user_prompt: str,
    valid_ids: set[str],
    id_key: str = "choice_id",
) -> dict | None:
    """Ask the model to choose one of `valid_ids` and justify it as JSON:
    {"<id_key>": "...", "rationale": "..."}. Returns None (never raises) on
    any failure to reach the model, parse its response, or match a valid id
    — callers are expected to fall back to a deterministic default.
    """
    try:
        llm = get_llm()
        resp = llm.invoke(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
        parsed = _extract_json((resp.content or "").strip())
        if not parsed:
            return None
        chosen_id = str(parsed.get(id_key, "")).strip()
        if chosen_id not in valid_ids:
            return None
        rationale = str(parsed.get("rationale", "")).strip() or "(no rationale given)"
        return {id_key: chosen_id, "rationale": rationale}
    except Exception:  # noqa: BLE001
        return None


def decide_forecast_adjustment(
    *,
    system_prompt: str,
    user_prompt: str,
    baseline_qty: float,
    max_deviation_pct: float = 0.4,
) -> dict | None:
    """Ask the model to propose a demand forecast adjustment as JSON:
    {"predicted_qty": <number>, "confidence": <0-1>, "rationale": "..."}.

    The model's `predicted_qty` is clamped to within `max_deviation_pct` of
    the deterministic baseline (default +/-40%) so a bad or hallucinated
    number can nudge the forecast but never produce a wildly unreasonable
    order quantity downstream. Returns None on any failure to reach the
    model or parse a usable number.
    """
    try:
        llm = get_llm()
        resp = llm.invoke(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
        parsed = _extract_json((resp.content or "").strip())
        if not parsed:
            return None
        predicted_qty = float(parsed.get("predicted_qty"))
        confidence = float(parsed.get("confidence", 0.6))
        rationale = str(parsed.get("rationale", "")).strip() or "(no rationale given)"

        lower = baseline_qty * (1 - max_deviation_pct)
        upper = baseline_qty * (1 + max_deviation_pct)
        clamped_qty = min(max(predicted_qty, lower), upper)
        clamped_confidence = min(max(confidence, 0.0), 0.95)

        return {
            "predicted_qty": round(clamped_qty, 1),
            "confidence": round(clamped_confidence, 2),
            "rationale": rationale,
            "was_clamped": clamped_qty != round(predicted_qty, 1),
        }
    except Exception:  # noqa: BLE001
        return None

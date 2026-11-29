"""Human-readable, append-only file log of every AI-assisted decision the
supplier_scoring and logistics agents make.

This is separate from the narrated summary that lands in the run timeline
(AgentRun's log messages, shown in the Workflow page UI) — that narration is
a one-sentence gloss meant for a person glancing at the run. This file is
the full trail behind each individual decision: every candidate considered,
the exact prompt sent to the model, its raw response, and the final choice
— meant for debugging *why* the pipeline picked what it picked.

Two kinds of entries get written per AI-eligible decision (i.e. whenever
there was more than one candidate to choose from):
  1. An "AI attempt" block (from llm.decide(), via log_ai_attempt) —
     written whether the model call succeeded, failed to parse, returned an
     id that wasn't a valid candidate, or couldn't be reached at all.
  2. A "final decision" block (from the calling node, via
     log_final_decision) — the candidates considered and the decision that
     actually got used (AI's choice if it succeeded, otherwise the
     deterministic top-scored candidate).

Plain text on purpose — this is meant to be opened and read, not parsed by
a log aggregator. Controlled by `agent_reasoning_log_path` in settings.
"""
import logging
import logging.handlers
from pathlib import Path

from app.core.config import get_settings

_logger: logging.Logger | None = None


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger

    settings = get_settings()
    log_path = Path(settings.agent_reasoning_log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("agent_reasoning")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        # RotatingFileHandler caps this file at 10MB and keeps 3 rotated
        # backups (agent_reasoning.log.1, .2, .3) before the oldest is
        # discarded. Capped higher than frontend_errors.log since each
        # entry here carries a full prompt + raw model response, not just
        # a short message.
        handler = logging.handlers.RotatingFileHandler(
            log_path, maxBytes=10_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)
    _logger = logger
    return logger


def log_ai_attempt(
    *,
    node: str,
    run_id: int,
    subject: str,
    system_prompt: str,
    user_prompt: str,
    raw_response: str | None,
    outcome: str,
) -> None:
    """Record one call to the model for a decision, success or failure.

    `outcome` is a short human-readable line: e.g. "chose id 42" or
    "FAILED — could not parse JSON from response" or
    "FAILED — OllamaEndpointNotFoundError: ...".
    """
    block = (
        f"--- AI attempt | run #{run_id} | {node} | {subject} ---\n"
        f"system prompt:\n{system_prompt}\n"
        f"user prompt:\n{user_prompt}\n"
        f"raw model response:\n{raw_response if raw_response else '(no response)'}\n"
        f"outcome: {outcome}\n"
    )
    _get_logger().info(block)


def log_final_decision(
    *,
    node: str,
    run_id: int,
    subject: str,
    candidates: str,
    chosen: str,
    rationale: str,
    ai_chosen: bool,
) -> None:
    """Record the decision actually used, whether it came from the model
    or from the deterministic top-scored candidate (because there was only
    one option, the model was unreachable, or its response didn't parse).
    """
    source = "AI (qwen2.5:7b)" if ai_chosen else "deterministic (best composite score)"
    block = (
        f"=== final decision | run #{run_id} | {node} | {subject} ===\n"
        f"candidates considered:\n{candidates}\n"
        f"decision source: {source}\n"
        f"chosen: {chosen}\n"
        f"rationale: {rationale}\n"
    )
    _get_logger().info(block)

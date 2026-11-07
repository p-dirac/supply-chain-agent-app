from datetime import datetime

from langgraph.types import Command
from sqlalchemy.orm import Session

from app.agents.graph import get_graph
from app.agents import db_tools
from app.models import AgentRun, AgentRunStatus


def _apply_result(db: Session, run: AgentRun, result: dict, config: dict):
    """Update the AgentRun row after an invoke()/resume().

    `graph.invoke(...)`'s return value is just the last superstep's state —
    it does not reliably surface pending interrupts in this LangGraph
    version. The documented way to check "is this thread still paused?" is
    `graph.get_state(config)`: a non-empty `.next` means there is more work
    queued, and any interrupts raised by the about-to-run node(s) are on
    `.tasks[*].interrupts`.
    """
    graph = get_graph()
    state = graph.get_state(config)

    pending_interrupts = [i for task in state.tasks for i in task.interrupts]
    if state.next and pending_interrupts:
        payload = pending_interrupts[0].value
        drafts = payload.get("drafts", [])
        total = sum(d.get("total_amount", 0) for d in drafts)
        vendor_list = ", ".join(d.get("vendor_name", "?") for d in drafts)
        db_tools.create_approval_request(
            db, run.id, "procurement", payload.get("action_type", "review_purchase_orders"),
            description=(
                f"Review {len(drafts)} draft purchase order(s) totaling ${total:.2f} "
                f"to: {vendor_list}."
            ),
            payload=payload,
        )
        run.status = AgentRunStatus.waiting_approval
        run.current_node = state.next[0] if state.next else None
    else:
        run.status = AgentRunStatus.completed
        run.finished_at = datetime.utcnow()
        run.summary = result.get("summary") if isinstance(result, dict) else None
    db.commit()


def start_run(db: Session, run_id: int, goal: str, trigger: str, product_id: int | None = None):
    graph = get_graph()
    # thread_id as str: MemorySaver (in-memory dict) works with any hashable,
    # but a DB-backed checkpointer (SqliteSaver/PostgresSaver) expects a
    # string thread_id — stringifying here keeps a future swap painless.
    config = {"configurable": {"thread_id": str(run_id)}}
    initial_state = {"run_id": run_id, "goal": goal, "trigger": trigger, "target_product_id": product_id}

    run = db.query(AgentRun).get(run_id)
    try:
        result = graph.invoke(initial_state, config=config)
        _apply_result(db, run, result, config)
    except Exception as exc:  # noqa: BLE001
        run.status = AgentRunStatus.failed
        run.summary = f"Run failed: {exc.__class__.__name__}: {exc}"
        run.finished_at = datetime.utcnow()
        db.commit()
        raise


def resume_run(db: Session, run_id: int, approval_id: int, decisions: dict[int, bool], decided_by: str):
    """Resume a paused run. `decisions` maps vendor_id -> approved (bool)
    for every draft purchase order that was included in the pending
    approval's payload.
    """
    graph = get_graph()
    config = {"configurable": {"thread_id": str(run_id)}}

    run = db.query(AgentRun).get(run_id)
    try:
        result = graph.invoke(
            Command(resume={"decisions": decisions, "decided_by": decided_by, "approval_id": approval_id}),
            config=config,
        )
        _apply_result(db, run, result, config)
    except Exception as exc:  # noqa: BLE001
        run.status = AgentRunStatus.failed
        run.summary = f"Run failed on resume: {exc.__class__.__name__}: {exc}"
        run.finished_at = datetime.utcnow()
        db.commit()
        raise

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import AgentRun, AgentMessage, ApprovalRequest, AgentRunStatus, Product
from app.schemas.schemas import AgentRunOut, AgentRunCreate, ApprovalRequestOut, ApprovalDecision
from app.agents import db_tools, runner

router = APIRouter(prefix="/api/agents", tags=["agents"])


@router.get("/runs", response_model=list[AgentRunOut])
def list_runs(db: Session = Depends(get_db)):
    return (
        db.query(AgentRun)
        .options(joinedload(AgentRun.messages), joinedload(AgentRun.approvals))
        .order_by(AgentRun.started_at.desc())
        .limit(50)
        .all()
    )


@router.get("/runs/{run_id}", response_model=AgentRunOut)
def get_run(run_id: int, db: Session = Depends(get_db)):
    run = db.get(
        AgentRun,
        run_id,
        options=[joinedload(AgentRun.messages), joinedload(AgentRun.approvals)],
    )
    if not run:
        raise HTTPException(404, "Run not found")
    return run


@router.post("/runs", response_model=AgentRunOut)
def trigger_run(body: AgentRunCreate, db: Session = Depends(get_db)):
    target_product = db.get(Product, body.product_id) if body.product_id else None
    if body.product_id and not target_product:
        raise HTTPException(404, "Product not found")

    default_goal = (
        f"Forecast demand, reorder {target_product.name}, and book its shipment."
        if target_product
        else "Scan inventory, forecast demand, reorder low-stock items, and check shipment delays."
    )
    run = AgentRun(
        trigger=body.trigger,
        goal=body.goal or default_goal,
        status=AgentRunStatus.running,
        sim_date=db_tools.current_sim_date(db),
        target_product_id=target_product.id if target_product else None,
        target_product_name=target_product.name if target_product else None,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    db_tools.log_message(db, run.id, "supervisor", f"Starting run. Goal: {run.goal}")

    runner.start_run(db, run.id, run.goal, run.trigger, product_id=target_product.id if target_product else None)
    db.refresh(run)
    return run


@router.get("/approvals/pending", response_model=list[ApprovalRequestOut])
def pending_approvals(db: Session = Depends(get_db)):
    return db.query(ApprovalRequest).filter(ApprovalRequest.status == "pending").order_by(ApprovalRequest.created_at).all()


@router.post("/approvals/{approval_id}/decision", response_model=AgentRunOut)
def decide_approval(approval_id: int, body: ApprovalDecision, db: Session = Depends(get_db)):
    approval = db.get(ApprovalRequest, approval_id)
    if not approval:
        raise HTTPException(404, "Approval request not found")
    if approval.status != "pending":
        raise HTTPException(400, "This approval has already been decided")

    drafts = (approval.payload or {}).get("drafts", [])
    vendor_ids = [d["vendor_id"] for d in drafts]
    decisions = body.decisions or {vid: body.approve for vid in vendor_ids}

    # The approval request is "approved" overall if every draft in the batch
    # was approved; a mixed batch still records the per-vendor outcome on
    # each resulting purchase order via `decisions`.
    overall_approved = bool(decisions) and all(decisions.get(vid, False) for vid in vendor_ids)
    db_tools.resolve_approval(db, approval_id, overall_approved, body.decided_by)

    # Resuming the graph (another round of LLM calls through Ollama) can take
    # a couple of minutes. Flip the run to a distinct "running_approval"
    # status and commit *before* kicking that off, so the frontend's poll
    # picks it up and shows something other than a stale "waiting approval"
    # badge while the agents are still working.
    run = db.get(AgentRun, approval.run_id)
    run.status = AgentRunStatus.running_approval
    db.commit()

    runner.resume_run(db, approval.run_id, approval_id, decisions, body.decided_by)

    run = db.get(
        AgentRun,
        approval.run_id,
        options=[joinedload(AgentRun.messages), joinedload(AgentRun.approvals)],
    )
    return run

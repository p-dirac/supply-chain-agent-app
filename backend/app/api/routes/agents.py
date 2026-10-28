from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import AgentRun, AgentMessage, ApprovalRequest, AgentRunStatus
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
def get_run(run_id: str, db: Session = Depends(get_db)):
    run = (
        db.query(AgentRun)
        .options(joinedload(AgentRun.messages), joinedload(AgentRun.approvals))
        .get(run_id)
    )
    if not run:
        raise HTTPException(404, "Run not found")
    return run


@router.post("/runs", response_model=AgentRunOut)
def trigger_run(body: AgentRunCreate, db: Session = Depends(get_db)):
    run = AgentRun(
        trigger=body.trigger,
        goal=body.goal or "Scan inventory, forecast demand, reorder low-stock items, and check shipment delays.",
        status=AgentRunStatus.running,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    db_tools.log_message(db, run.id, "supervisor", f"Starting run. Goal: {run.goal}")

    runner.start_run(db, run.id, run.goal, run.trigger)
    db.refresh(run)
    return run


@router.get("/approvals/pending", response_model=list[ApprovalRequestOut])
def pending_approvals(db: Session = Depends(get_db)):
    return db.query(ApprovalRequest).filter(ApprovalRequest.status == "pending").order_by(ApprovalRequest.created_at).all()


@router.post("/approvals/{approval_id}/decision", response_model=AgentRunOut)
def decide_approval(approval_id: str, body: ApprovalDecision, db: Session = Depends(get_db)):
    approval = db.query(ApprovalRequest).get(approval_id)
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
    runner.resume_run(db, approval.run_id, approval_id, decisions, body.decided_by)

    run = db.query(AgentRun).options(joinedload(AgentRun.messages), joinedload(AgentRun.approvals)).get(approval.run_id)
    return run

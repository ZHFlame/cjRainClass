from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.config import get_settings
from app.db.base import utcnow
from app.db.models import PlanRun, User, UserPlan
from app.db.session import get_db
from app.schemas.plans import (
    PlanKey,
    PlanOut,
    PlanRunOut,
    PlansOut,
    PlanUpdateRequest,
)
from app.services.audit import record_audit
from app.services.plans import PLAN_DEFS

router = APIRouter(prefix="/api/plans", tags=["plans"])


def _run_out(run: PlanRun | None) -> PlanRunOut | None:
    if run is None:
        return None
    return PlanRunOut(
        id=run.id,
        plan=run.plan,
        run_date=run.run_date,
        status=run.status,
        checked=run.checked,
        skipped=run.skipped,
        failed=run.failed,
        message=run.message,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _plan_out(db: Session, user_id: int, plan_key: str) -> PlanOut:
    definition = PLAN_DEFS[plan_key]
    row = db.scalar(select(UserPlan).where(UserPlan.user_id == user_id, UserPlan.plan == plan_key))
    last_run = db.scalar(
        select(PlanRun)
        .where(PlanRun.user_id == user_id, PlanRun.plan == plan_key)
        .order_by(PlanRun.run_date.desc(), PlanRun.id.desc())
        .limit(1)
    )
    return PlanOut(
        key=plan_key,  # type: ignore[arg-type]
        label=definition["label"],
        time=f"{definition['hour']:02d}:{definition['minute']:02d}",
        description=definition["description"],
        enabled=bool(row and row.enabled),
        joined_at=row.joined_at if row else None,
        last_run=_run_out(last_run),
    )


@router.get("", response_model=PlansOut)
def list_plans(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlansOut:
    offset = get_settings().plan_utc_offset_hours
    sign = "+" if offset >= 0 else "-"
    return PlansOut(
        timezone=f"UTC{sign}{abs(offset)}",
        plans=[_plan_out(db, user.id, key) for key in PLAN_DEFS],
    )


@router.put("/{plan_key}", response_model=PlanOut)
def update_plan(
    plan_key: PlanKey,
    payload: PlanUpdateRequest,
    user: User = Depends(require_csrf),
    db: Session = Depends(get_db),
) -> PlanOut:
    if plan_key not in PLAN_DEFS:
        raise HTTPException(status_code=404, detail="计划不存在")
    row = db.scalar(select(UserPlan).where(UserPlan.user_id == user.id, UserPlan.plan == plan_key))
    if row is None:
        row = UserPlan(user_id=user.id, plan=plan_key, enabled=False)
        db.add(row)
    was_enabled = row.enabled
    row.enabled = payload.enabled
    if payload.enabled and not was_enabled:
        row.joined_at = utcnow()
    db.commit()
    db.refresh(row)
    record_audit(
        user_id=user.id,
        action="plan.join" if payload.enabled else "plan.leave",
        message=(
            f"加入「{PLAN_DEFS[plan_key]['label']}」"
            if payload.enabled
            else f"退出「{PLAN_DEFS[plan_key]['label']}」"
        ),
        status="success" if payload.enabled else "info",
        db=db,
    )
    return _plan_out(db, user.id, plan_key)

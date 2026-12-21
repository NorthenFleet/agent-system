"""Authenticated, project-scoped delivery routes for the 3021 workbench."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool

from services import project_delivery as svc
from services.auth_service import get_current_user, require_role

router = APIRouter(prefix="/api/v3/projects", tags=["project-delivery"])
admin = require_role("admin")


class DeliveryEdit(BaseModel):
    owner: Optional[str] = Field(None, max_length=120)
    next: Optional[str] = Field(None, max_length=4000)
    blocker: Optional[str] = Field(None, max_length=4000)
    next_follow_up_on: Optional[str] = Field(None, max_length=10)
    mission_ids: Optional[list[str]] = None
    depends_on: Optional[list[str]] = None
    start_on: Optional[str] = Field(None, max_length=10)
    end_on: Optional[str] = Field(None, max_length=10)
    reason: Optional[str] = Field(None, max_length=2000)


class Action(BaseModel):
    task_id: str = Field(..., min_length=1, max_length=256)
    issue: str = Field(..., min_length=1, max_length=4000)
    action: str = Field(..., min_length=1, max_length=4000)
    owner: str = Field(..., min_length=1, max_length=120)
    reviewer: str = Field(..., min_length=1, max_length=120)
    due_on: str = Field(..., min_length=10, max_length=10)


class Review(BaseModel):
    passed: StrictBool
    evidence: str = Field(..., min_length=1, max_length=8000)


def _actor(user):
    key = str(user.get("sub") or "").strip()
    if not key:
        raise HTTPException(401, "当前账号无效")
    return key


def _body(model):
    return (model.model_dump(exclude_none=True) if hasattr(model, "model_dump")
            else model.dict(exclude_none=True))


def _run(operation, *args, write=False, edit=False):
    try:
        with (svc.locked_project() if edit else svc.connection(write=write)) as db:
            return operation(db, *args)
    except svc.DeliveryError as exc:
        raise HTTPException(exc.code, str(exc)) from exc


@router.get("/delivery/summary")
def delivery_summary(user: dict = Depends(get_current_user)):
    return _run(svc.summary, _actor(user))


@router.get("/{project_id}/delivery")
def delivery_report(project_id: str, week_start: Optional[str] = None, user: dict = Depends(get_current_user)):
    try:
        week = svc.monday(week_start)
    except svc.DeliveryError as exc:
        raise HTTPException(exc.code, str(exc)) from exc
    return {**_run(svc.report, project_id, _actor(user), week),
            "can_edit": user.get("role") == "admin"}


@router.put("/{project_id}/delivery/tasks/{task_id}")
def edit_task(project_id: str, task_id: str, body: DeliveryEdit, user: dict = Depends(admin)):
    data = _body(body)
    if any(len(data.get(field, [])) > 500 for field in ("mission_ids", "depends_on")):
        raise HTTPException(422, "单次最多选择 500 条记录")
    return _run(svc.update_task, project_id, task_id, _actor(user), data, edit=True)


@router.post("/{project_id}/delivery/actions", status_code=201)
def add_action(project_id: str, body: Action, user: dict = Depends(admin)):
    return _run(svc.create_action, project_id, _actor(user), _body(body), write=True)


@router.post("/{project_id}/delivery/actions/{action_id}/verify")
def verify_action(project_id: str, action_id: str, body: Review, user: dict = Depends(admin)):
    return _run(svc.verify_action, project_id, action_id, _actor(user), body.passed, body.evidence, write=True)

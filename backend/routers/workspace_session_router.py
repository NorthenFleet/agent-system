"""本地 AI 工作台 — 会话、任务执行与 SSE 步骤流。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from database import get_db
from repositories.workspace_session_repository import WorkspaceTaskRunRepository
from schemas.workspace_schemas import (
    MessageResponse,
    RunCreateRequest,
    RunResponse,
    SessionCreateRequest,
    SessionResponse,
)
from services.agent_runtime.base import TERMINAL_STATUSES, sse_channel
from services.agent_runtime import get_workspace_runtime, runtime_status
from services.auth_service import get_current_user
from services.workspace_errors import WorkspaceError
from services.workspace_session_service import (
    WorkspaceSessionService,
    fetch_events_after,
    fetch_run_status,
)

router = APIRouter(
    prefix="/api/v1/workspace",
    tags=["workspace-session"],
    dependencies=[Depends(get_current_user)],
    responses={401: {"description": "未登录或 Token 无效"}},
)

POLL_INTERVAL_SECONDS = 0.2
HEARTBEAT_INTERVAL_SECONDS = 15.0


def _fail(exc: WorkspaceError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/runtime")
def get_runtime_status():
    """当前 AI 运行时及其降级状态，供前端显示「降级模式」。

    选择逻辑在首次调用时确定；此端点触发惰性初始化并返回结果。
    """
    get_workspace_runtime()
    return runtime_status()


@router.get("/sessions", response_model=list[SessionResponse])
def list_sessions(workspace_id: int = Query(..., description="工作区 ID"), db: Session = Depends(get_db)):
    try:
        return WorkspaceSessionService(db).list_sessions(workspace_id)
    except WorkspaceError as exc:
        _fail(exc)


@router.post("/sessions", response_model=SessionResponse, status_code=201)
def create_session(payload: SessionCreateRequest, db: Session = Depends(get_db)):
    try:
        return WorkspaceSessionService(db).create_session(payload.workspace_id, payload.title)
    except WorkspaceError as exc:
        _fail(exc)


@router.get("/sessions/{session_id}/messages", response_model=list[MessageResponse])
def list_messages(session_id: str, db: Session = Depends(get_db)):
    try:
        return WorkspaceSessionService(db).list_messages(session_id)
    except WorkspaceError as exc:
        _fail(exc)


@router.post("/sessions/{session_id}/runs", response_model=RunResponse, status_code=202)
def create_run(session_id: str, payload: RunCreateRequest, db: Session = Depends(get_db)):
    try:
        return WorkspaceSessionService(db).create_run(session_id, payload.goal)
    except WorkspaceError as exc:
        _fail(exc)


@router.post("/runs/{run_id}/cancel", response_model=RunResponse)
def cancel_run(run_id: str, db: Session = Depends(get_db)):
    try:
        return WorkspaceSessionService(db).cancel_run(run_id)
    except WorkspaceError as exc:
        _fail(exc)


@router.get("/runs/{run_id}/events")
def stream_run_events(
    run_id: str,
    after_seq: int = Query(0, ge=0, description="只返回 seq 大于该值的事件"),
    db: Session = Depends(get_db),
):
    if WorkspaceTaskRunRepository().get_by_id(db, run_id) is None:
        raise HTTPException(status_code=404, detail="任务执行不存在")

    def generate():
        last_seq = after_seq
        last_ping = time.monotonic()
        while True:
            for seq, event_type, payload in fetch_events_after(run_id, last_seq):
                last_seq = seq
                yield f"event: {sse_channel(event_type)}\ndata: {payload}\n\n"

            status = fetch_run_status(run_id)
            if status is None:
                break
            if status in TERMINAL_STATUSES:
                # 终态状态可能与最后一条事件分开提交，这里补齐后再结束，避免漏发 done。
                for seq, event_type, payload in fetch_events_after(run_id, last_seq):
                    last_seq = seq
                    yield f"event: {sse_channel(event_type)}\ndata: {payload}\n\n"
                break

            now = time.monotonic()
            if now - last_ping >= HEARTBEAT_INTERVAL_SECONDS:
                last_ping = now
                yield "event: ping\ndata: {}\n\n"
            time.sleep(POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

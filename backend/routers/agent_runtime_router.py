"""Operator-only native runtime metadata; no configuration or message payloads."""
from fastapi import APIRouter, Depends, HTTPException

from routers.auth_router import require_role
from services.openclaw_runtime_inventory_service import RuntimeInventoryError, runtime_inventory_service

router = APIRouter(prefix="/api/v3/agents", tags=["agent-runtime"])


@router.get("/{agent_id}/runtime-manifest")
def runtime_manifest(agent_id: str, _user: dict = Depends(require_role("admin"))):
    try:
        return runtime_inventory_service.get_agent_manifest(agent_id)
    except RuntimeInventoryError as exc:
        raise HTTPException(404 if exc.not_found else 503, detail=exc.code) from exc

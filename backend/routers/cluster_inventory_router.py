"""Authenticated, side-effect-free cluster monitoring projection."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from routers.auth_router import get_current_user
from services.cluster_inventory_service import ClusterInventoryService
from services.auth_settings_service import is_login_enabled
from services.cluster_execution import execution_preparation
from services.cluster_admission import admission


router = APIRouter(prefix="/api/v2/monitoring", tags=["v2-monitoring"])


@router.get("/cluster")
def get_cluster_inventory(
    db: Session = Depends(get_db),
    _user: dict = Depends(get_current_user),
):
    snapshot = ClusterInventoryService(db).snapshot()
    required = is_login_enabled(db)
    report, _ = admission(snapshot,login_required=required,principal=_user)
    # This GET advertises eligibility only. Dispatch revalidates the active
    # administrator, the approved plan and a fresh inventory at execution time.
    snapshot["execution"] = {
        **execution_preparation(snapshot, login_required=required),
        "mode":"readonly_pilot", "enabled":report["enabled"], "blockers":report["blockers"],
        "nodes":[{"node_id":n["node_id"], "ready":n["eligible"], "blockers":n["blockers"]}
                 for n in report["nodes"]],
    }
    return snapshot

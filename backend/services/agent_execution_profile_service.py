"""Operator-owned model profiles; tasks cannot supply model or tool policy."""
import logging
import os

logger = logging.getLogger(__name__)

ROLES = {"planner", "worker", "advisor"}
THINKING = {"off", "minimal", "low", "medium", "high", "xhigh", "adaptive", "max", "ultra"}


def resolve_profile(role: str, *, required: bool = False) -> dict:
    if role not in ROLES:
        raise ValueError("Unknown execution role")
    model = os.getenv(f"COMMAND_CENTER_{role.upper()}_MODEL", "").strip()
    thinking = os.getenv(f"COMMAND_CENTER_{role.upper()}_THINKING", "").strip()
    if required and not model:
        raise ValueError(f"{role} model profile is not configured")
    if len(model) > 200 or any(c.isspace() for c in model) or model.startswith("-"):
        raise ValueError("Invalid configured model")
    if thinking and thinking not in THINKING:
        raise ValueError("Invalid configured thinking level")
    return {"role": role, "requested_model": model or None, "requested_thinking": thinking or None,
            "actual_model": None, "actual_provider": None, "usage": None, "cost_usd": None}


def unconfigured_roles() -> list[str]:
    """Roles whose isolated-execution profile is missing.

    `execute_isolated()` calls `resolve_profile(role, required=True)`, so any
    role listed here makes isolated worker/advisor execution fail at task time
    rather than at startup. Surfaced by `assert_isolated_profiles_configured()`
    and by the health endpoint.
    """
    return sorted(role for role in ROLES if not os.getenv(f"COMMAND_CENTER_{role.upper()}_MODEL", "").strip())


def assert_isolated_profiles_configured() -> None:
    """Fail fast at startup when isolated execution cannot possibly work.

    Without this, a missing COMMAND_CENTER_*_MODEL only surfaces as a
    ValueError in the middle of a command-center task, after the run has
    already been accepted and its snapshot created.
    """
    missing = unconfigured_roles()
    if missing:
        raise RuntimeError(
            "isolated execution profiles are not configured for: "
            + ", ".join(missing)
            + ". Set COMMAND_CENTER_<ROLE>_MODEL for each role "
            "(e.g. COMMAND_CENTER_WORKER_MODEL=anthropic/claude-sonnet-4). "
            "Isolated roles require a provider/model backend, not a CLI agent backend."
        )


def warn_unconfigured_roles() -> list[str]:
    """Log-only variant for contexts that must not block startup."""
    missing = unconfigured_roles()
    if missing:
        logger.warning(
            "isolated execution profiles missing for roles=%s; "
            "execute_isolated() will raise until COMMAND_CENTER_<ROLE>_MODEL is set",
            ", ".join(missing),
        )
    return missing

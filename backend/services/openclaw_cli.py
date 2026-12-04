"""Resolve the OpenClaw CLI without depending on an interactive shell PATH.

OpenClaw 2026.8.x requires Node >=22.22.3 <23, >=24.15.0 <25, or >=25.9.0.
The `openclaw` shim on PATH uses `#!/usr/bin/env node`, so it silently picks
whatever node the caller's PATH resolves (observed v22.22.2 -> hard failure).
Resolving node explicitly here avoids that dependency on ambient PATH state.

Prefer node@26 when present: it is the only Homebrew node on this host that
satisfies the supported range with margin. node@22 is kept as a fallback
because its patched build (v22.22.2) still runs the CLI when invoked directly.
"""

from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path


DEFAULT_NODE = Path("/opt/homebrew/opt/node@26/bin/node")

# Kept for backwards compatibility: services/agent_capability_audit_service.py
# derives the installed package root from this path, and tests monkeypatch it.
# New code should not rely on it; resolution goes through the candidate lists.
DEFAULT_OPENCLAW_SCRIPT = Path(
    "/opt/homebrew/lib/node_modules/@qingchencloud/openclaw-zh/dist/index.js"
)

# Ordered by preference: newest supported first, then the previously pinned build.
NODE_CANDIDATES = (
    DEFAULT_NODE,
    Path("/opt/homebrew/opt/node@24/bin/node"),
    Path("/opt/homebrew/opt/node@22/bin/node"),
)

OPENCLAW_SCRIPT_CANDIDATES = (
    Path("/opt/homebrew/lib/node_modules/@qingchencloud/openclaw-zh/openclaw.mjs"),
    DEFAULT_OPENCLAW_SCRIPT,
    Path("/opt/homebrew/opt/node/lib/node_modules/@qingchencloud/openclaw-zh/dist/index.js"),
)


def _resolve_node(explicit: str) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None
    # DEFAULT_NODE stays first so the pinned stable runtime wins, and so tests
    # that monkeypatch it keep controlling resolution.
    candidates = (DEFAULT_NODE, *NODE_CANDIDATES)
    return next((path for path in candidates if path.is_file()), None)


def _resolve_script(explicit: str) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None
    # DEFAULT_OPENCLAW_SCRIPT stays first: agent_capability_audit_service
    # derives the package root from it, and existing tests pin it.
    candidates = (DEFAULT_OPENCLAW_SCRIPT, *OPENCLAW_SCRIPT_CANDIDATES)
    return next((path for path in candidates if path.is_file()), None)


def openclaw_command(*args: str) -> list[str]:
    configured = os.getenv("OPENCLAW_BIN", "").strip()
    if configured:
        prefix = shlex.split(configured)
    else:
        node = _resolve_node(os.getenv("OPENCLAW_NODE", "").strip())
        script = _resolve_script(os.getenv("OPENCLAW_ENTRY", "").strip())
        if node is not None and script is not None:
            return [str(node), str(script), *args]
        # Fall back to PATH only as a last resort: the shim inherits an
        # arbitrary node and may violate OpenClaw's supported version range.
        executable = shutil.which("openclaw")
        prefix = [executable] if executable else ["openclaw"]
    return [*prefix, *args]

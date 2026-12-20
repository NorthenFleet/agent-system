"""Local, single-pass reconciler. No task execution, model calls or external requests."""
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parents[1]
# The batch job needs only the projection and the PostgreSQL driver.
# Avoid the API service registry (auth, ORM, dashboards) on every launchd tick.
sys.path.insert(0, str(BASE / "services"))
from zhixing_receipts import STORE, sync


def main():
    import psycopg
    from psycopg.rows import dict_row
    from dotenv import dotenv_values

    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    # Check the graph independently of PostgreSQL and never interrupt the receipt job.
    try:
        import zhixing_sync
        guidance = zhixing_sync.reconcile()
    except Exception as exc:
        guidance = "unavailable"
        print("Guidance sync failed:", type(exc).__name__, file=sys.stderr)
    raw = dotenv_values(BASE.parent / ".env", interpolate=False)["COMMAND_CENTER_DATABASE_URL"]
    url = raw.replace("postgresql+psycopg2://","postgresql://").replace("postgresql+psycopg://","postgresql://")
    if urlsplit(url).scheme != "postgresql" or urlsplit(url).hostname not in (None, "127.0.0.1", "::1", "localhost"):
        raise ValueError("local PostgreSQL only")
    with psycopg.connect(url, row_factory=dict_row, application_name="zhixing-receipts", connect_timeout=6,
                         options="-c default_transaction_read_only=on -c statement_timeout=12000ms") as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        changed = sync(db, STORE, force=args.force)
    print(json.dumps({"updated_versions":changed,"guidance_sync":guidance}))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Do not emit source rows, database URLs or credentials to launchd.
        print("Graph sync failed:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

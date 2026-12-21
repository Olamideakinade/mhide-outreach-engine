#!/usr/bin/env python3
"""One-command migration from local SQLite (data/outreach.db) to a shared Postgres DB (e.g. free Neon).

Usage:
    .venv/bin/python scripts/migrate_to_postgres.py "postgresql://user:pass@host/neondb?sslmode=require"

After running, paste the same DATABASE_URL into both:
  1. Your Mac's .env file (DATABASE_URL=...)
  2. Render -> Environment -> DATABASE_URL

Both your Mac and Render cloud will then share ONE live Postgres database in real time (0-second sync).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Ensure project root is importable
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.models import Base
from app.services.sync_store import export_full_snapshot, import_full_snapshot


def _normalize_db_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: .venv/bin/python scripts/migrate_to_postgres.py <TARGET_POSTGRES_DATABASE_URL>")
        return 1

    target_url = _normalize_db_url(sys.argv[1])
    source_sqlite = ROOT / "data" / "outreach.db"
    if not source_sqlite.exists():
        print(f"Source SQLite database not found at {source_sqlite}")
        return 1

    print(f"1/3 Exporting snapshot from {source_sqlite}…")
    src_engine = create_engine(f"sqlite:///{source_sqlite}", future=True)
    SrcSession = sessionmaker(bind=src_engine, future=True)
    with SrcSession() as src_db:
        snapshot = export_full_snapshot(src_db)
    print(
        f"    Exported {len(snapshot['campaigns'])} campaigns, "
        f"{len(snapshot['leads'])} leads, {len(snapshot['suppression_list'])} suppression entries."
    )

    print("2/3 Creating tables on target Postgres database…")
    dst_engine = create_engine(target_url, future=True, pool_pre_ping=True)
    Base.metadata.create_all(bind=dst_engine)

    print("3/3 Importing snapshot idempotently into Postgres…")
    DstSession = sessionmaker(bind=dst_engine, future=True)
    with DstSession() as dst_db:
        stats = import_full_snapshot(dst_db, snapshot, sync_settings=True)
    print("Done! Migration summary:", stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

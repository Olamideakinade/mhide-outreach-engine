"""Database engine, SQLite WAL configuration, session management, and init helper."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import Settings, get_settings


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base for all ORM models."""


def _is_sqlite_url(database_url: str) -> bool:
    return database_url.startswith("sqlite")


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return
    raw_path = database_url[len(prefix) :]
    if not raw_path or raw_path == ":memory:" or raw_path.startswith("file::memory:"):
        return
    from pathlib import Path

    Path(raw_path).expanduser().parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a configured SQLAlchemy engine with SQLite WAL & FK enforcement."""
    url = database_url or get_settings().database_url
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"future": True}
    if _is_sqlite_url(url):
        _ensure_sqlite_parent_dir(url)
        connect_args["check_same_thread"] = False
    else:
        if url.startswith(("postgresql://", "postgresql+psycopg2://")):
            try:
                import psycopg2  # noqa: F401
            except ImportError:
                if url.startswith("postgresql+psycopg2://"):
                    url = "postgresql+psycopg://" + url[len("postgresql+psycopg2://") :]
                else:
                    url = "postgresql+psycopg://" + url[len("postgresql://") :]
        engine_kwargs["pool_pre_ping"] = True
        engine_kwargs["pool_recycle"] = 180
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 10
        engine_kwargs["pool_timeout"] = 15
        connect_args["connect_timeout"] = 10
        connect_args["keepalives"] = 1
        connect_args["keepalives_idle"] = 20
        connect_args["keepalives_interval"] = 10
        connect_args["keepalives_count"] = 3

    engine = create_engine(url, connect_args=connect_args, **engine_kwargs)

    if _is_sqlite_url(url):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            # WAL is ignored/unsupported for :memory: databases; keep safe.
            if ":memory:" not in url:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    return engine


engine: Engine = create_db_engine()
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    class_=Session,
)


def seed_default_settings(session: Session, settings: Settings | None = None) -> None:
    """Insert initial non-secret application settings if not already present."""
    from app.models import AppSetting

    cfg = settings or get_settings()
    defaults: dict[str, Any] = {
        "dry_run": cfg.dry_run,
        "review_mode": cfg.review_mode,
        "daily_cap": cfg.effective_daily_cap(),
        "global_pause": False,
        "circuit_breaker_tripped": False,
        "circuit_breaker_reason": "",
        "sender_email": cfg.sender_email,
        "sender_name": cfg.sender_name,
        "sender_title": cfg.sender_title,
        "sender_portfolio_url": cfg.sender_portfolio_url,
        "llm_provider": cfg.llm_provider,
    }
    for key, value in defaults.items():
        existing = session.get(AppSetting, key)
        if existing is None:
            session.add(AppSetting(key=key, value_json=value))
    session.commit()


def init_db(target_engine: Engine | None = None, settings: Settings | None = None) -> None:
    """Create all schema tables and seed default settings."""
    # Import models so SQLAlchemy registers every table on Base.metadata.
    import app.models  # noqa: F401

    cfg = settings or get_settings()
    if target_engine is not None:
        eng = target_engine
    elif cfg.app_env == "test":
        eng = create_db_engine(cfg.database_url)
        Base.metadata.create_all(bind=eng)
    else:
        eng = engine
    Base.metadata.create_all(bind=eng)
    _ensure_additive_columns(eng)
    with sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)() as db:
        seed_default_settings(db, settings=cfg)


def _ensure_additive_columns(eng: Engine) -> None:
    """Safely add new additive columns to existing SQLite / Postgres tables without data loss."""
    from sqlalchemy import inspect

    migrations_by_table: dict[str, tuple[tuple[str, str], ...]] = {
        "deleted_leads": (
            ("normalized_name", "VARCHAR(220)"),
            ("city", "VARCHAR(120)"),
            ("root_domain", "VARCHAR(255)"),
            ("normalized_phone", "VARCHAR(32)"),
            ("reason", "VARCHAR(32) DEFAULT 'deleted'"),
        ),
        "leads": (
            ("identity_status", "VARCHAR(32) DEFAULT 'UNVERIFIED'"),
            ("identity_confidence", "FLOAT"),
            ("qualification_label", "VARCHAR(24)"),
            ("qualification_reason", "TEXT"),
            ("discovery_status", "VARCHAR(40) DEFAULT 'UNKNOWN'"),
            ("opportunity_type", "VARCHAR(40)"),
            ("preferred_language", "VARCHAR(16)"),
        ),
        "website_audits": (
            ("website_status", "VARCHAR(40) DEFAULT 'UNKNOWN'"),
            ("existence_status", "VARCHAR(40) DEFAULT 'UNKNOWN'"),
            ("availability_status", "VARCHAR(40) DEFAULT 'UNKNOWN'"),
            ("opportunity_type", "VARCHAR(40)"),
            ("detected_language", "VARCHAR(16)"),
            ("pages_inspected_json", "JSON"),
            ("dns_status", "VARCHAR(40)"),
            ("redirect_chain_json", "JSON"),
            ("identity_status", "VARCHAR(32)"),
            ("identity_confidence", "FLOAT"),
        ),
        "contacts": (
            ("email_status", "VARCHAR(48) DEFAULT 'UNVERIFIED'"),
            ("source_url", "VARCHAR(500)"),
            ("ownership_confidence", "FLOAT"),
            ("evidence_note", "TEXT"),
        ),
        "messages": (
            ("channel", "VARCHAR(24) DEFAULT 'email'"),
            ("language_code", "VARCHAR(16)"),
            ("quality_score", "INTEGER"),
            ("originality_score", "INTEGER"),
            ("quality_report_json", "JSON"),
        ),
    }

    try:
        inspector = inspect(eng)
        existing_tables = set(inspector.get_table_names())
        with eng.begin() as conn:
            for tbl, migrations in migrations_by_table.items():
                if tbl not in existing_tables:
                    continue
                existing = {col["name"] for col in inspector.get_columns(tbl)}
                for col_name, col_type in migrations:
                    if col_name not in existing:
                        conn.execute(
                            text(f'ALTER TABLE "{tbl}" ADD COLUMN {col_name} {col_type}')
                        )
    except Exception:
        pass


def get_db_diagnostics(target_engine: Engine | None = None) -> dict[str, Any]:
    """Return lightweight database health info and table row counts."""
    import app.models  # noqa: F401

    cfg = get_settings()
    if target_engine is not None:
        eng = target_engine
    elif cfg.app_env == "test":
        eng = create_db_engine(cfg.database_url)
        Base.metadata.create_all(bind=eng)
    else:
        eng = engine
    dialect = eng.dialect.name
    journal_mode: str | None = None
    foreign_keys: bool | None = None
    table_counts: dict[str, int] = {}

    with eng.connect() as conn:
        if dialect == "sqlite":
            journal_mode = str(conn.execute(text("PRAGMA journal_mode")).scalar() or "")
            foreign_keys = bool(conn.execute(text("PRAGMA foreign_keys")).scalar())
        sorted_tables = sorted(Base.metadata.tables.keys())
        if sorted_tables:
            subqueries = ", ".join(
                f'(SELECT COUNT(*) FROM "{tbl}") AS "{tbl}"' for tbl in sorted_tables
            )
            row = conn.execute(text(f"SELECT {subqueries}")).mappings().first()
            for tbl in sorted_tables:
                table_counts[tbl] = int((row[tbl] if row else 0) or 0)

    return {
        "dialect": dialect,
        "journal_mode": journal_mode,
        "foreign_keys": foreign_keys,
        "table_counts": table_counts,
    }


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency providing a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

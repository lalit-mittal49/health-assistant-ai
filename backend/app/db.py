from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

_url = get_settings().database_url
engine = create_engine(_url, connect_args={"check_same_thread": False} if _url.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def ensure_schema_migrations(target_engine=engine):
    """Idempotently add columns introduced after initial table creation (SQLite-safe)."""
    if not str(target_engine.url).startswith("sqlite"):
        return
    migrations = {
        "users": [("role", "VARCHAR(20) NOT NULL DEFAULT 'patient'")],
        "cases": [
            ("clinician_review_enc", "TEXT"),
            ("reviewed_by", "INTEGER"),
            ("reviewed_at", "DATETIME"),
        ],
        "audit_log": [
            ("prev_hash", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("entry_hash", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ],
    }
    with target_engine.begin() as conn:
        for table, cols in migrations.items():
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()}
            if not existing:
                continue
            for col_name, col_def in cols:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

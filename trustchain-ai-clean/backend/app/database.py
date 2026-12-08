import os
from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./trustchain.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session


def ensure_schema(bind=engine) -> None:
    """Create tables and add columns introduced after the first release (idempotent).

    A lightweight stand-in for migrations so an existing trustchain.db keeps working.
    """
    from app import models  # noqa: F401  (registers tables)

    Base.metadata.create_all(bind=bind)
    inspector = inspect(bind)
    with bind.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in existing:
                    ddl = column.type.compile(dialect=bind.dialect)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {column.name} {ddl}'))
        if bind.dialect.name != "sqlite":
            try:
                conn.execute(text("ALTER TABLE evidence ALTER COLUMN content TYPE TEXT"))
            except Exception:
                pass
        # Records written by the first keyword-matching prototype were never checked against a source.
        conn.execute(text(
            "UPDATE claims SET status='UNVERIFIED', result='LEGACY_UNCHECKED', confidence=0 "
            "WHERE status IN ('SUPPORTED','VERIFIED') AND checked_at IS NULL"
        ))
        conn.execute(text(
            "UPDATE investigations SET decision='NEEDS_REVIEW', status='needs_review' "
            "WHERE decision IN ('LOW_RISK','MEDIUM_RISK') AND audit_mode IS NULL"
        ))
        conn.execute(text("UPDATE investigations SET status='failed' WHERE status='auditing'"))

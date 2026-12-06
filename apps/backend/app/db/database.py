import logging
from pathlib import Path
from typing import Generator
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from app.core.config import settings

logger = logging.getLogger(__name__)


def _project_root() -> Path:
    """Locate the repository root (fallback to backend dir inside Docker)."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "apps" / "backend").is_dir():
            return parent
    return here.parents[2]


def _resolve_database_url(raw_url: str) -> str:
    """Resolve DATABASE_URL with an absolute SQLite path so cwd never creates stray .db files."""
    url = (raw_url or "").strip()

    # Check if PostgreSQL driver is available; fall back to the seeded repo-root SQLite DB
    if "postgresql" in url:
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            default_db = (_project_root() / "agrinexus_dev.db").resolve()
            logger.warning(
                "psycopg2 not available. Falling back to local SQLite database at %s",
                default_db,
            )
            return f"sqlite:///{default_db.as_posix()}"
        return url

    # Keep in-memory SQLite untouched
    if url == "sqlite:///:memory:":
        return url

    # Resolve relative sqlite:/// paths against project root so no stray DBs are created
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        rel_part = url[len("sqlite:///"):]
        if not Path(rel_part).is_absolute():
            abs_path = (_project_root() / rel_part).resolve()
            return f"sqlite:///{abs_path.as_posix()}"

    return url


db_url = _resolve_database_url(settings.DATABASE_URL)

if db_url.startswith("sqlite"):
    engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
    )
else:
    engine = create_engine(
        db_url,
        pool_pre_ping=True,
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db() -> Generator:
    try:
        db = SessionLocal()
        yield db
    finally:
        db.close()

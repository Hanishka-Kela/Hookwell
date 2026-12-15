import os
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command

BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def setup_database() -> None:
    database_url = os.environ["DATABASE_URL"]
    database_name = make_url(database_url).database

    if not database_name or not database_name.endswith("_test"):
        pytest.fail("Integration tests require a database ending in '_test'")

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(config, "head")


@pytest.fixture
def db_session(setup_database: None) -> Generator[Session, None, None]:
    from app.db import SessionLocal

    session = SessionLocal()

    try:
        yield session
    finally:
        session.rollback()
        session.close()

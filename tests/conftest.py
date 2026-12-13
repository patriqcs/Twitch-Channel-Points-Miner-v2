# -*- coding: utf-8 -*-
"""Tests laufen nie gegen die echte Datenbank: `backend.db` baut seine Engine beim
Import aus DATA_DIR, deshalb wird das Verzeichnis hier gesetzt, bevor irgendein
Testmodul `backend` importiert."""
import os
import shutil
import tempfile

_base = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
_DATA_DIR = tempfile.mkdtemp(prefix="miner-tests-", dir=_base)
os.environ["DATA_DIR"] = _DATA_DIR
for _key in ("DB_PATH", "COOKIES_DIR", "LOGS_DIR"):
    os.environ.pop(_key, None)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_DATA_DIR, ignore_errors=True)


import pytest  # noqa: E402


@pytest.fixture
def db():
    """Leere Datenbank (alle Tabellen neu) für Tests, die Einstellungen lesen."""
    from sqlmodel import Session, SQLModel
    from backend.db import engine
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session

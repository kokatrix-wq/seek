import pytest

from backend.database import db


@pytest.fixture
def store_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setenv("SEEK_TFIDF", "1")
    db.init_db()
    return tmp_path

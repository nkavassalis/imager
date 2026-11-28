"""Hermetic-tier fixtures: throwaway DB + data dir per test, live data never under test."""
import pytest

from imager.db import connect, init_db
from imager.web import create_app


@pytest.fixture()
def conn(tmp_path):
    c = connect(str(tmp_path / "test.sqlite"))
    init_db(c)
    yield c
    c.close()


@pytest.fixture()
def app(tmp_path):
    # BOTH stateful paths (db + image files) are under tmp_path — the repo's
    # real ./data must never be written by the suite.
    return create_app(str(tmp_path / "app.sqlite"), str(tmp_path / "images"))


@pytest.fixture()
def client(app):
    return app.test_client()

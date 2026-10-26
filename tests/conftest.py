import os
import tempfile

os.environ["QMS_DB"] = os.path.join(tempfile.mkdtemp(), "test.sqlite")
os.environ["QMS_UPLOADS"] = tempfile.mkdtemp()
os.environ["QMS_MODE"] = "demo"
os.environ["RESET_ON_START"] = "1"
os.environ["QMS_ALLOW_RESET"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app import db  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.sqlite"))
    with TestClient(
        app, headers={"X-QTrace-Request": "1", "X-Demo-User": "quality"}
    ) as connection:
        yield connection

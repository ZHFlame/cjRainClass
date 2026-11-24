from __future__ import annotations

import os
import tempfile

os.environ.setdefault("YKT_DATA_DIR", tempfile.mkdtemp(prefix="ykt-test-"))
os.environ.setdefault("YKT_LOG_LEVEL", "WARNING")
os.environ.setdefault("YKT_INSPECT_ENABLED", "false")
os.environ.setdefault("YKT_PUSH_ENABLED", "false")
os.environ.setdefault("YKT_PLAN_ENABLED", "false")
os.environ.setdefault("YKT_CHECKIN_READBACK_ENABLED", "false")
os.environ.setdefault("YKT_CLASSROOM_TRACE", "false")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as test_client:
        yield test_client


def setup_admin(client: TestClient, password: str = "password123") -> str:
    response = client.post(
        "/api/setup", json={"name": "管理员", "student_number": "admin", "password": password}
    )
    assert response.status_code == 200, response.text
    return client.get("/api/auth/me").json()["csrf_token"]


@pytest.fixture()
def csrf(client: TestClient) -> str:
    return setup_admin(client)

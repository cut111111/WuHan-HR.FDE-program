"""测试夹具：SQLite 内存库 + 假对象存储，不碰真实 PostgreSQL/RustFS。"""

from __future__ import annotations

import os

os.environ["JWT_SECRET"] = "test-secret-0123456789abcdef0123456789abcdef"
os.environ["JWT_EXPIRES_MINUTES"] = "60"
os.environ["ADMIN_EMAIL"] = "admin@test.local"
os.environ["ADMIN_PASSWORD"] = "AdminPassw0rd!2026"
os.environ["LLM_BASE_URL"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_MODEL"] = ""

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db import Base, get_db  # noqa: E402
from app.deps import get_enqueuer  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AgentRun, User  # noqa: E402
from app.runner import execute_run  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.storage import get_storage  # noqa: E402

PASSWORD = "Passw0rd!123"
ADMIN_PASSWORD = "AdminPassw0rd!2026"


class FakeStorage:
    """内存对象存储，接口与 ObjectStorage 对齐。"""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def ensure_bucket(self) -> None:
        return None

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        import hashlib

        self.objects[key] = data
        return hashlib.sha256(data).hexdigest()

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    def presigned_url(self, key: str, expires_in: int = 300) -> str:
        return f"http://127.0.0.1:9000/{key}?sig=fake"

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def health(self) -> str:
        return "ok"


@pytest.fixture()
def db_session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture()
def users(db_session: Session) -> dict[str, User]:
    rows = {}
    for role in ("admin", "consultant", "reviewer", "viewer"):
        user = User(
            email=f"{role}@test.local",
            name=role,
            role=role,
            password_hash=hash_password(PASSWORD),
        )
        db_session.add(user)
        rows[role] = user
    db_session.commit()
    return rows


@pytest.fixture()
def queue_ids() -> list[str]:
    return []


@pytest.fixture()
def client(
    db_session: Session, storage: FakeStorage, users: dict[str, User], queue_ids: list[str]
) -> Iterator[TestClient]:
    def _get_db() -> Iterator[Session]:
        yield db_session

    def _enqueue(run_id: str, trace_id: str) -> bool:
        queue_ids.append(run_id)
        return True

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_enqueuer] = lambda: _enqueue
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def drain(db_session: Session, storage: FakeStorage, queue_ids: list[str]):
    """把入队的 run 同步执行掉，模拟 Worker 消费。"""

    def _drain() -> list[str]:
        done = []
        while queue_ids:
            run_id = queue_ids.pop(0)
            run = db_session.get(AgentRun, run_id)
            assert run is not None
            execute_run(db_session, run, storage)
            done.append(run_id)
        return done

    return _drain


def login(client: TestClient, role: str = "consultant") -> dict[str, str]:
    resp = client.post(
        "/auth/login", json={"email": f"{role}@test.local", "password": PASSWORD}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}

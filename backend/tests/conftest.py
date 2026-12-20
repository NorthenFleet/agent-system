"""
pytest 共享 fixture — 为所有后端集成测试提供共享的测试数据库和客户端。
"""
import os
import tempfile
import atexit
from pathlib import Path
import pytest
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from testing_support import validate_postgresql_test_url

# Validate opt-in integration targets before importing any application modules.
# Do not echo the URL: test launchers can inherit actual credentials.
for _key in ("COMMAND_CENTER_POSTGRES_TEST_URL", "KNOWLEDGE_TEST_DATABASE_URL"):
    _value = os.getenv(_key, "").strip()
    if _value:
        validate_postgresql_test_url(_value, _key)

_test_directory = tempfile.TemporaryDirectory(prefix="agent-system-pytest-")
atexit.register(_test_directory.cleanup)
_test_root = Path(_test_directory.name)
TEST_DATABASE_URL = "sqlite:///" + str(_test_root / "auth_test.db")
_runtime_database = _test_root / "runtime_test.db"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["UNIFIED_DATABASE_PATH"] = str(_runtime_database)
os.environ["COMMAND_CENTER_DATABASE_URL"] = "sqlite:///" + str(_runtime_database)
os.environ["WORK_RUN_DATABASE_URL"] = "sqlite:///" + str(_runtime_database)
for _key in ("SECOND_BRAIN_ENABLED", "SECOND_BRAIN_WRITE_ENABLED", "SECOND_BRAIN_WORKER_ENABLED",
             "SECOND_BRAIN_MAINTENANCE_ENABLED", "SECOND_BRAIN_PROJECTION_ENABLED", "MEMORY_VECTOR_ENABLED"):
    os.environ[_key] = "false"

from models.v2_models import Base


@pytest.fixture
def synthetic_mission_source(monkeypatch):
    """Explicit task-owner double for legacy projection/lifecycle unit tests.

    These tests intentionally use synthetic mission IDs and test a different
    owner. Real canonical provenance, failure and races are covered without
    this fixture by test_memory_candidate_handoff.py.
    """
    from services.memory_candidate_source_service import MemoryCandidateSourceService, SourceValidation

    def validate(_self, candidate):
        snapshot={'schema_version':'mission-memory-source.v1','fingerprint':'0'*64,'mission_id':candidate.get('mission_id'),
                  'plan_version':candidate.get('plan_version'),'fixture':'explicit_legacy_task_owner_double'}
        return SourceValidation(True,'synthetic_task_owner',snapshot,[])

    monkeypatch.setattr(MemoryCandidateSourceService,'validate',validate)


@pytest.fixture(scope="session")
def test_engine():
    return create_engine(TEST_DATABASE_URL, connect_args={"check_same_thread": False})


@pytest.fixture(scope="session")
def test_session_factory(test_engine):
    Base.metadata.create_all(bind=test_engine)
    yield sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def db_session(test_session_factory):
    session = test_session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def test_client(db_session):
    # Collection of service tests must not initialize the full application.
    from main import app
    from database import get_db
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    from fastapi.testclient import TestClient
    client = TestClient(app)
    yield client
    client.close()
    app.dependency_overrides.clear()


@pytest.fixture
def admin_user(db_session):
    from models.v2_models import User
    from services.auth_service import hash_password, verify_password

    existing = db_session.query(User).filter(User.username == "admin").first()
    if existing:
        # 其他测试模块可能以不同密码创建过 admin（如 test_heartbeat 用 admin123），
        # 此 fixture 的契约是 admin/test123，密码不符时重置，保证登录链路确定
        if not verify_password("test123", existing.password_hash):
            existing.password_hash = hash_password("test123")
            db_session.commit()
            db_session.refresh(existing)
        return existing

    user = User(
        username="admin",
        password_hash=hash_password("test123"),
        display_name="测试管理员",
        role="admin",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def auth_headers(test_client, admin_user):
    response = test_client.post(
        "/api/v2/auth/login",
        json={"username": "admin", "password": "test123"}
    )
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sample_task(db_session):
    from models.v2_models import Task
    from datetime import datetime, timezone

    existing = db_session.query(Task).filter(Task.task_id == "task-test-001").first()
    if existing:
        return existing

    task = Task(
        task_id="task-test-001",
        title="测试任务",
        description="这是一个测试任务",
        type="backend",
        status="pending",
        priority="high",
        assignee="admin",
        sprint=1,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


@pytest.fixture
def sample_agent(db_session):
    from models.v2_models import AgentHeartbeat
    from datetime import datetime, timezone

    heartbeat = AgentHeartbeat(
        agent_id="test-agent-001",
        status="online",
        cpu_usage=25.5,
        memory_usage=60.2,
        timestamp=datetime.now(timezone.utc),
    )
    db_session.add(heartbeat)
    db_session.commit()
    db_session.refresh(heartbeat)
    return heartbeat

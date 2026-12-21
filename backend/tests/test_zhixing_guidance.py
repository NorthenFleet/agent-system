"""Only temporary databases and fixture agents. No model calls or real mission writes."""
import asyncio
import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers.command_center_router import router
from services import zhixing_guidance as zx
from services.command_center_worker import CommandCenterWorker
from tests.test_agent_policy_context import setup_context, approved_mission
from tests.test_command_center_router import _client


def graph_source(monkeypatch, *, changed=False, bad_hash=False, readonly=True):
    catalog = json.loads(zx.SNAPSHOT.read_bytes())["catalog"]
    families = catalog["families"]
    rows = {f["id"]: [[r["name"], "", "", "", "", r["constraint"], r["permission"], "演练样例排除"]
                       for r in f.pop("objects")] for f in families}
    # This fixture uses the legacy domain-data layout. 2.9 requires packed datasets.
    model = {"name": "知行图谱", "version": "2.6.2", "families": families, "governance": catalog["governance"],
             "approval_policy": "No new execution authority; portable view excludes private data."}
    if changed:
        model["governance"].append("未经核对的定义")
    page = "".join(f'<script id="{key}" type="application/json">{json.dumps(value)}</script>'
                   for key, value in (("model", model), ("domain-data", rows), ("trace-fixture", "演练记录排除"))).encode()
    health = {"site": "zhixing-graph", "version": model["version"], "readonly": readonly,
              "sha256": "incorrect" if bad_hash else hashlib.sha256(page).hexdigest()}
    monkeypatch.setattr(zx, "_read", lambda path, limit: {"/health": json.dumps(health).encode(), "/": page}[path])


def test_catalog_auth_projection_and_new_mission_replay(tmp_path, monkeypatch):
    graph_source(monkeypatch)
    app = FastAPI()
    app.include_router(router)
    base = "/api/v3/command-center"
    assert TestClient(app).get(base + "/zhixing").status_code in (401, 403)
    client, service, *_ = _client(tmp_path, monkeypatch)
    response = client.get(base + "/zhixing")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    view = response.json()
    assert view["status"] == "live" and len(view["families"]) == 5
    assert "演练样例排除" not in response.text and "演练记录排除" not in response.text
    body = {"project_id": "document-1", "mission_type": "document", "objective": "编写隔离测试大纲",
            "idempotency_key": "zhixing-replay", "context": {"zhixing_focus": "tactics", "source": "test",
            "zhixing": {"version": "forged", "content": "外部伪造"}}}
    created = client.post(base + "/missions", json=body)
    assert created.status_code == 201
    first = created.json()["mission"]
    context = first["context"]["user_context"]
    assert context["source"] == "test"
    rule = context["zhixing"]
    assert rule["domains"] == ["project", "planning", "person", "tactics"]
    assert rule["version"] == "2.6.2" and rule["sha256"] == view["sha256"]
    assert "外部伪造" not in rule["content"] and "定义版本" in rule["content"]
    assert first["objective"] == body["objective"] and first["status"] == "received"
    graph_source(monkeypatch, changed=True)
    replay = client.post(base + "/missions", json=body).json()["mission"]
    assert replay["id"] == first["id"]
    assert replay["context"]["user_context"]["zhixing"] == rule


@pytest.mark.parametrize("case", [{"bad_hash": True}, {"changed": True}, {"readonly": False}])
def test_unapproved_data_never_reaches_live_rules(monkeypatch, case):
    graph_source(monkeypatch, **case)
    view = zx.guidance_catalog()
    assert view["status"] == "snapshot" and "未经核对" not in str(view)


def test_outage_and_damaged_snapshot(monkeypatch, tmp_path):
    def offline(*args):
        raise TimeoutError()
    monkeypatch.setattr(zx, "_read", offline)
    view = zx.guidance_catalog()
    assert view["status"] == "snapshot"
    prior = {"content": "用户已有规则", "project_id": "project-a"}
    context = zx.bind_guidance({"project_rules_refs": [prior], "zhixing_focus": ["bad"]}, "project-a", "software", view)
    assert context["zhixing"]["domains"] == ["software", "project", "planning"]
    assert context["project_rules_refs"][0] == prior and "zhixing_focus" not in context
    assert "接口契约" in context["zhixing"]["content"]
    assert zx.bind_guidance({}, "", "document", view) == {}
    broken = tmp_path / "corrupt.json"
    broken.write_text('{"catalog": {}, "checksum": "bad"}')
    monkeypatch.setattr(zx, "SNAPSHOT", broken)
    unavailable = zx.bind_guidance({}, "project-b", "document", zx.guidance_catalog())
    assert unavailable["zhixing"]["status"] == "unavailable" and "project_rules_refs" not in unavailable


def test_worker_reuses_project_bound_rules_for_execution_and_evaluation(tmp_path, monkeypatch):
    graph_source(monkeypatch)
    _, policy, _, _, context, service = setup_context(tmp_path, monkeypatch)
    worker = CommandCenterWorker(service=service, context_service=context, policy_service=policy)
    mission = approved_mission(service, worker, project_id="project-a", context={"mission_type": "document"})
    bound = mission["context"]["user_context"]["zhixing"]
    graph_source(monkeypatch, changed=True)
    pack = mission["planning_context"]
    receipt = pack["retrieval_health"]["agent_policy"]["receipt"]["project_rules_refs"][0]
    assert receipt["project_id"] == "project-a" and receipt["content_hash"] == bound["content_hash"]
    assert receipt["provenance"]["submitted_revision"] == "2.6.2"
    assert bound["sha256"] in receipt["provenance"]["submitted_source_ref"]
    planned = context.render_prompt_context(context.get_pack(pack["context_pack_id"]), max_chars=14000)
    _, execution = asyncio.run(worker._execution_context(mission, mission["steps"][0]))
    evaluation = asyncio.run(worker._bound_planning_context(mission))
    for text in (worker._planning_prompt(mission, planned), worker._step_prompt(mission, mission["steps"][0], execution),
                 worker._evaluation_prompt(mission, evaluation)):
        assert text.count(bound["content"]) == 1 and "验收记录" in text and "工作项" in text
    assert "知行图谱" not in pack["query"]
    # The second agent is outside the native policy pilot. Only an approved planning receipt can supply advice.
    other = mission["steps"][1]
    _, background = asyncio.run(worker._execution_context(mission, other))
    assert bound["content"] not in background
    assert worker._step_prompt(mission, other, background).count(bound["content"]) == 1
    assert not zx.approved_step_guidance({**mission, "project_id": "unrelated"}, "")
    assert not zx.approved_step_guidance({**mission, "plan_version": 8}, "")
    assert not zx.approved_step_guidance({**mission, "planning_context": None}, "")
    bound["content"] += "篡改"
    assert not zx.approved_step_guidance(mission, "")

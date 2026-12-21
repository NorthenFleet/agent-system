"""Exercise the real PG mission and WorkRun transactions, with no real SSH traffic."""
import threading
from concurrent.futures import ThreadPoolExecutor

from tests.test_cluster_authority_postgres import postgres_cluster_services, pytestmark
from tests.test_remote_pilot import api, pilot, approve, ready, BASE, PLAN, BODY


def test_concurrent_approved_request_has_one_transport_and_one_history(pilot,postgres_cluster_services,monkeypatch):
    p = pilot
    p.cc,p.runs = postgres_cluster_services
    monkeypatch.setattr(api,"command_center_service",p.cc)
    approve(p)
    entered, release = threading.Event(),threading.Event()
    def hold():
        entered.set()
        assert release.wait(12)
    p.on_start = hold
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(p.client.post,p.url,json=p.proof)
        try:
            assert entered.wait(10)
            second = p.client.post(p.url,json=p.proof)
            assert second.status_code == 200
            r = second.json()["remote_executions"][0]
            assert r["status"] == "dispatching" and r["run_id"]
        finally:
            release.set()
        response = future.result(timeout=10)
    assert response.status_code == 200
    end = response.json()["remote_executions"][0]
    assert end["run_id"] == r["run_id"] and end["status"] == "confirmed"
    assert len(p.calls) == 1 and [e["sequence"] for e in end["events"]] == [1,2,3]
    assert p.client.post(PLAN,json=BODY).json()["id"] == p.mid


def test_concurrent_registration_returns_one_mission(pilot,postgres_cluster_services,monkeypatch):
    p = pilot
    p.cc,p.runs = postgres_cluster_services
    monkeypatch.setattr(api,"command_center_service",p.cc)
    barrier = threading.Barrier(2)
    def submit(_):
        barrier.wait(5)
        response = p.client.post(PLAN,json=dict(BODY,request_id="remote-race-pg"))
        assert response.status_code == 201
        return response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first,second = pool.map(submit,range(2))
    assert first["id"] == second["id"]
    assert first["remote_executions"] == second["remote_executions"]
    assert not p.calls

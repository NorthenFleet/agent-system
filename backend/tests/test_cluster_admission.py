"""Admission uses only synthetic inventory and inert files under pytest's tmp_path."""
import base64
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os

import pytest

from services.cluster_admission import admission, binding_digest
from services.cluster_execution import ExecutionBlocked, SSHCredential


ADMIN = {"sub": "42", "role": "admin", "auth_mode": "authenticated", "type": "access"}
PREFIX = "CLUSTER_HOST_INFO_"
ADDRESS = "100.100.42.1"


def host_record(byte=b"A"):
    # Structurally shaped, inert Ed25519 public host record. There is no SSH call.
    blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + byte * 32
    return f"{ADDRESS} ssh-ed25519 {base64.b64encode(blob).decode()}\n"


@pytest.fixture
def ready(tmp_path, monkeypatch):
    directory = tmp_path.resolve() / "probe"
    directory.mkdir(mode=0o700)
    for name, text in [("id_ed25519", "inert-key-A"), ("known_hosts", host_record())]:
        (directory / name).write_text(text)
        (directory / name).chmod(0o600)
    for key, value in {
        "ENABLED": "1", "RESTRICTED": "1", "NODE_ID": "fixture", "TAILSCALE_ID": "nTest",
        "USER": "clusterprobe", "CREDENTIAL_DIR": str(directory),
    }.items():
        monkeypatch.setenv(PREFIX + key, value)
    stamp = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "generated_at": stamp, "discovery": {"state": "fresh", "observed_at": stamp},
        "nodes": [{
            "node_id": "fixture", "tailscale_id": "nTest", "managed": True,
            "identity_status": "confirmed", "os": "linux", "maintenance": False,
            "addresses": [ADDRESS], "telemetry": {"state": "fresh", "source": "ssh", "observed_at": stamp},
            "network": {"state": "online", "expired": False, "observed_at": stamp},
        }],
    }
    return snapshot, directory


def denied(snapshot, *, login_required=True, principal=ADMIN):
    report, credentials = admission(snapshot, login_required=login_required, principal=principal)
    assert not credentials and report["enabled"] is False
    assert not any(n["eligible"] for n in report["nodes"])
    assert report["blockers"] or any(n["blockers"] for n in report["nodes"])
    return report


@pytest.mark.parametrize("os_name", ["linux", "macOS"])
def test_only_one_authorized_remote_is_admitted_and_report_is_public_safe(ready, os_name):
    snapshot, root = ready
    snapshot["nodes"][0]["os"] = os_name
    other = dict(deepcopy(snapshot["nodes"][0]), node_id="other", tailscale_id="nOther",
                 addresses=["100.100.42.2"])
    snapshot["nodes"].append(other)
    original = deepcopy(snapshot)
    report, credentials = admission(snapshot, login_required=True, principal=ADMIN)
    assert report["enabled"] and not report["blockers"]
    assert [n["node_id"] for n in report["nodes"] if n["eligible"]] == ["fixture"]
    assert credentials == {"fixture": SSHCredential("fixture", "nTest", "clusterprobe", root,
                                                   root / "id_ed25519", root / "known_hosts")}
    public = json.dumps(report)
    for secret in (str(root), "inert-key-A", "clusterprobe", ADDRESS, binding_digest(credentials["fixture"])):
        assert secret not in public
    assert snapshot == original


@pytest.mark.parametrize("key", ["ENABLED", "RESTRICTED", "NODE_ID", "TAILSCALE_ID", "USER", "CREDENTIAL_DIR"])
def test_unset_operator_option_never_enables_execution(ready, monkeypatch, key):
    snapshot, _ = ready
    monkeypatch.delenv(PREFIX + key)
    denied(snapshot)


@pytest.mark.parametrize("key,value", [
    ("ENABLED", "yes"), ("RESTRICTED", "false"), ("NODE_ID", "other"), ("TAILSCALE_ID", "nWrong"),
    ("USER", "root"), ("USER", "admin"), ("USER", "operator"), ("USER", "clusterprobe@other"),
])
def test_no_generic_identity_or_implicit_grant(ready, monkeypatch, key, value):
    snapshot, _ = ready
    monkeypatch.setenv(PREFIX + key, value)
    denied(snapshot)


@pytest.mark.parametrize("principal", [
    {}, dict(ADMIN, role="user"), dict(ADMIN, auth_mode="development"), dict(ADMIN, type="refresh"),
    dict(ADMIN, sub="alice"), dict(ADMIN, sub=True), dict(ADMIN, sub="１"), dict(ADMIN, sub="-1"),
])
def test_real_numeric_admin_required(ready, principal):
    snapshot, _ = ready
    denied(snapshot, principal=principal)
    denied(snapshot, login_required=False)


@pytest.mark.parametrize("field,value", [
    ("identity_status", "unconfirmed"), ("managed", False), ("maintenance", True), ("os", "Windows"),
    ("role", "control"), ("is_self", True), ("addresses", [1681915905, ADDRESS]),
    ("addresses", ["192.168.1.3", "fd7a:115c:a1e0::1"]), ("addresses", ["100.100.42.2"]),
    ("network.state", "offline"), ("network.expired", True), ("telemetry.source", "local"),
    ("telemetry.source", None), ("telemetry.state", "stale"), ("telemetry.observed_at", "not-a-time"),
    ("network.observed_at", "2000-01-01T00:00:00Z"), ("tailscale_id", "nReassigned"),
])
def test_inventory_must_be_fresh_managed_remote_and_pinned(ready, field, value):
    snapshot, _ = ready
    node = snapshot["nodes"][0]
    if "." in field:
        group, field = field.split(".")
        node = node[group]
    node[field] = value
    denied(snapshot)


def test_conflicting_discovery_or_ambiguous_identity_is_blocked(ready):
    snapshot, _ = ready
    invalid = deepcopy(snapshot)
    invalid["discovery"]["observed_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    denied(invalid)
    for patch in ({"node_id": "another"}, {"tailscale_id": "nAlias"},
                  {"node_id": "another", "tailscale_id": "nAlias"}):
        duplicate = dict(snapshot["nodes"][0], **patch)
        denied(dict(snapshot, nodes=[*snapshot["nodes"], duplicate]))


@pytest.mark.parametrize("fault", [
    "symlink", "hardlink", "loose_key", "shared_dir", "collector_hosts",
    "empty_key", "wildcard_hosts", "extra_hosts", "missing_hosts", "in_ssh",
])
def test_rejects_unsafe_or_shared_material_without_leaking_details(ready, monkeypatch, fault):
    snapshot, root = ready
    key, hosts = root / "id_ed25519", root / "known_hosts"
    if fault == "symlink":
        key.rename(root / "real")
        key.symlink_to(root / "real")
    elif fault == "hardlink":
        os.link(key, root / "alias")
    elif fault == "loose_key":
        key.chmod(0o644)
    elif fault == "shared_dir":
        root.chmod(0o755)
    elif fault == "collector_hosts":
        monkeypatch.setenv("CLUSTER_KNOWN_HOSTS", str(hosts))
    elif fault == "empty_key":
        key.write_bytes(b"")
    elif fault == "wildcard_hosts":
        hosts.write_text(host_record().replace(ADDRESS, "*"))
    elif fault == "extra_hosts":
        hosts.write_text(host_record() + host_record(b"B"))
    elif fault == "missing_hosts":
        hosts.unlink()
    elif fault == "in_ssh":
        monkeypatch.setenv("HOME", str(root.parent))
        shared = root.parent / ".ssh"
        shared.mkdir(mode=0o700)
        root.rename(shared / "nested")
        monkeypatch.setenv(PREFIX + "CREDENTIAL_DIR", str(shared / "nested"))
    assert str(root) not in json.dumps(denied(snapshot))


def test_approval_binding_tracks_identity_and_rotation_without_reading_private_key(ready, monkeypatch):
    snapshot, root = ready
    # Protect against a later change that would open the key to compute a digest.
    from pathlib import Path
    old_open, old_path_open = os.open, Path.open
    def safe_open(path, *args, **kwargs):
        assert Path(path) != root / "id_ed25519"
        return old_open(path, *args, **kwargs)
    def safe_path_open(path, *args, **kwargs):
        assert path != root / "id_ed25519"
        return old_path_open(path, *args, **kwargs)
    monkeypatch.setattr(os, "open", safe_open)
    monkeypatch.setattr(Path, "open", safe_path_open)
    _, credentials = admission(snapshot, login_required=True, principal=ADMIN)
    credential = credentials["fixture"]
    original = binding_digest(credential)
    assert original == binding_digest(credential)
    assert binding_digest(replace(credential, tailscale_id="nDifferent")) != original
    (root / "known_hosts").write_text(host_record(b"B"))
    rotated = binding_digest(credential)
    assert rotated != original
    fresh_key = root / "fixture_rotated"
    fresh_key.write_text("inert-key-B")
    fresh_key.chmod(0o600)
    fresh_key.replace(credential.private_key)
    assert binding_digest(credential) != rotated
    credential.private_key.chmod(0o644)
    with pytest.raises(ExecutionBlocked):
        binding_digest(credential)

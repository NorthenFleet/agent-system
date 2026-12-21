"""Single-host admission for the read-only host.info operation.

Operator configuration belongs to the backend service environment only:
  CLUSTER_HOST_INFO_NODE_ID=<one managed node ID>
  CLUSTER_HOST_INFO_TAILSCALE_ID=<its confirmed stable ID>
  CLUSTER_HOST_INFO_USER=clusterprobe
  CLUSTER_HOST_INFO_CREDENTIAL_DIR=<canonical absolute dedicated directory>
  CLUSTER_HOST_INFO_RESTRICTED=1
  CLUSTER_HOST_INFO_ENABLED=1

Provision a service-owned 0700 directory outside ~/.ssh. Supply an independent
0600 id_ed25519 and 0600 known_hosts with one independently verified line
"<tailnet IPv4> ssh-ed25519 <base64 public host key>". Never reuse collector
credentials. Before setting RESTRICTED=1, independently verify that the
dedicated remote account has no general shell, sudo or forwarding rights and
forces only /usr/bin/uname -srm. This attestation cannot be proved locally.
Set ENABLED last and restart the service. Unset it and restart to disable.
Successful admission never replaces the separate command-center approval.
"""
from __future__ import annotations

import base64
from collections import Counter
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat

from services.cluster_execution import (
    ExecutionBlocked, OperationRequest, SSHCredential, _node_blockers, _now,
)


_PREFIX = "CLUSTER_HOST_INFO_"
_TAILNET = ipaddress.IPv4Network("100.64.0.0/10")


def _addresses(node: dict) -> list[str]:
    addresses = []
    if not isinstance(node.get("addresses"), list):
        return addresses
    for value in node["addresses"]:
        if not isinstance(value, str):
            # The transport also recognizes integer IPs. Reject non-text input
            # rather than pinning a different address than it would select.
            return []
        try:
            if ipaddress.IPv4Address(value) in _TAILNET:
                addresses.append(value)
        except ValueError:
            continue
    return addresses


def _material(credential: SSHCredential) -> tuple[str, str]:
    """Return the one trusted address and a private, rotation-sensitive binding."""
    try:
        request = OperationRequest(request_id="admission-check", operation="host.info",
                                   node_id=credential.node_id, tailscale_id=credential.tailscale_id)
        root = credential.directory
        if credential.user != "clusterprobe":
            raise ExecutionBlocked("restricted_account_required")
        if (root.resolve(strict=True) != root or ".ssh" in (p.casefold() for p in root.parts)
                or not re.fullmatch(r"[\w./-]+", str(root))
                or credential.private_key != root / "id_ed25519"
                or credential.known_hosts != root / "known_hosts"):
            raise ExecutionBlocked("unsafe_credential_files")
        credential.validate(request)
        key = credential.private_key.stat(follow_symlinks=False)
        if not stat.S_ISREG(key.st_mode) or not 0 < key.st_size <= 65536:
            raise ExecutionBlocked("unsafe_credential_files")
        # Never open or copy the private key. Its inode and nanosecond change
        # metadata invalidate earlier approvals on replacement or in-place edits.
        key_version = [key.st_dev, key.st_ino, key.st_size, key.st_mtime_ns, key.st_ctime_ns]
        descriptor = os.open(credential.known_hosts, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            hosts = os.fstat(stream.fileno())
            if (not stat.S_ISREG(hosts.st_mode) or hosts.st_uid != os.getuid()
                    or hosts.st_nlink != 1 or hosts.st_mode & 0o077 or not 0 < hosts.st_size <= 4096):
                raise ExecutionBlocked("unsafe_credential_files")
            raw = stream.read(4097)
        match = re.fullmatch(rb"([0-9.]+)[ \t]+ssh-ed25519[ \t]+([A-Za-z0-9+/=]+)\r?\n?", raw)
        if not match:
            raise ExecutionBlocked("host_trust_invalid")
        address = match[1].decode("ascii")
        blob = base64.b64decode(match[2], validate=True)
        if (ipaddress.IPv4Address(address) not in _TAILNET or len(blob) != 51
                or not blob.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20")):
            raise ExecutionBlocked("host_trust_invalid")
        binding = ["host.info.v1", credential.node_id, credential.tailscale_id,
                   credential.user, str(root), key_version, hashlib.sha256(raw).hexdigest()]
        return address, hashlib.sha256(json.dumps(binding, separators=(",", ":")).encode()).hexdigest()
    except ExecutionBlocked:
        raise
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
        raise ExecutionBlocked("unsafe_credential_files") from None


def binding_digest(credential: SSHCredential) -> str:
    """For internal approval binding only. Never return the digest to a client."""
    return _material(credential)[1]


def admission(snapshot: dict, *, login_required: bool, principal: dict) -> tuple[dict, dict]:
    """Read server-owned configuration and snapshot. Never start or authorize SSH."""
    config = {name: os.getenv(_PREFIX + name, "") for name in
              ("ENABLED", "RESTRICTED", "USER", "NODE_ID", "TAILSCALE_ID", "CREDENTIAL_DIR")}
    blockers = []
    if config["ENABLED"] != "1":
        blockers.append("execution_not_activated")
    principal = principal if isinstance(principal, dict) else {}
    if (login_required is not True or principal.get("auth_mode") not in (None, "authenticated")
            or principal.get("type") not in (None, "access")):
        blockers.append("production_login_required")
    if principal.get("role") != "admin" or not re.fullmatch(r"[0-9]{1,20}", str(principal.get("sub", ""))):
        blockers.append("administrator_required")
    if config["RESTRICTED"] != "1" or config["USER"] != "clusterprobe":
        blockers.append("restricted_account_required")
    if not all(config[k] for k in ("NODE_ID", "TAILSCALE_ID", "CREDENTIAL_DIR")):
        blockers.append("dedicated_credentials_not_configured")

    snapshot = snapshot if isinstance(snapshot, dict) else {}
    inventory = snapshot.get("nodes")
    nodes = [n for n in inventory if isinstance(n, dict)] if isinstance(inventory, list) else []
    node_counts = Counter(n.get("node_id") for n in nodes if isinstance(n.get("node_id"), str))
    tail_counts = Counter(n.get("tailscale_id") for n in nodes if isinstance(n.get("tailscale_id"), str))
    address_counts = Counter(addr for n in nodes for addr in _addresses(n))
    if config["NODE_ID"] and not any(
        n.get("node_id") == config["NODE_ID"] and n.get("managed") is True for n in nodes
    ):
        blockers.append("managed_node_required")

    now = _now()
    rows, credentials = [], {}
    for node in nodes:
        if node.get("managed") is not True:
            continue
        node_id = node.get("node_id") if isinstance(node.get("node_id"), str) else ""
        tail_id = node.get("tailscale_id") if isinstance(node.get("tailscale_id"), str) else ""
        try:
            reasons = _node_blockers(snapshot, node, now)
        except (AttributeError, TypeError, OverflowError):
            reasons = ["invalid_inventory"]
        if node_id != config["NODE_ID"] or tail_id != config["TAILSCALE_ID"]:
            reasons.append("identity_mismatch")
        if node_counts[node_id] != 1 or tail_counts[tail_id] != 1:
            reasons.append("ambiguous_identity")
        telemetry = node.get("telemetry")
        if (not isinstance(telemetry, dict) or telemetry.get("source") != "ssh"
                or node.get("is_self", False) is not False
                or str(node.get("role", "")).strip().lower() == "control"):
            reasons.append("remote_node_required")
        addresses = _addresses(node)
        if len(addresses) != 1 or address_counts[addresses[0]] != 1:
            reasons.append("tailnet_address_required")
        if not blockers and not reasons:
            root = Path(config["CREDENTIAL_DIR"])
            credential = SSHCredential(node_id, tail_id, config["USER"], root,
                                       root / "id_ed25519", root / "known_hosts")
            try:
                address, _ = _material(credential)
                if address == addresses[0]:
                    credentials[node_id] = credential
                else:
                    reasons.append("host_trust_mismatch")
            except ExecutionBlocked as error:
                reasons.append(str(error))
        rows.append({"node_id": node_id, "tailscale_id": tail_id,
                     "eligible": node_id in credentials, "blockers": reasons})
    return {"enabled": bool(credentials), "blockers": blockers, "nodes": rows}, credentials

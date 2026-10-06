"""Private descriptor handoff for workload ownership and prelaunch failure proof.

These are trusted same-user process contracts, not a sandbox or authorization
boundary. An inherited flock keeps ownership until its last duplicate closes.
Never explicitly unlock a lease after passing it to another process.
"""
from __future__ import annotations

import json
import os
import re
import stat

LEASE_ENV = "CLAUDE_HARNESS_LIFETIME_FDS"
RECEIPT_ENV = "CLAUDE_HARNESS_PRELAUNCH_RECEIPT"
CONTRACT_FIELDS = {"schema_version", "run_id", "request_sha256", "resolved_request_sha256", "nonce"}


def _descriptor(fd):
    if type(fd) is not int or fd < 3:
        raise ValueError("Lifetime descriptor must be an inherited private file")
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Lifetime descriptor must be an inherited private file")
    return {"fd": fd, "device": info.st_dev, "inode": info.st_ino}


def lease_manifest(run_id, descriptors):
    return json.dumps({"run_id": run_id, "leases": [_descriptor(fd) for fd in sorted(set(descriptors))]})


def inherited_leases(environment, run_id):
    raw = environment.get(LEASE_ENV)
    if raw is None:
        return ()
    if len(raw) > 8192:
        raise ValueError("Lifetime handoff exceeds its bound")
    value = json.loads(raw)
    if (not isinstance(value, dict) or set(value) != {"run_id", "leases"}
            or value["run_id"] != run_id or not isinstance(value["leases"], list)
            or not 1 <= len(value["leases"]) <= 8):
        raise ValueError("Lifetime handoff does not match this run")
    descriptors = []
    for entry in value["leases"]:
        if not isinstance(entry, dict) or entry != _descriptor(entry.get("fd")):
            raise ValueError("Lifetime descriptor identity changed")
        descriptors.append(entry["fd"])
    if len(set(descriptors)) != len(descriptors):
        raise ValueError("Duplicate lifetime descriptor")
    return tuple(descriptors)


def valid_contract(value):
    return (isinstance(value, dict) and set(value) == CONTRACT_FIELDS
            and type(value["schema_version"]) is int and value["schema_version"] == 1
            and isinstance(value["run_id"], str)
            and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", value["run_id"]) is not None
            and all(isinstance(value[field], str) and re.fullmatch(r"[0-9a-f]{64}", value[field])
                    for field in ("request_sha256", "resolved_request_sha256", "nonce")))


class PrelaunchReceipt:
    """Consume the coordinator-only receipt channel before any task can start."""

    def __init__(self, run_id):
        self.fd = None
        self.contract = None
        raw = os.environ.pop(RECEIPT_ENV, None)
        if raw is None:
            return
        if len(raw) > 8192:
            raise ValueError("Prelaunch handoff exceeds its bound")
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) != {"descriptor", "contract"}
                or not valid_contract(value["contract"]) or value["contract"]["run_id"] != run_id
                or not isinstance(value["descriptor"], dict)
                or value["descriptor"] != _descriptor(value["descriptor"].get("fd"))):
            raise ValueError("Prelaunch handoff identity does not match this run")
        self.fd = value["descriptor"]["fd"]
        self.contract = value["contract"]
        if os.fstat(self.fd).st_size:
            self.close()
            raise ValueError("Prelaunch receipt was already used")

    def reject(self, error):
        if self.fd is not None:
            receipt = {**self.contract, "status": "prelaunch_failed", "worker_launch_attempted": False,
                       "error_type": type(error).__name__}
            raw = json.dumps(receipt, sort_keys=True).encode("utf-8")
            with os.fdopen(os.dup(self.fd), "wb", closefd=True) as output:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
            self.close()

    def close(self):
        # Call before Popen/exec, including a launch attempt that raises. A task
        # can never inherit this receipt FD or manufacture prelaunch failure.
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def receipt_manifest(fd, contract):
    if not valid_contract(contract):
        raise ValueError("Invalid coordinator launch contract")
    return json.dumps({"descriptor": _descriptor(fd), "contract": contract})

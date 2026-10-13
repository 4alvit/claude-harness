"""Host-owned, finite schedules for reviewed code workflows on one machine.

SQLite preserves intent and counters; a per-campaign lease serializes drivers.
Each attempt consumes a worst-case job reservation before workflow creation.
Only an explicit host review can schedule another attempt. Nothing here grants
acceptance, integrates code, publishes changes or replays uncertain execution.
"""
from __future__ import annotations

import json
import re
import time
import uuid

import coordinator_jobs as jobs
from coordinator_workflows import WorkflowStore, TERMINAL as WORKFLOW_TERMINAL, _digest, _number, _text

TERMINAL = frozenset({"finished", "halted", "cancelled", "uncertain"})
PATTERN = r"campaign-[0-9a-f]{32}"


class CampaignStore:
    def __init__(self, store):
        self.store = store
        self.workflows = WorkflowStore(store)
        self.directory = jobs._private_directory(store.state_dir / "campaigns")
        with store._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                fingerprint TEXT NOT NULL, spec TEXT NOT NULL, checkpoint TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                paused INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0)""")

    def _row(self, identifier, db=None):
        if not isinstance(identifier, str) or not re.fullmatch(PATTERN, identifier):
            raise ValueError("Invalid campaign ID")
        if db is None:
            with self.store._db() as connection:
                return self._row(identifier, connection)
        row = db.execute("SELECT * FROM campaigns WHERE campaign_id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Unknown campaign ID")
        row = dict(row)
        if _digest(json.loads(row["spec"])) != row["fingerprint"]:
            raise ValueError("Campaign specification fingerprint changed")
        return row

    def _save(self, identifier, state):
        with self.store._db() as db:
            self._row(identifier, db)
            db.execute("UPDATE campaigns SET checkpoint=?,updated_at=? WHERE campaign_id=?",
                       (jobs._json(state), jobs._now(), identifier))
            db.commit()

    def _spec(self, value):
        fields = {"workflow", "max_attempts", "max_jobs", "total_timeout", "interval_seconds"}
        if not isinstance(value, dict) or set(value) != fields:
            raise ValueError("Campaign needs exactly workflow, max_attempts, max_jobs, total_timeout and interval_seconds")
        result = {**value, "workflow": self.workflows._spec(value["workflow"])}
        _number(result["max_attempts"], "max_attempts", 1, 300, integer=True)
        _number(result["max_jobs"], "max_jobs", 2, 3000, integer=True)
        _number(result["total_timeout"], "total_timeout", 1, 31 * 86400)
        _number(result["interval_seconds"], "interval_seconds", 0, 86400)
        if result["workflow"]["max_jobs"] > result["max_jobs"]:
            raise ValueError("Campaign job budget cannot fit one workflow reservation")
        return result

    def create(self, spec, key):
        self.store.assert_runtime_current()
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise ValueError("Campaign key must contain 1..128 simple ASCII identifier characters")
        spec = self._spec(spec)
        fingerprint = _digest(spec)
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM campaigns WHERE idempotency_key=?", (key,)).fetchone()
            if row:
                if row["fingerprint"] != fingerprint:
                    raise ValueError("Campaign key already identifies another specification")
                identifier, duplicate = row["campaign_id"], True
            else:
                identifier, duplicate = "campaign-" + uuid.uuid4().hex, False
                now = time.time()
                state = {"state": "scheduled", "deadline": now + spec["total_timeout"],
                         "next_due": now, "attempts_started": 0, "jobs_reserved": 0,
                         "workflow_id": None, "pending_workflow": None, "attempts": [], "reason": None}
                db.execute("INSERT INTO campaigns(campaign_id,idempotency_key,fingerprint,spec,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                           (identifier, key, fingerprint, jobs._json(spec), jobs._json(state), jobs._now(), jobs._now()))
            db.commit()
        return {**self.status(identifier), "deduplicated": duplicate}

    def status(self, identifier):
        row = self._row(identifier)
        state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
        workflow = self.workflows.status(state["workflow_id"]) if state["workflow_id"] else None
        return {"campaign_id": identifier, **{k: v for k, v in state.items() if k not in {"pending_workflow", "attempts"}},
                "paused": bool(row["paused"]), "cancel_requested": bool(row["cancel_requested"]),
                "spec_sha256": row["fingerprint"], "workflow_spec_sha256": _digest(spec["workflow"]),
                "limits": {k: v for k, v in spec.items() if k != "workflow"},
                "remaining_seconds": max(0, state["deadline"] - time.time()),
                "remaining_job_reservations": spec["max_jobs"] - state["jobs_reserved"],
                "attempts": state["attempts"][-5:], "attempt_history_truncated": len(state["attempts"]) > 5,
                "workflow": workflow, "independently_accepted": False}

    def list(self, limit=20):
        _number(limit, "limit", 1, 20, integer=True)
        with self.store._db() as db:
            ids = [r[0] for r in db.execute("SELECT campaign_id FROM campaigns ORDER BY created_at DESC LIMIT ?", (limit,))]
        keys = {"campaign_id", "state", "paused", "cancel_requested", "attempts_started", "jobs_reserved", "workflow_id", "next_due", "remaining_seconds", "reason"}
        return [{k: v for k, v in self.status(identifier).items() if k in keys} for identifier in ids]

    def _control(self, identifier, field, value):
        self.store.assert_runtime_current()
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(identifier, db)
            if field == "paused" and json.loads(row["checkpoint"])["state"] in TERMINAL:
                raise ValueError("A terminal campaign cannot be paused or resumed")
            db.execute(f"UPDATE campaigns SET {field}=?,updated_at=? WHERE campaign_id=?", (value, jobs._now(), identifier))
            db.commit()
        return self.status(identifier)

    def pause(self, identifier):
        return self._control(identifier, "paused", 1)

    def resume(self, identifier):
        return self._control(identifier, "paused", 0)

    def cancel(self, identifier):
        self._control(identifier, "cancel_requested", 1)
        # A driver may be waiting inside a host check while holding the campaign
        # lease. Publish the underlying cancellation flag without waiting for it;
        # workflow checks poll that flag and WorkflowStore.cancel is lease-safe.
        state = json.loads(self._row(identifier)["checkpoint"])
        workflow_id = state["workflow_id"]
        pending = state["pending_workflow"]
        if workflow_id is None and pending:
            with self.store._db() as db:
                row = db.execute("SELECT workflow_id,fingerprint FROM workflows WHERE idempotency_key=?", (pending["key"],)).fetchone()
            if row:
                if row["fingerprint"] != _digest(pending["spec"]):
                    raise ValueError("Reserved workflow specification changed")
                workflow_id = row["workflow_id"]
        if workflow_id:
            self.workflows.cancel(workflow_id)
        return self.tick(identifier)

    def _lease(self, identifier):
        self._row(identifier)
        directory = jobs._private_directory(self.directory / identifier)
        return jobs._lease(directory / "advance.lock")

    def _recover(self, identifier, state, *, cancelling=False):
        """Recover a pure SQLite create after a lost acknowledgement, without dispatch."""
        pending = state["pending_workflow"]
        if not pending:
            return
        with self.store._db() as db:
            row = db.execute("SELECT * FROM workflows WHERE idempotency_key=?", (pending["key"],)).fetchone()
            if not row:
                return
            workflow_id = row["workflow_id"]
            if row["fingerprint"] != _digest(pending["spec"]):
                raise ValueError("Reserved workflow specification changed")
        # Keep this verified identity even if a foreign driver currently holds
        # its lock. Explicit cancellation must still be able to address it.
        state["workflow_id"] = workflow_id
        state["attempts"][-1]["workflow_id"] = workflow_id
        state["pending_workflow"] = None
        directory = jobs._private_directory(self.workflows.directory / workflow_id)
        lease = jobs._lease(directory / "advance.lock")
        if lease is None:
            raise ValueError("Reserved workflow has an unexpected active driver")
        try:
            with self.store._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = self.workflows._row(workflow_id, db)
                if row["fingerprint"] != _digest(pending["spec"]):
                    raise ValueError("Reserved workflow specification changed")
                checkpoint = json.loads(row["checkpoint"])
                if cancelling:
                    # The cancellation path may already have stopped this
                    # workflow. Recover only its identity, never its checkpoint.
                    pass
                elif checkpoint["phase"] != "start" or checkpoint["jobs_used"] or checkpoint["state"] != "running":
                    raise ValueError("Reserved workflow was advanced outside its campaign")
                else:
                    # Creation has no external effects. Cap its saved absolute deadline
                    # before this campaign ever advances it, including after a crash.
                    checkpoint["deadline"] = min(checkpoint["deadline"], state["deadline"], pending["deadline"])
                    db.execute("UPDATE workflows SET checkpoint=? WHERE workflow_id=?", (jobs._json(checkpoint), workflow_id))
                db.commit()
        finally:
            lease.close()
        state.update(state="running", pending_workflow=None)
        self._save(identifier, state)

    def _observe(self, state, workflow):
        attempt = state["attempts"][-1]
        attempt.update(workflow_state=workflow["state"], candidate_id=workflow.get("candidate_id"), jobs_used=workflow["jobs_used"])
        if workflow["state"] in WORKFLOW_TERMINAL:
            if workflow["state"] == "uncertain" or workflow.get("execution_may_be_live"):
                state.update(state="uncertain", reason="Workflow execution or evidence uncertain; inspect without replay")
            else:
                state.update(state="awaiting_review", reason="Explicit host review and evidence required before another attempt")

    def tick(self, identifier):
        self.store.assert_runtime_current()
        lease = self._lease(identifier)
        if lease is None:
            return {**self.status(identifier), "tick_busy": True}
        try:
            row = self._row(identifier)
            state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
            was_uncertain = state["state"] == "uncertain"
            if state["state"] in TERMINAL and not row["cancel_requested"]:
                return self.status(identifier)
            try:
                self._recover(identifier, state, cancelling=bool(row["cancel_requested"]))
                row = self._row(identifier)  # Observe controls written while recovering.
                expired = time.time() >= state["deadline"]
                if row["cancel_requested"] or expired:
                    terminal = "uncertain" if was_uncertain else ("cancelled" if row["cancel_requested"] else "halted")
                    if state["workflow_id"]:
                        workflow = self.workflows.cancel(state["workflow_id"])
                        self._observe(state, workflow)
                        if workflow["state"] not in WORKFLOW_TERMINAL:
                            terminal = "cancelling"
                        elif state["state"] == "uncertain":
                            terminal = "uncertain"
                    state.update(state=terminal, reason="Campaign cancellation requested" if row["cancel_requested"] else "Campaign deadline exhausted")
                    self._save(identifier, state)
                elif row["paused"] or state["state"] == "awaiting_review":
                    pass
                elif state["pending_workflow"]:
                    self.workflows.create(state["pending_workflow"]["spec"], state["pending_workflow"]["key"])
                    self._recover(identifier, state)
                elif state["workflow_id"]:
                    self._observe(state, self.workflows.advance(state["workflow_id"]))
                    self._save(identifier, state)
                elif time.time() >= state["next_due"]:
                    remaining = state["deadline"] - time.time()
                    if (state["attempts_started"] >= spec["max_attempts"]
                            or state["jobs_reserved"] + spec["workflow"]["max_jobs"] > spec["max_jobs"] or remaining < 1):
                        state.update(state="halted", reason="Campaign attempt, job reservation or time budget exhausted")
                    else:
                        workflow = {**spec["workflow"], "total_timeout": min(spec["workflow"]["total_timeout"], remaining)}
                        workflow["per_job_timeout"] = min(workflow["per_job_timeout"], workflow["total_timeout"])
                        state["attempts_started"] += 1
                        state["jobs_reserved"] += workflow["max_jobs"]
                        key = f"{identifier}:attempt:{state['attempts_started']}"
                        state["pending_workflow"] = {"key": key, "spec": workflow, "deadline": time.time() + workflow["total_timeout"]}
                        state["attempts"].append({"number": state["attempts_started"], "workflow_key": key,
                                                  "workflow_id": None, "observed_source_head": jobs._git(workflow["workdir"], "rev-parse", "HEAD"),
                                                  "reserved_jobs": workflow["max_jobs"], "review": None})
                        state.update(state="starting", reason=None)
                    self._save(identifier, state)
            except (ValueError, OSError, KeyError, TypeError):
                state.update(state="uncertain", reason="Campaign validation or workflow operation failed; inspect retained state without replay")
                self._save(identifier, state)
            return self.status(identifier)
        finally:
            lease.close()

    def review(self, identifier, workflow_id, decision, notes, evidence):
        self.store.assert_runtime_current()
        if decision not in {"continue", "finish"}:
            raise ValueError("Review decision must be continue or finish")
        _text(notes, "review notes", 1024)
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 8:
            raise ValueError("Review requires 1..8 evidence references")
        for item in evidence:
            _text(item, "evidence reference", 1024)
        receipt = {"decision": decision, "notes": notes, "evidence": evidence}
        lease = self._lease(identifier)
        if lease is None:
            raise ValueError("Campaign driver busy; retry the same review")
        try:
            row = self._row(identifier)
            state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
            attempt = next((a for a in state["attempts"] if a["workflow_id"] == workflow_id), None)
            if attempt is None:
                raise ValueError("Review must identify this campaign's exact workflow")
            if attempt["review"]:
                if {k: attempt["review"][k] for k in receipt} != receipt:
                    raise ValueError("Workflow already has a different host decision")
                return self.status(identifier)
            if state["state"] != "awaiting_review" or state["workflow_id"] != workflow_id or row["cancel_requested"]:
                raise ValueError("Campaign is not awaiting this workflow's host review")
            workflow = self.workflows.status(workflow_id)
            if workflow["state"] not in WORKFLOW_TERMINAL - {"uncertain"} or workflow.get("execution_may_be_live"):
                raise ValueError("Cannot review uncertain or active workflow execution")
            attempt["review"] = {**receipt, "recorded_at": jobs._now(), "independently_accepted": False}
            if decision == "finish":
                state.update(state="finished", reason="Host ended campaign after review")
            elif (time.time() >= state["deadline"] or state["attempts_started"] >= spec["max_attempts"]
                  or state["jobs_reserved"] + spec["workflow"]["max_jobs"] > spec["max_jobs"]):
                state.update(state="finished", reason="Reviewed; no further attempt fits campaign limits")
            else:
                state.update(state="scheduled", workflow_id=None, next_due=time.time() + spec["interval_seconds"], reason=None)
            self._save(identifier, state)
            return self.status(identifier)
        finally:
            lease.close()

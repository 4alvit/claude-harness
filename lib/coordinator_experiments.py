"""Bounded, host-reviewed strategy comparisons over existing code workflows.

An experiment changes only implementation guidance and narrows the host's
tools/skills. It never changes acceptance criteria, installs a strategy, or
turns a worker's self-report into independent acceptance. Worktree isolation
preserves source comparisons; it is not an operating-system sandbox.
"""
from __future__ import annotations

import json
import re
import time
import uuid

import code_candidates
import coordinator_jobs as jobs
from coordinator_workflows import WorkflowStore, TERMINAL as WORKFLOW_TERMINAL, _digest, _number, _text
import skills as local_skills
import workflow_checks

PATTERN = r"experiment-[0-9a-f]{32}"
TERMINAL = frozenset({"selected", "halted", "cancelled", "uncertain"})
MAX_INSTRUCTION_BYTES = 2048
MAX_STRATEGY_CONTEXT_BYTES = 16384


class ExperimentStore:
    """Finite comparisons; callers drive transitions and make the final choice."""

    def __init__(self, store):
        self.store = store
        self.workflows = WorkflowStore(store)
        self.directory = jobs._private_directory(store.state_dir / "experiments")
        with store._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS experiments (
                experiment_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                fingerprint TEXT NOT NULL, spec TEXT NOT NULL, checkpoint TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0)""")

    def _row(self, identifier, db=None):
        if not isinstance(identifier, str) or not re.fullmatch(PATTERN, identifier):
            raise ValueError("Invalid experiment ID")
        if db is None:
            with self.store._db() as connection:
                return self._row(identifier, connection)
        row = db.execute("SELECT * FROM experiments WHERE experiment_id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Unknown experiment ID")
        row = dict(row)
        if _digest(json.loads(row["spec"])) != row["fingerprint"]:
            raise ValueError("Experiment specification fingerprint changed")
        return row

    def _save(self, identifier, state):
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(identifier, db)
            if state["state"] == "selected" and row["cancel_requested"]:
                raise ValueError("Experiment cancellation takes precedence over selection")
            db.execute("UPDATE experiments SET checkpoint=?,updated_at=? WHERE experiment_id=?",
                       (jobs._json(state), jobs._now(), identifier))
            db.commit()

    def _spec(self, value):
        fields = {"workflow", "variants", "repetitions", "max_jobs", "total_timeout"}
        if not isinstance(value, dict) or set(value) != fields:
            raise ValueError("Experiment needs exactly workflow, variants, repetitions, max_jobs and total_timeout")
        workflow = self.workflows._spec(value["workflow"])
        _number(value["repetitions"], "repetitions", 1, 3, integer=True)
        _number(value["max_jobs"], "max_jobs", 2, 180, integer=True)
        _number(value["total_timeout"], "total_timeout", 1, 86400)
        variants = value["variants"]
        if not isinstance(variants, list) or not 1 <= len(variants) <= 5:
            raise ValueError("Supply one to five host-reviewed variants; baseline is automatic")
        identity = code_candidates.repository_identity(workflow["workdir"])
        repository = identity["repository"]
        if code_candidates.git(repository, "status", "--porcelain", "--untracked-files=all"):
            raise ValueError("Experiment source checkout must be clean")
        commit = workflow.get("base_commit") or code_candidates.git(repository, "rev-parse", "HEAD").decode().strip()
        if code_candidates.git(repository, "rev-parse", commit + "^{commit}").decode().strip() != commit:
            raise ValueError("Experiment source must resolve to its exact commit")
        source = {**identity, "commit": commit,
                  "tree": code_candidates.git(repository, "rev-parse", commit + "^{tree}").decode().strip()}
        workflow["base_commit"] = commit
        workflow["implement_tools"] = workflow["implement_tools"] or sorted(jobs._catalog()["workspace"])
        workflow["review_tools"] = workflow["review_tools"] or ["Glob", "Grep", "Read"]
        skill_names = workflow.get("implement_skills", [])
        loaded = local_skills.load_selected(self.store.harness_root / "skills", skill_names) if skill_names else []
        hashes = {skill["name"]: skill["sha256"] for skill in loaded}
        if workflow.get("expected_skill_hashes") is not None and workflow["expected_skill_hashes"] != hashes:
            raise ValueError("Host-approved skill hashes changed")
        workflow["expected_skill_hashes"] = hashes
        normalized = [{"id": "baseline", "instructions": "", "skills": skill_names,
                       "only_tools": workflow["implement_tools"], "parents": []}]
        seen = {"baseline"}
        for variant in variants:
            if (not isinstance(variant, dict) or not {"id", "instructions"} <= set(variant)
                    or set(variant) - {"id", "instructions", "skills", "only_tools", "parents"}):
                raise ValueError("A variant may change only instructions, skills and only_tools")
            name = variant["id"]
            if (not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name)
                    or name in seen):
                raise ValueError("Variant IDs must be unique lowercase identifiers; baseline is reserved")
            _text(variant["instructions"], "variant instructions", MAX_INSTRUCTION_BYTES)
            skill_names = variant.get("skills", workflow.get("implement_skills", []))
            tools = variant.get("only_tools", workflow["implement_tools"])
            for selected, allowed, field in ((skill_names, set(hashes), "skills"),
                                              (tools, set(workflow["implement_tools"]), "only_tools")):
                if (not isinstance(selected, list) or any(not isinstance(item, str) for item in selected)
                        or len(selected) != len(set(selected)) or not set(selected) <= allowed
                        or (field == "only_tools" and not selected)):
                    raise ValueError(f"Variant {field} must be a unique subset of the host-approved selection")
            parents = variant.get("parents", [])
            if (not isinstance(parents, list) or len(parents) > 2
                    or any(not isinstance(parent, str) or parent not in seen for parent in parents)
                    or len(set(parents)) != len(parents)):
                raise ValueError("Composition parents must identify at most two earlier variants")
            normalized.append({"id": name, "instructions": variant["instructions"],
                               "skills": skill_names, "only_tools": sorted(tools), "parents": parents})
            seen.add(name)
        for variant in normalized:
            context = local_skills.context([item for item in loaded if item["name"] in variant["skills"]])
            variant["strategy_context_utf8_bytes"] = len((context + variant["instructions"]).encode("utf-8"))
            if variant["strategy_context_utf8_bytes"] > MAX_STRATEGY_CONTEXT_BYTES:
                raise ValueError("Strategy instructions and selected skills exceed 16 KiB")
            # Reject an oversized composed task before any baseline is started.
            self.workflows._spec({**workflow, "task": self._task(workflow["task"], variant)})
        needed = len(normalized) * value["repetitions"] * workflow["max_jobs"]
        if needed > value["max_jobs"]:
            raise ValueError("Experiment job budget must reserve every baseline and variant trial")
        return {**value, "workflow": workflow, "variants": normalized, "source": source,
                "execution": dict(self.store.execution)}

    def create(self, spec, key):
        self.store.assert_runtime_current()
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise ValueError("Experiment key must contain 1..128 simple ASCII identifier characters")
        # Compare the original input first: a retry must recover the same source
        # and skills even if HEAD or the local skill catalog has moved since.
        intent = _digest(spec)
        with self.store._db() as db:
            existing = db.execute("SELECT experiment_id FROM experiments WHERE idempotency_key=?", (key,)).fetchone()
        if existing:
            row = self._row(existing[0])
            if json.loads(row["spec"])["intent_sha256"] != intent:
                raise ValueError("Experiment key already identifies another specification")
            return {**self.status(existing[0]), "deduplicated": True}
        normalized = {**self._spec(spec), "intent_sha256": intent}
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT experiment_id,spec FROM experiments WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                if json.loads(existing["spec"])["intent_sha256"] != intent:
                    raise ValueError("Experiment key already identifies another specification")
                identifier, duplicate = existing["experiment_id"], True
            else:
                identifier, duplicate = "experiment-" + uuid.uuid4().hex, False
                state = {"state": "running", "deadline": time.time() + normalized["total_timeout"],
                         "jobs_reserved": 0, "workflow_id": None, "pending_workflow": None,
                         "trials": [], "selection": None, "reason": None}
                db.execute("INSERT INTO experiments(experiment_id,idempotency_key,fingerprint,spec,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                           (identifier, key, _digest(normalized), jobs._json(normalized), jobs._json(state), jobs._now(), jobs._now()))
            db.commit()
        return {**self.status(identifier), "deduplicated": duplicate}

    def status(self, identifier):
        row = self._row(identifier)
        state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
        workflow = None
        if state["workflow_id"]:
            try:
                workflow = self.workflows.status(state["workflow_id"])
            except (ValueError, OSError, KeyError, TypeError):
                workflow = {"workflow_id": state["workflow_id"], "state": "unverifiable",
                            "execution_may_be_live": True, "independently_accepted": False}
        trials = [{k: v for k, v in trial.items() if k not in {"workflow_spec", "workflow_key"}}
                  for trial in state["trials"]]
        return {"experiment_id": identifier, **{k: v for k, v in state.items() if k not in {"trials", "pending_workflow"}},
                "trials": trials, "workflow": workflow, "spec_sha256": row["fingerprint"], "source": spec["source"],
                "execution": spec["execution"], "variants": [
                    {k: variant[k] for k in ("id", "parents", "strategy_context_utf8_bytes")} for variant in spec["variants"]],
                "limits": {k: spec[k] for k in ("max_jobs", "total_timeout", "repetitions")},
                "jobs_used": sum(trial.get("jobs_used", 0) for trial in trials),
                "remaining_seconds": max(0, state["deadline"] - time.time()),
                "cancel_requested": bool(row["cancel_requested"]), "independently_accepted": False,
                "budget_scope": "managed implementation, repair and review jobs; external proposal/host calls excluded",
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def list(self, limit=20):
        _number(limit, "limit", 1, 20, integer=True)
        with self.store._db() as db:
            ids = [row[0] for row in db.execute("SELECT experiment_id FROM experiments ORDER BY created_at DESC LIMIT ?", (limit,))]
        fields = {"experiment_id", "state", "jobs_reserved", "jobs_used", "remaining_seconds", "reason", "independently_accepted"}
        return [{k: v for k, v in self.status(identifier).items() if k in fields} for identifier in ids]

    def _lease(self, identifier):
        self._row(identifier)
        return jobs._lease(jobs._private_directory(self.directory / identifier) / "advance.lock")

    def _check_source(self, spec):
        identity = code_candidates.repository_identity(spec["workflow"]["workdir"])
        if any(spec["source"][key] != value for key, value in identity.items()):
            raise ValueError("Experiment repository identity changed")
        for kind in ("commit", "tree"):
            resolved = code_candidates.git(identity["repository"], "rev-parse", spec["source"]["commit"] + "^{" + kind + "}").decode().strip()
            if resolved != spec["source"][kind]:
                raise ValueError("Experiment source object changed")
        if self.store.execution != spec["execution"]:
            raise ValueError("Experiment execution backend changed")

    def _child(self, state):
        trial = state["trials"][-1]
        row = self.workflows._row(state["workflow_id"])
        if row["idempotency_key"] != trial["workflow_key"] or row["fingerprint"] != _digest(trial["workflow_spec"]):
            raise ValueError("Experiment child workflow contract changed")
        return self.workflows.status(state["workflow_id"])

    def _cancel_child(self, state):
        """Best-effort stop, without concealing an unverifiable child contract."""
        if state["workflow_id"]:
            try:
                self._child(state)
                return self.workflows.cancel(state["workflow_id"])
            except (ValueError, OSError, KeyError, TypeError):
                return None
        return None

    def _recover(self, identifier, state):
        if not state["pending_workflow"]:
            return
        trial = state["trials"][-1]
        with self.store._db() as db:
            row = db.execute("SELECT workflow_id,fingerprint FROM workflows WHERE idempotency_key=?", (trial["workflow_key"],)).fetchone()
        if row is None:
            return
        if row["fingerprint"] != _digest(trial["workflow_spec"]):
            raise ValueError("Reserved workflow specification changed")
        state["workflow_id"] = row["workflow_id"]
        trial["workflow_id"] = row["workflow_id"]
        directory = jobs._private_directory(self.workflows.directory / row["workflow_id"])
        lease = jobs._lease(directory / "advance.lock")
        if lease is None:
            raise ValueError("Reserved workflow has an unexpected concurrent driver")
        try:
            with self.store._db() as db:
                db.execute("BEGIN IMMEDIATE")
                child = self.workflows._row(row["workflow_id"], db)
                checkpoint = json.loads(child["checkpoint"])
                cancelled = self._row(identifier, db)["cancel_requested"]
                if not cancelled and (checkpoint["state"] != "running" or checkpoint["phase"] != "start" or checkpoint["jobs_used"]):
                    raise ValueError("Reserved workflow was advanced outside this experiment")
                checkpoint["deadline"] = min(checkpoint["deadline"], state["deadline"], trial["deadline"])
                db.execute("UPDATE workflows SET checkpoint=? WHERE workflow_id=?", (jobs._json(checkpoint), row["workflow_id"]))
                db.commit()
        finally:
            lease.close()
        state["pending_workflow"] = None
        self._save(identifier, state)

    def _observe(self, state, child):
        trial = state["trials"][-1]
        trial.update(workflow_state=child["state"], jobs_used=child["jobs_used"],
                     candidate_id=child.get("candidate_id"), checks_passed=child.get("checks_passed", False))
        if child["state"] in WORKFLOW_TERMINAL:
            trial.setdefault("finished_at", jobs._now())
            trial.setdefault("elapsed_seconds", max(0, time.time() - trial["started_unix"]))
            if child["state"] == "uncertain" or child.get("execution_may_be_live"):
                state.update(state="uncertain", reason="Trial execution or evidence uncertain; no replacement trial will be run")
            else:
                state["workflow_id"] = None

    @staticmethod
    def _task(task, variant):
        return (task + "\n\nHost-reviewed strategy guidance; preserve the original task, acceptance criteria and permissions:\n"
                + variant["instructions"]) if variant["instructions"] else task

    def _reserve(self, identifier, state, spec):
        index, count = len(state["trials"]), len(spec["variants"])
        if index == count * spec["repetitions"]:
            state.update(state="awaiting_selection", reason="All planned trials retained; explicit host selection required")
            return
        remaining = state["deadline"] - time.time()
        if remaining < 1 or state["jobs_reserved"] + spec["workflow"]["max_jobs"] > spec["max_jobs"]:
            state.update(state="halted", reason="No complete trial reservation fits remaining experiment limits")
            return
        variant = spec["variants"][index % count]
        workflow = dict(spec["workflow"])
        workflow["task"] = self._task(workflow["task"], variant)
        workflow.update(implement_tools=variant["only_tools"], implement_skills=variant["skills"],
                        expected_skill_hashes={name: workflow["expected_skill_hashes"][name] for name in variant["skills"]})
        workflow = self.workflows._spec(workflow)
        now = time.time()
        trial = {"trial_id": f"trial-{index + 1}", "variant_id": variant["id"], "repetition": index // count + 1,
                 "workflow_id": None, "workflow_key": f"{identifier}:trial:{index + 1}", "workflow_spec": workflow,
                 "workflow_state": "reserved", "jobs_used": 0, "reserved_jobs": workflow["max_jobs"],
                 "started_at": jobs._now(), "started_unix": now, "deadline": now + workflow["total_timeout"]}
        state["trials"].append(trial)
        state["jobs_reserved"] += workflow["max_jobs"]
        state["pending_workflow"] = trial["workflow_key"]

    def advance(self, identifier):
        self.store.assert_runtime_current()
        lease = self._lease(identifier)
        if lease is None:
            return {**self.status(identifier), "advance_busy": True}
        try:
            row = self._row(identifier)
            state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
            if state["state"] in TERMINAL or (state["state"] == "awaiting_selection" and not row["cancel_requested"]):
                return self.status(identifier)
            try:
                self._recover(identifier, state)
                row = self._row(identifier)
                if row["cancel_requested"] or time.time() >= state["deadline"]:
                    terminal = "cancelled" if row["cancel_requested"] else "halted"
                    if state["workflow_id"]:
                        self._child(state)
                        child = self.workflows.cancel(state["workflow_id"])
                        self._observe(state, child)
                        if state["state"] == "uncertain":
                            terminal = "uncertain"
                        elif child["state"] not in WORKFLOW_TERMINAL:
                            terminal = "cancelling"
                    state.update(state=terminal, reason="Experiment cancelled" if row["cancel_requested"] else "Experiment deadline exhausted")
                else:
                    self._check_source(spec)
                    if state["pending_workflow"]:
                        trial = state["trials"][-1]
                        self.workflows.create(trial["workflow_spec"], trial["workflow_key"])
                        self._recover(identifier, state)
                    elif state["workflow_id"]:
                        self._child(state)
                        self._observe(state, self.workflows.advance(state["workflow_id"]))
                    else:
                        self._reserve(identifier, state, spec)
                self._save(identifier, state)
            except (ValueError, OSError, KeyError, TypeError):
                self._cancel_child(state)
                state.update(state="uncertain", reason="Experiment contract or evidence validation failed; no execution will be replayed")
                self._save(identifier, state)
            return self.status(identifier)
        finally:
            lease.close()

    def cancel(self, identifier):
        self.store.assert_runtime_current()
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(identifier, db)
            state = json.loads(row["checkpoint"])
            if state["state"] not in TERMINAL:
                db.execute("UPDATE experiments SET cancel_requested=1,updated_at=? WHERE experiment_id=?", (jobs._now(), identifier))
            db.commit()
        self._cancel_child(state)
        return self.advance(identifier)

    def _verify_trial(self, trial):
        row = self.workflows._row(trial["workflow_id"])
        if row["idempotency_key"] != trial["workflow_key"] or row["fingerprint"] != _digest(trial["workflow_spec"]):
            raise ValueError("Trial workflow contract changed")
        child = self.workflows.status(trial["workflow_id"])
        if child["state"] != trial["workflow_state"] or child["state"] not in WORKFLOW_TERMINAL - {"uncertain"} or child["execution_may_be_live"]:
            raise ValueError("Trial is active, uncertain, or changed after observation")
        if child["state"] == "ready":
            candidate = self.store.candidate(child["candidate_id"])
            directory = self.workflows.directory / trial["workflow_id"] / f"round-{child['round']}"
            for name in ("intent.json", "receipt.json"):
                path = directory / "checks" / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Trial check evidence missing; it will not be replayed")
            receipt = workflow_checks.run_checks(
                directory / "checkout", candidate, trial["workflow_spec"]["checks"], receipts_dir=directory / "checks",
                verify_candidate=lambda _directory, metadata: self.store.candidate(metadata["candidate_id"]) == candidate,
                require_existing=True)
            if (receipt["receipt_id"] != child.get("check_receipt_id") or receipt["status"] != "passed"
                    or not receipt["all_required_passed"]):
                raise ValueError("Trial check evidence no longer validates")
        return child

    def select(self, identifier, decision, variant_id=None, rationale="", evidence_ids=None):
        self.store.assert_runtime_current()
        if decision not in {"select_variant", "keep_baseline", "insufficient_evidence"}:
            raise ValueError("Selection decision must be select_variant, keep_baseline or insufficient_evidence")
        _text(rationale, "selection rationale", 2048)
        if not isinstance(evidence_ids, list) or any(not isinstance(item, str) for item in evidence_ids) or len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("Selection evidence must be unique trial IDs")
        if decision != "select_variant" and variant_id is not None:
            raise ValueError("Only select_variant accepts a variant ID")
        selection = {"decision": decision, "variant_id": variant_id if decision == "select_variant" else ("baseline" if decision == "keep_baseline" else None),
                     "rationale": rationale, "evidence_ids": sorted(evidence_ids), "independently_accepted": False}
        lease = self._lease(identifier)
        if lease is None:
            raise ValueError("Experiment driver busy; retry the same selection")
        try:
            row = self._row(identifier)
            state, spec = json.loads(row["checkpoint"]), json.loads(row["spec"])
            if state["selection"]:
                if any(state["selection"][key] != value for key, value in selection.items()):
                    raise ValueError("Experiment already has a different selection")
                return self.status(identifier)
            if state["state"] != "awaiting_selection" or row["cancel_requested"]:
                raise ValueError("Experiment is not awaiting host selection")
            if set(evidence_ids) != {trial["trial_id"] for trial in state["trials"]}:
                raise ValueError("Selection must account for every baseline, failed and successful trial")
            self._check_source(spec)
            for trial in state["trials"]:
                self._verify_trial(trial)
            if decision == "select_variant":
                winners = [trial for trial in state["trials"] if trial["variant_id"] == variant_id]
                if (variant_id == "baseline" or len(winners) != spec["repetitions"]
                        or any(trial["workflow_state"] != "ready" for trial in winners)):
                    raise ValueError("Selected variant must have every planned repetition ready")
            state.update(state="selected", selection={**selection, "recorded_at": jobs._now()},
                         reason="Host strategy choice recorded; no installation, promotion or independent acceptance")
            self._save(identifier, state)
            return self.status(identifier)
        finally:
            lease.close()

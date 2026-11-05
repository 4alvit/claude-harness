"""Coordinator operation schemas and handlers shared by MCP and the host CLI."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from operation_contracts import Operation, Registry
from evidence_task_contracts import CONTRACT_SCHEMA

ROOT = Path(__file__).resolve().parents[1]


def schema(properties, required=(), *, additional=False):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": additional}


def string(limit=512, **extra):
    return {"type": "string", "minLength": 1, "maxLength": limit, **extra}


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def array(items, maximum=100, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def nullable(value):
    return {"anyOf": [value, {"type": "null"}]}


BOOL = {"type": "boolean"}
FALSE = {"type": "boolean", "const": False}
OPEN_OBJECT = {"type": "object", "additionalProperties": True}
TEXT = {"type": "string", "maxLength": 65536}
UNVERIFIED_OUTPUT = schema({
    "schema_version": {"const": 1}, "kind": {"const": "unverified_worker_output"},
    "run_id": string(80), "source": {"const": "claude_result.result"},
    "source_sha256": string(64, pattern="^[0-9a-f]{64}$"),
    "source_bytes": integer(0, 2 ** 31 - 1), "retained_bytes": integer(0, 8192),
    "text": string(8192), "truncated": BOOL, "untrusted": {"const": True},
    "independently_accepted": FALSE, "artifact_path": string(4096),
}, ("schema_version", "kind", "run_id", "source", "source_sha256", "source_bytes",
    "retained_bytes", "text", "truncated", "untrusted", "independently_accepted", "artifact_path"))
JOB_PROPERTIES = {
    "job_id": string(80), "run_id": string(80), "state": string(40), "profile": string(40),
    "mode": string(enum=["read", "edit", "act"]), "created_at": string(80), "updated_at": string(80),
    "cancel_requested": BOOL, "reason": nullable(TEXT), "independently_accepted": FALSE,
    "max_output_tokens": nullable(integer(1024, 81920)),
    "model": nullable(string(200)), "selected_model": nullable(string(200)),
}
JOB_SUMMARY = schema(JOB_PROPERTIES, JOB_PROPERTIES)
SUBMIT_OUTPUT = schema({**JOB_PROPERTIES, "deduplicated": BOOL}, [*JOB_PROPERTIES, "deduplicated"])
EVENT = schema({"cursor": integer(0, 2 ** 63 - 1), "at": string(80), "type": string(80), "data": OPEN_OBJECT},
               ("cursor", "at", "type", "data"))
WAIT_OUTPUT = schema({**JOB_PROPERTIES, "events": array(EVENT, 50), "cursor": integer(0, 2 ** 63 - 1), "has_more": BOOL},
                     [*JOB_PROPERTIES, "events", "cursor", "has_more"])
RESULT_OUTPUT = schema({**JOB_PROPERTIES, "result": nullable(schema({
    "process_status": string(40), "task_outcome": string(40), "independently_accepted": FALSE,
    "worker_report": nullable(schema({"outcome": string(40), "summary": TEXT, "evidence": array(TEXT),
                                      "changes": array(TEXT), "blockers": array(TEXT)}, additional=True)),
    "unverified_output": nullable(UNVERIFIED_OUTPUT),
}, additional=True)), "provenance": schema({
    "source_workdir": string(4096), "execution_workdir": nullable(string(4096)), "model": nullable(string(160)),
    "only_tools": array(string(120), 32), "request_sha256": string(64), "resolved_request_sha256": string(64),
    "skills": array(OPEN_OBJECT, 8), "recipe": nullable(OPEN_OBJECT),
}, ("source_workdir", "execution_workdir", "model", "only_tools", "request_sha256"), additional=True),
    "acceptance_criteria": {"type": "string", "maxLength": 2048}, "acceptance_criteria_truncated": BOOL,
    "evidence_directory": string(4096), "filesystem_not_sandbox": {"const": True}},
    [*JOB_PROPERTIES, "result", "provenance", "acceptance_criteria", "acceptance_criteria_truncated",
     "evidence_directory", "filesystem_not_sandbox"])

RUNTIME = schema({
    "instance_id": string(128), "pid": integer(1, 2 ** 63 - 1), "started_at": string(80),
    "loaded_source_sha256": string(64), "loaded_code_sha256": string(64), "source_revision": nullable(string(128)),
    "compatibility_version": integer(1, 1000000), "current_source_sha256": nullable(string(64)),
    "source_matches_loaded": BOOL, "mutation_allowed": BOOL, "pool_compatibility_version": nullable(integer(1, 1000000)),
    "pool_compatible": BOOL, "reason": nullable(TEXT)},
    ("instance_id", "pid", "started_at", "source_matches_loaded", "mutation_allowed", "pool_compatible"), additional=True)
OP_METADATA = schema({"name": string(120), "description": string(1000), "read_only": BOOL, "idempotent": BOOL},
                     ("name", "description", "read_only", "idempotent"))
OP_PAGE = schema({"operations": array(OP_METADATA, 10), "next_offset": nullable(integer(0, 10000)),
                  "total": integer(0, 128)}, ("operations", "next_offset", "total"))
OP_DESCRIPTION = schema({**OP_METADATA["properties"], "input_schema": OPEN_OBJECT, "output_schema": OPEN_OBJECT},
                        (*OP_METADATA["required"], "input_schema", "output_schema"))
CAPABILITIES_OUTPUT = {"oneOf": [
    schema({"protocol_version": integer(1, 1000), "allowed_roots": array(string(4096), 1000),
            "profiles": array(string(40), 100), "modes": array(string(40), 10),
            "max_running": integer(1, 8), "max_wait_seconds": integer(0, 20),
            "filesystem_not_sandbox": {"const": True}, "nested_coordinator": FALSE,
            "runtime": RUNTIME}, ("protocol_version", "allowed_roots", "profiles", "max_running", "runtime"), additional=True),
    schema({"runtime": RUNTIME}, ("runtime",)),
    schema({"jobs": array(JOB_SUMMARY, 10)}, ("jobs",)),
    schema({"models": OPEN_OBJECT, "default_policy": TEXT, "availability": TEXT}, ("models", "default_policy", "availability")),
    schema({"profile": string(40), "tools": array(string(120), 1000), "tool_capabilities": array(OPEN_OBJECT, 1000),
            "exact_tool_requirements": OPEN_OBJECT, "desktop_lock": BOOL, "filesystem_not_sandbox": {"const": True}},
           ("profile", "tools", "tool_capabilities", "exact_tool_requirements", "desktop_lock", "filesystem_not_sandbox")),
    schema({"skills": array(OPEN_OBJECT, 10), "next_offset": nullable(integer(0, 10000)), "automatically_injected": FALSE,
            "max_selected": integer(0, 8), "max_combined_utf8_bytes": integer(0, 65536)},
           ("skills", "next_offset", "automatically_injected", "max_selected", "max_combined_utf8_bytes")),
    schema({"recipes": array(OPEN_OBJECT, 10), "next_offset": nullable(integer(0, 10000)), "automatically_injected": FALSE},
           ("recipes", "next_offset", "automatically_injected")),
    schema({"records": array(OPEN_OBJECT, 10), "scanned": integer(0, 1000000), "invalid": integer(0, 1000000),
            "validation_limit_reached": BOOL, "content_kind": {"const": "historical_observations"}, "automatically_injected": FALSE},
           ("records", "scanned", "invalid", "validation_limit_reached", "content_kind", "automatically_injected")),
    OP_PAGE, OP_DESCRIPTION,
]}

OPERATIONS = (
    Operation("coordinator.capabilities", "Discover profiles/tools, models, jobs, memory, skills, recipes, operations or runtime on demand.", schema({
        "topic": string(enum=["summary", "profile", "models", "jobs", "memory", "skills", "recipes", "operations", "runtime"]),
        "profile": string(40), "repo": string(4096), "query": string(256), "name": string(120),
        "limit": integer(1, 10), "offset": integer(0, 10000)}), CAPABILITIES_OUTPUT, None, read_only=True),
    Operation("coordinator.submit", "Queue a bounded worker using the configured execution backend. FCC auto-free defaults to a 32,768-token per-response cap to widen eligible routes; an optional max_output_tokens may set a different cap for an exact free route. Reuse the same idempotency key for retries. Read workspace tasks cannot edit; edit tasks use a clean Git worktree. Results need independent acceptance.", schema({
        "idempotency_key": string(128), "task": string(32768), "workdir": string(4096),
        "profile": string(40), "mode": string(enum=["read", "edit", "act"]),
        "only_tools": {**array(string(120), 32, 1), "uniqueItems": True},
        "model": string(160), "timeout": {"type": "number", "minimum": 1, "maximum": 7200},
        "skills": {**array(string(63), 8), "uniqueItems": True}, "recipe": string(63),
        "evidence_contract": CONTRACT_SCHEMA,
        "max_turns": integer(1, 100), "max_output_tokens": integer(1024, 81920),
        "acceptance_criteria": string(8192), "base_commit": string(64),
        "continue_browser_from": string(80), "handoff_from": string(80), "candidate_id": string(80)},
        ("idempotency_key", "task", "workdir", "acceptance_criteria")), SUBMIT_OUTPUT, None, idempotent=True),
    Operation("coordinator.wait", "Wait up to 20 seconds for job events after cursor. Keep the returned cursor; reconnect using the same job ID.", schema({
        "job_id": string(80), "cursor": integer(0, 2147483647), "timeout": {"type": "number", "minimum": 0, "maximum": 20}},
        ("job_id",)), WAIT_OUTPUT, None, read_only=True),
    Operation("coordinator.result", "Read a bounded job report and artifact references. Process completion and worker success are not independent acceptance.",
        schema({"job_id": string(80)}, ("job_id",)), RESULT_OUTPUT, None, read_only=True),
    Operation("coordinator.cancel", "Request cooperative cancellation. Already dispatched actions may be partial; inspect evidence before retrying.",
        schema({"job_id": string(80)}, ("job_id",)), JOB_SUMMARY, None, idempotent=True),
)
MCP_NAMES = {"harness_" + operation.name.split(".")[1]: operation.name for operation in OPERATIONS}


def mcp_tools():
    return [{"name": name, "description": operation.description, "inputSchema": operation.input_schema,
             "annotations": {"readOnlyHint": operation.read_only, "destructiveHint": not operation.read_only,
                             "idempotentHint": operation.idempotent, "openWorldHint": not operation.read_only}}
            for name, operation in zip(MCP_NAMES, OPERATIONS)]


def _capabilities(store, **arguments):
    topic = arguments.get("topic", "summary")
    if topic == "operations":
        registry = build_registry()
        return registry.describe(arguments["name"]) if "name" in arguments else registry.list(
            query=arguments.get("query", ""), limit=arguments.get("limit", 10), offset=arguments.get("offset", 0))
    if store is None:
        raise ValueError("Coordinator operation requires the configured pool")
    if topic == "summary":
        return {**store.capabilities(), "max_wait_seconds": 20}
    if topic == "runtime":
        return {"runtime": store.runtime_status()}
    if topic in {"skills", "recipes"}:
        import skills
        import task_recipes
        page = {"query": arguments.get("query", ""), "limit": arguments.get("limit", 10), "offset": arguments.get("offset", 0)}
        return skills.discover(store.harness_root / "skills", **page) if topic == "skills" else task_recipes.discover(
            **page, profiles=store.capabilities()["profiles"])
    if topic == "jobs":
        return {"jobs": store.list(limit=arguments.get("limit", 10))}
    if topic == "models":
        if store.execution["backend"] == "claude-native":
            import execution_backend
            return {"models": {name: {"id": name, "backend": "claude-native"}
                               for name in execution_backend.NATIVE_MODELS},
                    "default_policy": "sonnet; explicit Claude alias or claude-* ID; configured " + store.execution["auth"] + " authentication",
                    "availability": "Claude CLI/account determines availability. No FCC, OpenRouter catalog, or cross-backend fallback."}
        import model_policy
        local = model_policy.resolve_alias("local")[1]
        gateway = {}
        try:
            config = model_policy.gateway_policy.load_config()
            gateway = {"gateway:" + alias: {"id": model_policy.gateway_policy.gateway_ref(alias),
                       "experimental": True, "transport": "omniroute"} for alias in config["routes"]}
        except model_policy.gateway_policy.GatewayPolicyError:
            pass
        return {"models": {**model_policy.REGISTRY, "local": local, **gateway}, "default_policy": "exact-tool modality and profile default; explicit route; no paid fallback",
                "availability": "Registry only. Cloud and gateway routes require a fresh public catalog. Gateway routes additionally need an explicit private configuration and matching gateway-only proxy. The explicit local route requires the optional managed Ollama installation and offline-only FCC proxy; no automatic cross-route fallback."}
    if topic == "profile":
        import runpy
        import tool_capabilities
        runner = runpy.run_path(str(ROOT / "bin/harness"), run_name="coordinator_catalog")
        profile = arguments.get("profile", "workspace")
        if profile not in store.capabilities()["profiles"]:
            raise ValueError("Profile is unavailable for the configured execution backend")
        names = runner["permitted_tools"](profile)
        requirements = tool_capabilities.requirements(profile, names)
        if store.execution["backend"] == "claude-native":
            requirements = {**requirements, "native_cli_mode": "standard"}
        return {"profile": profile, "tools": names,
                "tool_capabilities": [tool_capabilities.describe(name, profile) for name in names],
                "exact_tool_requirements": requirements,
                "desktop_lock": runner["uses_desktop_lock"](profile), "filesystem_not_sandbox": True}
    if topic == "memory":
        import verified_memory
        repo = Path(arguments.get("repo", "")).expanduser().resolve()
        if not arguments.get("repo") or not any(repo.is_relative_to(root) for root in store.allowed_roots):
            raise ValueError("Memory requires a repository within the configured roots")
        return verified_memory.search(ROOT, repo=str(repo), query=arguments.get("query", ""), limit=arguments.get("limit", 5))
    raise ValueError("Unsupported coordinator capability topic")


def build_registry(store=None):
    def bind(operation):
        if operation.name == "coordinator.capabilities":
            return replace(operation, handler=lambda **arguments: _capabilities(store, **arguments))
        if store is None:
            return operation
        method = operation.name.split(".")[1]
        def execute(**arguments):
            if not operation.read_only:
                store.assert_runtime_current()
            return getattr(store, method)(**arguments)
        return replace(operation, handler=execute)
    return Registry([bind(operation) for operation in OPERATIONS])

"""Run a separate FCC proxy with the process-local screenshot adapter."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fcc_vision import compatibility, install
from context_budget import ContextBudgetError, admit_request
from token_accounting import HEALTH_KEYS as TOKENIZER_HEALTH_KEYS
from model_policy import (MODEL_HEADER, RUN_HEADER, ROUTING_PROTOCOL, RUN_ID_RE, ModelPolicyError,
                          automatic_free_fallback_plan, is_exact_free_model_id, is_local_model,
                          record_health, select_model)
from routing_observation import ResponseActivity, ResponseObservation
import liveness_store
from gateway_policy import is_gateway_model

FREE_MODEL = "open_router/openrouter/free"  # Legacy identity only; requests require an explicit route header.
MAX_REQUEST_BYTES = 24 * 1024 * 1024
CONTEXT_PRESSURE_MIN_REMAINING_UNITS = 8_192
CONTEXT_PRESSURE_MAX_REMAINING_UNITS = 32_768
REPORT_FINALIZATION_MAX_TOKENS = 4_096
FINAL_RESPONSE_MAX_TOKENS = 256
REPORT_TOOL_NAME = "mcp__reporting__report_result"

_REPORT_FINALIZATION_NOTE = (
    "Harness context is nearly exhausted. Stop task exploration and all task actions. "
    "Use only evidence already present in this conversation. Publish one concise, accurate "
    "report with outcome partial or blocked when coverage is incomplete; do not claim success, "
    "independent acceptance, or checks that were not observed."
)
_REPORT_FINISH_NOTE = (
    "The structured report has already been recorded. Do not call tools, repeat actions, or "
    "claim independent acceptance. Return only a brief final message consistent with that report."
)


def harness_settings(settings, model=FREE_MODEL):
    """Create isolated settings without changing the user's saved FCC routing.

    CLI --model covers the primary request, but auxiliary Claude requests can
    use aliases. FCC also applies configured fallbacks to explicit model IDs.
    """
    return settings.model_copy(deep=True, update={
        "model": model,
        "model_fable": model,
        "model_opus": model,
        "model_sonnet": model,
        "model_haiku": model,
        "model_fallbacks": None,
        "telegram_bot_token": None,
        "discord_bot_token": None,
        "voice_note_enabled": False,
        "enable_web_server_tools": False,
        "log_level": "WARNING",
        "log_raw_api_payloads": False,
        "log_raw_sse_events": False,
        "log_raw_messaging_content": False,
        "log_raw_cli_diagnostics": False,
        "log_api_error_tracebacks": False,
        "log_messaging_error_details": False,
    })


def local_harness_settings(selection, *, port=18083):
    """Construct local-only FCC settings without reading any saved cloud keys."""
    from free_claude_code.config.loader import settings_from_env
    settings = settings_from_env({
        "MODEL": selection["fcc_model"],
        "OLLAMA_BASE_URL": selection["local_runtime"]["base_url"],
        "HOST": "127.0.0.1", "PORT": port, "FCC_OPEN_BROWSER": False,
        "PROXY_AUTH_ENABLED": True, "ANTHROPIC_AUTH_TOKEN": "freecc",
        "REASONING_POLICY": "off", "MESSAGING_PLATFORM": "none",
        "VOICE_NOTE_ENABLED": False,
    })
    return harness_settings(settings, selection["fcc_model"])


def install_local_network_guard(base_url):
    """Constrain this standalone proxy's Python outbound sockets to Ollama.

    This is deliberately process-wide and irreversible; never call it in the
    shared coordinator. It is an inference-process guard, not a worker sandbox.
    Numeric addressing also prevents DNS lookups before a connect is rejected.
    """
    parsed = urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or parsed.port is None:
        raise ModelPolicyError("Local inference requires a numeric loopback Ollama endpoint")
    destination = ("127.0.0.1", parsed.port)

    def guard(event, args):
        if event == "socket.connect":
            address = args[1]
            if not isinstance(address, tuple) or address[:2] != destination:
                raise OSError("Local-only inference denied a non-Ollama connection")
        elif event == "socket.getaddrinfo":
            if args[:2] != destination:
                raise OSError("Local-only inference denied a DNS lookup")
        elif event in {"socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto"}:
            raise OSError("Local-only inference denied an unneeded network operation")

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(name, None)
    os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    sys.addaudithook(guard)


def request_needs_image(payload):
    """Inspect content types only; do not persist or log source content."""
    stack = [payload.get("messages", []), payload.get("system", [])]
    needs_image = False
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            kind = item.get("type")
            if kind == "image":
                needs_image = True
            if kind in {"document", "audio", "video", "input_audio", "input_video"}:
                raise ModelPolicyError("This proxy supports text and image blocks only")
            # Content inside tool results matters; user-provided JSON in tool
            # arguments is not interpreted as a transport content block.
            if "content" in item:
                stack.append(item["content"])
    return needs_image


async def send_error(send, status, message, *, details=None):
    error = {"type": "invalid_request_error", "message": message}
    if details is not None:
        error["context_budget"] = details
    body = json.dumps({"type": "error", "error": error}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


def normalize_system_messages(payload):
    """Move system-role entries that current Claude CLI versions put in ``messages``.

    Claude CLI sends ``{"role": "system", ...}`` entries inside ``messages`` while
    the installed FCC converter accepts only user and assistant roles there, so
    the whole request is refused. The content is kept: text blocks are appended
    to the top-level system prompt, which the converter already accepts. An empty
    system-role entry is removed without adding anything.
    """
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return payload
    blocks = []
    kept = []
    for item in messages:
        if not (isinstance(item, dict) and item.get("role") == "system"):
            kept.append(item)
            continue
        content = item.get("content")
        if isinstance(content, str):
            if content.strip():
                blocks.append({"type": "text", "text": content})
        elif isinstance(content, list):
            blocks.extend(block for block in content if isinstance(block, dict))
    if not blocks:
        return payload if len(kept) == len(messages) else {**payload, "messages": kept}
    system = payload.get("system")
    if isinstance(system, list):
        merged = [*system, *blocks]
    elif isinstance(system, str) and system.strip():
        merged = [{"type": "text", "text": system}, *blocks]
    else:
        merged = blocks
    return {**payload, "system": merged, "messages": kept}


def preview_fcc_request(payload, *, local=False, temporary_selection=None):
    """Use installed FCC's matching provider conversion without provider IO.

    The same vision overlay, tool-name encoding, tool/result ordering and opaque
    reasoning replay are applied. Saved per-provider reasoning settings and
    remote chat-template tokenization are covered by the uncertainty reserve,
    not claimed as exactly measured. Never expose converter error contents.
    """
    try:
        from free_claude_code.core.anthropic.models import MessagesRequest
        from free_claude_code.core.reasoning import ReasoningEffort, ReasoningPolicy
        from free_claude_code.providers.openai_chat.request_policy import build_openai_chat_request_body
        if temporary_selection is not None:
            payload = {**payload, "model": temporary_selection["temporary_runtime"]["model_id"]}
        if local or (temporary_selection is not None and temporary_selection["temporary_runtime"]["provider"] == "ollama_cloud"):
            from free_claude_code.providers.openai_chat.profiles import OPENAI_CHAT_PROFILES
            profile = OPENAI_CHAT_PROFILES["ollama" if local else "ollama_cloud"]
        elif temporary_selection is not None and temporary_selection["temporary_runtime"]["provider"] == "zenmux":
            from free_claude_code.providers.openai_chat.profiles import OPENAI_CHAT_PROFILES
            profile = OPENAI_CHAT_PROFILES["zenmux"]
        else:
            from free_claude_code.providers.open_router.client import _PROFILE
            profile = _PROFILE
        install()
        reasoning = ReasoningPolicy.off() if local else ReasoningPolicy.provider_default()
        if temporary_selection is not None:
            from temporary_model_runtime import enforce_reasoning_policy
            from temporary_model_policy import requested_reasoning_effort
            effort = requested_reasoning_effort(temporary_selection["temporary_runtime"])
            if effort is not None:
                reasoning = ReasoningPolicy.on(effort=ReasoningEffort(effort))
        projection = build_openai_chat_request_body(
            MessagesRequest.model_validate(payload), reasoning=reasoning,
            policy=profile.request_policy, postprocessors=profile.request_postprocessors,
            structured_reasoning_details=profile.structured_reasoning_details,
        )
        if temporary_selection is not None:
            projection = enforce_reasoning_policy(projection, temporary_selection["temporary_runtime"])
        if temporary_selection is not None and temporary_selection["temporary_runtime"]["provider"] == "open_router":
            from temporary_model_runtime import OPENROUTER_ROUTING
            projection["provider"] = OPENROUTER_ROUTING
        return projection
    except Exception:
        raise ContextBudgetError("Cannot project the complete request through the reviewed FCC converter; inspect compatibility and request structure") from None


def context_health(metrics):
    """Copy only reviewed aggregate budget metadata into the private audit trail."""
    keys = {"context_length", "input_token_estimate", "output_token_reserve", "uncertainty_token_reserve", "input_token_allowance", "estimated_remaining_tokens", "image_count", "image_token_reserve", "text_json_bytes", "converted_text_json_bytes", "context_pressure_mode"}
    result = {key: metrics[key] for key in keys | TOKENIZER_HEALTH_KEYS if key in metrics}
    for source, target in (("policy_version", "context_policy_version"), ("estimator", "context_estimator"), ("stage", "context_stage")):
        if source in metrics:
            result[target] = metrics[source]
    return result


def context_pressure_threshold(selection):
    """Scale the conservative finalization headroom to the selected window."""
    context = selection.get("context_limits", {}).get("context_length")
    if type(context) is not int or context < 1:
        return CONTEXT_PRESSURE_MAX_REMAINING_UNITS
    eight_percent = (context * 8 + 99) // 100
    return max(CONTEXT_PRESSURE_MIN_REMAINING_UNITS,
               min(CONTEXT_PRESSURE_MAX_REMAINING_UNITS, eight_percent))


def _report_call_state(payload):
    """Return prior report-tool calls and whether a successful receipt is present."""
    messages = payload.get("messages", [])
    if not isinstance(messages, list):
        return 0, False
    report_ids = set()
    report_calls = 0
    results = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        blocks = message.get("content")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if (message.get("role") == "assistant"
                    and block.get("type") in {"tool_use", "server_tool_use"}
                    and block.get("name") == REPORT_TOOL_NAME):
                report_calls += 1
                identifier = block.get("id")
                if isinstance(identifier, str):
                    report_ids.add(identifier)
            elif (message.get("role") == "user" and block.get("type") == "tool_result"
                  and isinstance(block.get("tool_use_id"), str)
                  and block.get("tool_use_id") in report_ids):
                results.append(block.get("content"))

    def successful(value, depth=0):
        if depth > 8:
            return False
        if isinstance(value, str):
            if len(value) > 64 * 1024:
                return False
            try:
                return successful(json.loads(value), depth + 1)
            except (ValueError, TypeError, RecursionError):
                return False
        if isinstance(value, list):
            return any(successful(item, depth + 1) for item in value)
        if isinstance(value, dict):
            if value.get("ok") is True and value.get("recorded") is True:
                return True
            return any(successful(value[key], depth + 1) for key in ("text", "content") if key in value)
        return False

    return report_calls, any(successful(result) for result in results)


def _context_finalization_payload(payload, selection):
    """Build a bounded report-only request from a continued worker conversation."""
    messages = payload.get("messages", [])
    if not isinstance(messages, list) or not any(
            isinstance(message, dict) and message.get("role") == "assistant" for message in messages):
        return None
    report_calls, report_recorded = _report_call_state(payload)
    if report_recorded:
        mode, note, output_limit = "final_response_only", _REPORT_FINISH_NOTE, FINAL_RESPONSE_MAX_TOKENS
    else:
        tools = payload.get("tools")
        if not isinstance(tools, list):
            return None
        report_tool = next((tool for tool in tools if isinstance(tool, dict)
                            and tool.get("name") == REPORT_TOOL_NAME
                            and isinstance(tool.get("input_schema", tool.get("inputSchema")), dict)), None)
        if report_tool is None:
            return None
        # Initial report plus no more than two correction attempts, matching the
        # worker contract. Do not let pressure recovery create an unbounded loop.
        if report_calls >= 3:
            return None
        mode, note, output_limit = "report_only", _REPORT_FINALIZATION_NOTE, REPORT_FINALIZATION_MAX_TOKENS

    requested = payload.get("max_tokens")
    if requested is not None and (type(requested) is not int or requested < 0):
        return None
    completion = selection.get("context_limits", {}).get("max_completion_tokens")
    limit = min(output_limit, completion) if type(completion) is int and completion > 0 else output_limit
    if type(requested) is int and requested > 0:
        limit = min(limit, requested)
    if limit < 1:
        return None

    # Only root fields change; retain the existing message tree by reference so
    # recovery does not duplicate a large transcript at the 24 MiB body bound.
    candidate = dict(payload)
    candidate["max_tokens"] = limit
    system = candidate.get("system")
    if system is None:
        candidate["system"] = note
    elif isinstance(system, str):
        candidate["system"] = system.rstrip() + "\n\n" + note
    elif isinstance(system, list):
        candidate["system"] = [*system, {"type": "text", "text": note}]
    else:
        return None
    if mode == "report_only":
        candidate["tools"] = [report_tool]
        candidate["tool_choice"] = {"type": "tool", "name": REPORT_TOOL_NAME}
    else:
        candidate.pop("tools", None)
        candidate.pop("tool_choice", None)
    return candidate, mode


class ModelRoutingMiddleware:
    """Bind every Claude alias to one validated route without shared settings changes."""

    def __init__(self, app, *, selector=select_model, health_path=None, local_selection=None, gateway_config=None, temporary_lease_ids=(), activity_root=None, observed_openrouter=False):
        self.temporary_lease_ids = frozenset(temporary_lease_ids)
        self.app = app
        self.selector = selector
        self.health_path = health_path
        self.local_selection = local_selection
        self.gateway_config = gateway_config
        self.activity_root = activity_root
        if type(observed_openrouter) is not bool:
            raise ValueError("OpenRouter transport observation must be a boolean")
        self.observed_openrouter = observed_openrouter
        if gateway_config is not None and local_selection is not None:
            raise ValueError("A proxy cannot combine local-only and gateway-only routing")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == "/health" and scope.get("method") in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return
        if scope.get("method") != "POST" or path not in {"/v1/messages", "/v1/messages/count_tokens"}:
            await send_error(send, 403, "Only the harness Anthropic messages endpoints are enabled")
            return
        headers = scope.get("headers", [])
        model_values = [v for k, v in headers if k.lower() == MODEL_HEADER.lower().encode()]
        run_values = [v for k, v in headers if k.lower() == RUN_HEADER.lower().encode()]
        activity_values = [v for k, v in headers if k.lower() == liveness_store.HEADER.lower().encode()]
        if len(model_values) != 1 or len(run_values) != 1 or len(activity_values) > 1:
            await send_error(send, 400, "Exactly one model and run ID routing header is required")
            return
        try:
            model = model_values[0].decode("ascii")
            run_id = run_values[0].decode("ascii")
            activity_nonce = activity_values[0].decode("ascii") if activity_values else None
            if not RUN_ID_RE.fullmatch(run_id):
                raise ModelPolicyError("Invalid run ID")
            if self.local_selection is not None:
                if model != self.local_selection["fcc_model"]:
                    raise ModelPolicyError("This local-only proxy accepts only its configured Ollama model")
            elif self.gateway_config is not None:
                if not is_gateway_model(model):
                    raise ModelPolicyError("This gateway-only proxy accepts only configured gateway routes")
            elif is_gateway_model(model):
                raise ModelPolicyError("Gateway inference requires the separate gateway-only proxy")
            elif is_local_model(model):
                raise ModelPolicyError("Local inference requires the separate local-only proxy")
            raw = bytearray()
            async with asyncio.timeout(30):
                while True:
                    part = await receive()
                    if part["type"] == "http.disconnect":
                        return
                    if part["type"] != "http.request":
                        raise ModelPolicyError("Invalid HTTP request body")
                    raw.extend(part.get("body", b""))
                    if len(raw) > MAX_REQUEST_BYTES:
                        await send_error(send, 413, "Request exceeds the harness body limit")
                        return
                    if not part.get("more_body", False):
                        break
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ModelPolicyError("Request body must be a JSON object")
            payload = normalize_system_messages(payload)
            if payload.get("extra_body") or any(key in payload for key in ("models", "provider", "plugins", "route", "transforms")):
                raise ModelPolicyError("Provider overrides, plugins, and routing extensions are disabled")
            for tool in payload.get("tools", []):
                if not isinstance(tool, dict) or tool.get("type", "custom") != "custom":
                    raise ModelPolicyError("Only client-executed custom tools are supported")
            needs_image = request_needs_image(payload)
            import temporary_model_policy
            profile = "workspace"
            if temporary_model_policy.is_temporary(model):
                lease = temporary_model_policy.find(model)
                if lease["lease_id"] not in self.temporary_lease_ids:
                    raise ModelPolicyError("Temporary model needs a proxy started with its registered lease")
                # The host already validates its selected task profile. The wire
                # header pins a model, not a profile; use one approved profile.
                profile = lease["profiles"][0]
            selection = await asyncio.to_thread(self.selector, model, profile, require_image=needs_image)
            if selection.get("inference_allowed") is not True:
                raise ModelPolicyError("Unverified model selection cannot authorize inference")
            local = self.local_selection is not None
            if local and selection.get("local_config_sha256") != self.local_selection["local_config_sha256"]:
                raise ModelPolicyError("Local model configuration changed; restart the local-only proxy")
            if self.gateway_config is not None:
                import gateway_policy
                gateway_policy.verify_binding(selection["gateway_runtime"])
                if selection.get("gateway_config_sha256") != self.gateway_config["config_sha256"]:
                    raise ModelPolicyError("Gateway configuration changed; restart the gateway-only proxy")
            payload["model"] = selection["fcc_model"]
            is_count = path.endswith("/count_tokens")
            requested_output = payload.get("max_tokens")
            if local and not is_count and (requested_output is None or (type(requested_output) is int and requested_output == 0)):
                payload["max_tokens"] = selection["context_limits"]["max_completion_tokens"]

            def project_request(value):
                if self.gateway_config is not None:
                    import gateway_runtime
                    try:
                        return gateway_runtime.preview_request(value, selection)
                    except Exception:
                        raise ContextBudgetError("Cannot project the request through the reviewed FCC gateway converter") from None
                return preview_fcc_request(value, local=local,
                    **({"temporary_selection": selection} if selection.get("temporary_runtime") else {}))

            projection = None if is_count else project_request(payload)
            context_pressure_mode = None
            try:
                context = await asyncio.to_thread(admit_request, payload, selection,
                    token_count=is_count, converted_payload=projection)
            except ContextBudgetError as original_error:
                recovery = None if is_count else _context_finalization_payload(payload, selection)
                if recovery is None:
                    raise
                candidate, mode = recovery
                try:
                    candidate_projection = project_request(candidate)
                    context = await asyncio.to_thread(admit_request, candidate, selection,
                        converted_payload=candidate_projection)
                except ContextBudgetError:
                    # Preserve the original, content-free admission diagnostic.
                    raise original_error
                payload, projection = candidate, candidate_projection
                context_pressure_mode = mode
            else:
                if (not is_count and context.get("stage") == "continued"
                        and context.get("estimated_remaining_tokens", 0) <= context_pressure_threshold(selection)):
                    recovery = _context_finalization_payload(payload, selection)
                    if recovery is not None:
                        candidate, mode = recovery
                        try:
                            candidate_projection = project_request(candidate)
                            candidate_context = await asyncio.to_thread(admit_request, candidate,
                                selection, converted_payload=candidate_projection)
                        except ContextBudgetError:
                            candidate_context = None
                            candidate_projection = None
                        if candidate_context is not None:
                            payload, projection, context = candidate, candidate_projection, candidate_context
                            context_pressure_mode = mode
            if context_pressure_mode is not None:
                context["context_pressure_mode"] = context_pressure_mode
            request_observation_id = secrets.token_hex(8)
            free_failover_plan = None
            temporary_fallback_plan = None
            if (not is_count and not local and self.gateway_config is None
                    and not selection.get("temporary_runtime")
                    and is_exact_free_model_id(selection.get("catalog_id"))):
                try:
                    free_failover_plan = await asyncio.to_thread(
                        automatic_free_fallback_plan, selection,
                        require_image=needs_image,
                        input_token_estimate=context["input_token_estimate"],
                        output_tokens=context["output_token_reserve"],
                        continued=context["stage"] == "continued",
                        rotation_key=run_id + "." + request_observation_id)
                except (ModelPolicyError, OSError, TypeError, ValueError):
                    # Keep the exact primary route, but do not invent fallback
                    # eligibility when fresh catalog validation failed.
                    free_failover_plan = {"enabled": False, "reason": "candidate_plan_validation_failed",
                                          "primary_model": selection["catalog_id"],
                                          "eligible_count": 0, "fallback_models": [],
                                          "attempt_limit": 1,
                                          "catalog_sha256": selection.get("catalog", {}).get("sha256")}
                free_failover_plan["run_id"] = run_id
            elif (not is_count and selection.get("temporary_runtime", {}).get("provider") == "zenmux"):
                import temporary_model_policy
                try:
                    temporary_fallback_plan = await asyncio.to_thread(
                        temporary_model_policy.automatic_zenmux_free_fallback_plan, selection,
                        require_image=needs_image,
                        input_token_estimate=context["input_token_estimate"],
                        output_tokens=context["output_token_reserve"],
                        continued=context["stage"] == "continued",
                        rotation_key=run_id + "." + request_observation_id)
                except (ModelPolicyError, OSError, TypeError, ValueError):
                    temporary_fallback_plan = {
                        "enabled": False, "reason": "candidate_plan_validation_failed",
                        "primary_model": "deepseek/deepseek-v4.1-flash", "fallback_models": [],
                        "attempt_limit": 1, "catalog_sha256": None,
                        "require_image": needs_image}
                temporary_fallback_plan["run_id"] = run_id
            body = json.dumps(payload, separators=(",", ":")).encode()
        except ContextBudgetError as error:
            try:
                record_health({"kind": "context_admission", "run_id": run_id, "status": "rejected", "alias": selection["alias"], "catalog_id": selection["catalog_id"], **context_health(error.details)}, path=self.health_path)
            except OSError:
                await send_error(send, 503, "Cannot persist harness context evidence")
                return
            await send_error(send, 400, str(error), details=error.details)
            return
        except (ValueError, TypeError, KeyError, UnicodeError, TimeoutError, RecursionError) as error:
            # Only our fixed policy errors are safe to expose. JSON exception
            # details and submitted header values are deliberately omitted.
            message = str(error) if isinstance(error, ModelPolicyError) else "Invalid or timed-out harness request"
            await send_error(send, 400, message)
            return
        event = {"kind": "proxy_request", "request_kind": "token_count" if path.endswith("/count_tokens") else "inference", "run_id": run_id, "alias": selection["alias"], "catalog_id": selection["catalog_id"], "fcc_model": selection["fcc_model"], "catalog_fetched_at": selection["catalog"]["fetched_at"], "status": "dispatching", "resolved_upstream_model": None, "resolved_upstream_provider": None, "resolution_provenance": "unknown; FCC model echo is not upstream evidence", "provider_dispatch_observed": None, **context_health(context)}
        event["request_observation_id"] = request_observation_id
        if free_failover_plan is not None:
            event["free_failover_policy"] = "exact_free_pre_response_v1"
            event["free_failover_eligible_count"] = free_failover_plan["eligible_count"]
            event["free_failover_candidate_count"] = len(free_failover_plan["fallback_models"])
            event["free_failover_catalog_sha256"] = free_failover_plan.get("catalog_sha256")
        recorder = activity = None
        if not is_count:
            try:
                options = {"root": self.activity_root} if self.activity_root is not None else {}
                recorder = liveness_store.open_request_activity(
                    run_id, activity_nonce, event["request_observation_id"],
                    model=selection["fcc_model"], **options)
                if recorder is not None:
                    activity = ResponseActivity(admitted_monotonic=recorder.admitted_monotonic)
            except (OSError, liveness_store.LivenessError):
                await send_error(send, 503, "Cannot admit request to the harness liveness journal")
                return
        if self.local_selection is not None:
            event.update(local_only=True, local_config_sha256=selection["local_config_sha256"],
                         local_model_digest=selection["local_runtime"]["model_digest"])
        if self.gateway_config is not None:
            event.update(gateway_config_sha256=self.gateway_config["config_sha256"],
                         gateway_attempt_count=0, gateway_dispatch_observed=False)
        # An unwritable audit record fails before dispatch. Completion records
        # never trigger a retry, even if the downstream request already ran.
        try:
            record_health(event, path=self.health_path)
        except OSError:
            await send_error(send, 503, "Cannot persist harness routing evidence")
            return
        routed_scope = {**scope, "headers": [(k, v) for k, v in headers if k.lower() not in {b"content-length", b"x-harness-model", b"x-harness-run-id", b"x-harness-liveness"}] + [(b"content-length", str(len(body)).encode())]}
        delivered = False
        started = time.monotonic()
        observation = ResponseObservation(request_kind=event["request_kind"], requested_model=selection["fcc_model"])
        cancelled = interrupted = False
        gateway_metrics = None
        last_activity_write = None
        last_activity_snapshot = {}

        def persist_activity(*, force=False, terminal=False):
            nonlocal last_activity_write, last_activity_snapshot
            if activity is None:
                return
            value = activity.snapshot(terminal=terminal, metrics=gateway_metrics)
            observed = time.monotonic()
            first_changed = any(value[key] != last_activity_snapshot.get(key) for key in (
                "first_output_monotonic", "first_meaningful_monotonic", "first_body_monotonic"))
            if force or first_changed or last_activity_write is None or observed - last_activity_write >= 1:
                recorder.write(value)
                last_activity_write, last_activity_snapshot = observed, value

        try:
            persist_activity(force=True)
        except (OSError, liveness_store.LivenessError):
            await send_error(send, 503, "Cannot persist harness liveness evidence")
            return

        async def routed_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            message = await receive()
            if message["type"] == "http.disconnect":
                observation.disconnect()
            return message

        async def routed_send(message):
            if message["type"] == "http.response.start":
                event["http_status"] = message["status"]
                event["status"] = "rate_limited" if message["status"] == 429 else "http_error" if message["status"] >= 400 else "http_response"
                if message["status"] == 429:
                    event["rate_limit_origin"] = "unknown_upstream_or_fcc_recovery"
                observation.start(message["status"], message.get("headers", []))
                if activity is not None:
                    activity.headers(message["status"], message.get("headers", []))
                    persist_activity(force=True)
                message = {**message, "headers": list(message.get("headers", [])) + [(b"x-harness-routing-protocol", str(ROUTING_PROTOCOL).encode())]}
            if message["type"] == "http.response.body" and activity is not None:
                activity.received(message.get("body", b""), more_body=message.get("more_body", False))
                persist_activity()
            await send(message)
            if message["type"] == "http.response.body":
                observation.body(message.get("body", b""), more_body=message.get("more_body", False))
                if activity is not None:
                    activity.delivered(message.get("body", b""))
                    persist_activity()

        if self.gateway_config is not None:
            import gateway_runtime
            transport_scope = gateway_runtime.request_scope(selection)
        elif selection.get("temporary_runtime"):
            import temporary_model_runtime
            transport_scope = temporary_model_runtime.request_scope(
                selection, activity_callback=(lambda: persist_activity(force=True)) if activity is not None else None,
                fallback_plan=temporary_fallback_plan)
        else:
            import fcc_liveness_transport
            transport_scope = fcc_liveness_transport.request_scope(
                activity_callback=(lambda: persist_activity(force=True)) if activity is not None else None,
                free_failover=free_failover_plan,
                complete_dispatch_observation=(self.observed_openrouter
                    and selection["fcc_model"].startswith("open_router/")))
        with transport_scope as gateway_metrics:
            try:
                await self.app(routed_scope, routed_receive, routed_send)
            except BaseException as error:
                cancelled = isinstance(error, asyncio.CancelledError)
                interrupted = not cancelled
                event.update(status="interrupted", error_type=type(error).__name__)
                raise
            finally:
                try:
                    if self.gateway_config is None and not selection.get("temporary_runtime"):
                        await fcc_liveness_transport.finish_request()
                    persist_activity(force=True, terminal=True)
                except (OSError, liveness_store.LivenessError):
                    # Missing terminal/close receipt blocks retry; never invent
                    # an acknowledgement after a journal persistence failure.
                    print("harness: final liveness evidence could not be persisted", file=sys.stderr)
                event.update(observation.finish(cancelled=cancelled, interrupted=interrupted))
                if gateway_metrics is not None:
                    event.update(gateway_metrics)
                event["elapsed_seconds"] = round(time.monotonic() - started, 3)
                try:
                    record_health(event, path=self.health_path)
                except OSError:
                    print("harness: routing completion evidence could not be persisted; no request replayed", file=sys.stderr)


def build_inference_app(settings, *, log_file=None, runtime_factory=None):
    """Own only provider requests, never FCC's shared interactive application.

    The upstream HTTP factory retains authentication, request cancellation,
    streaming and error translation. Its admin, messaging and code capabilities
    are deliberately absent and their routes removed. In particular this never
    constructs ApplicationRuntime, ManagedConfigStore or SQLiteDatabase.
    """
    from free_claude_code.api.app import create_app
    from free_claude_code.api.ports import ApiServices
    from free_claude_code.api.routes import router as inference_routes
    from free_claude_code.runtime.provider_manager import ProviderRuntimeManager

    if log_file is not None:
        from free_claude_code.config.logging_config import configure_logging
        configure_logging(log_file, level=settings.log_level, verbose_third_party=False)

    manager = ProviderRuntimeManager(settings, **({"runtime_factory": runtime_factory} if runtime_factory is not None else {}))
    app = create_app(ApiServices(requests=manager, admin=None, tasks=None, web_tools=None, integrations=None))
    allowed = {"/health", "/v1/messages", "/v1/messages/count_tokens"}
    # FastAPI may defer included routers, so filter the upstream endpoint
    # router itself rather than assuming the assembled app has flat routes.
    app.router.routes[:] = [route for route in inference_routes.routes if route.path in allowed]

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            try:
                await manager.close()
            finally:
                if log_file is not None:
                    # Uvicorn re-raises SIGTERM after lifespan ends. Drain and
                    # release our queued sink before that bypasses Python exit.
                    from loguru import logger
                    await logger.complete()
                    logger.remove()

    app.router.lifespan_context = lifespan
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "run"])
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--local-only", action="store_true", help="Use only the verified managed Ollama runtime; no cloud settings or fallback")
    parser.add_argument("--gateway-only", action="store_true", help="Use only the explicit loopback gateway configuration; no saved FCC credentials or fallback")
    args = parser.parse_args()
    if args.local_only and args.gateway_only:
        parser.error("local-only and gateway-only are mutually exclusive")
    if args.port is None:
        args.port = 18084 if args.gateway_only else 18083 if args.local_only else 18082
    report = compatibility()
    if args.action == "check":
        print(json.dumps(report, indent=2))
        return 0 if report["compatible"] else 2
    if not 1024 <= args.port <= 65535:
        parser.error("port must be in 1024..65535")
    install()
    from importlib.metadata import version
    import uvicorn

    task_root = Path(__file__).resolve().parents[1]
    task_logs = task_root / "runs" / ("gateway-vision-server" if args.gateway_only else "local-vision-server" if args.local_only else "vision-server")
    task_logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ["LOG_FILE"] = str(task_logs / "server.log")
    local_selection = None
    gateway_config = None
    provider_factory = None
    temporary_leases = []
    if args.gateway_only:
        import gateway_policy
        import gateway_runtime
        gateway_config = gateway_policy.load_config()
        settings = gateway_runtime.gateway_settings(gateway_config, port=args.port)
        provider_factory = gateway_runtime.runtime_factory(gateway_config)
    elif args.local_only:
        local_selection = select_model("local", "workspace")
        install_local_network_guard(local_selection["local_runtime"]["base_url"])
        settings = local_harness_settings(local_selection, port=args.port)
    else:
        # Resolve existing credentials read-only, with no managed-config migration.
        from free_claude_code.config.env_files import dotenv_values_from_file
        from free_claude_code.config.paths import managed_env_path
        from free_claude_code.config.loader import compose_settings_snapshot
        env = dict(os.environ)
        env.update(HOST="127.0.0.1", PORT=str(args.port), FCC_OPEN_BROWSER="false", LOG_RAW_API_PAYLOADS="false", LOG_RAW_SSE_EVENTS="false", LOG_RAW_MESSAGING_CONTENT="false", LOG_RAW_CLI_DIAGNOSTICS="false", VOICE_NOTE_ENABLED="false")
        managed = managed_env_path()
        values = dotenv_values_from_file(managed) if managed.is_file() else {}
        settings = harness_settings(compose_settings_snapshot(values, env).settings)
        import functools
        import temporary_model_policy
        import temporary_model_runtime
        import fcc_liveness_transport
        temporary_leases = temporary_model_policy.load()["leases"]
        settings = temporary_model_runtime.augment_settings(settings, temporary_leases)
        provider_factory = functools.partial(temporary_model_runtime.runtime_factory, leases=temporary_leases,
                                             provider_constructor=fcc_liveness_transport.create_provider)
    app = ModelRoutingMiddleware(build_inference_app(settings, log_file=task_logs / "server.log", runtime_factory=provider_factory),
                                 local_selection=local_selection, gateway_config=gateway_config,
                                 observed_openrouter=not args.local_only and not args.gateway_only,
                                 temporary_lease_ids=[item["lease_id"] for item in temporary_leases])
    fcc_version = version("free-claude-code")

    async def wrapped(scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and path == "/_harness/status" and scope.get("method") == "GET":
            response = {"harness": "victron-claude", "vision_adapter": True, "native_tool_images": True, "runtime_scope": "inference_only", "assistant_placeholder_adapter": True, "context_admission_policy": 1, "context_estimator": "utf8_bytes_plus_image_reserve_v1", "default_model": None, "model_routing_protocol": ROUTING_PROTOCOL, "liveness_protocol": 1, "routing_headers": [MODEL_HEADER, RUN_HEADER], "configured_fallbacks": [], "port": args.port, "pid": os.getpid(), "control_nonce": os.environ.get("HARNESS_PROXY_NONCE")}
            response.update(fcc_version=fcc_version, reviewed_fcc_revision=report["reviewed_fcc_revision"])
            response["local_only"] = args.local_only
            response["gateway_only"] = args.gateway_only
            if not args.local_only and not args.gateway_only:
                response.update(temporary_model_protocol=1, temporary_lease_ids=[item["lease_id"] for item in temporary_leases])
            if gateway_config is not None:
                response.update(gateway_model_protocol=1, gateway_config_sha256=gateway_config["config_sha256"])
            if local_selection is not None:
                response.update(local_model_protocol=1, local_config_sha256=local_selection["local_config_sha256"],
                                local_model=local_selection["fcc_model"], local_context_length=local_selection["context_limits"]["context_length"])
            body = json.dumps(response).encode()
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": body})
            return
        await app(scope, receive, send)

    print(f"Vision overlay proxy http://127.0.0.1:{args.port}; installed FCC remains unchanged.", flush=True)
    uvicorn.run(wrapped, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=5)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"fcc-vision-server: {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(2)

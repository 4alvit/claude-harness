"""Owned transport for temporary offers; ordinary FCC providers stay untouched."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import json
import time

import anyio
import httpx2

import temporary_model_policy as policy
from provider_error_metadata import error_metadata, safe_zenmux_request_id

_CURRENT = ContextVar("temporary_model_request", default=None)
BASE_URLS = {"ollama_cloud": "https://ollama.com/v1", "open_router": "https://openrouter.ai/api/v1",
             "zenmux": "https://zenmux.ai/api/v1"}
MAX_REQUEST_BYTES = 24 * 1024 * 1024
CLOSE_TIMEOUT_SECONDS = 3
ERROR_BODY_MAX_BYTES = 16 * 1024
ERROR_BODY_TIMEOUT_SECONDS = 0.25
OPENROUTER_ROUTING = {"allow_fallbacks": False, "require_parameters": True,
                      "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0}}
ZENMUX_FAILOVER_STATUSES = frozenset({401, 402, 403, 404, 408, 429, 500, 502, 503, 504, 529})
MAX_ZENMUX_FALLBACK_ATTEMPTS = policy.MAX_ZENMUX_FREE_FALLBACKS


@contextmanager
def request_scope(selection, *, activity_callback=None, fallback_plan=None,
                  fallback_source_request=None, fallback_reasoning=None):
    import model_policy
    binding = selection["temporary_runtime"]
    if fallback_plan is not None:
        if (not isinstance(fallback_plan, dict)
                or fallback_plan.get("primary_model") != policy.ZENMUX_MODEL
                or type(fallback_plan.get("enabled")) is not bool
                or not isinstance(fallback_plan.get("fallback_models"), list)
                or len(fallback_plan["fallback_models"]) > MAX_ZENMUX_FALLBACK_ATTEMPTS
                or fallback_plan.get("attempt_limit") != 1 + len(fallback_plan["fallback_models"])
                or fallback_plan["enabled"] != bool(fallback_plan["fallback_models"])
                or type(fallback_plan.get("require_image")) is not bool
                or not isinstance(fallback_plan.get("run_id"), str)
                or not model_policy.RUN_ID_RE.fullmatch(fallback_plan["run_id"])):
            raise ValueError("Malformed ZenMux free-fallback plan")
        if (binding.get("provider") != "zenmux" or binding.get("model_id") != policy.ZENMUX_MODEL
                or any(not model_id or not model_policy.is_exact_free_model_id(model_id)
                       for model_id in fallback_plan["fallback_models"])
                or len(set(fallback_plan["fallback_models"])) != len(fallback_plan["fallback_models"])):
            raise ValueError("ZenMux free-fallback plan is not bound to an exact zero-price route")
    current = {"binding": selection["temporary_runtime"], "metrics": {
        "temporary_attempt_count": 0, "temporary_dispatch_observed": False,
        "temporary_http_status": None, "temporary_transport_status": "not_dispatched",
        "temporary_lease_id": selection["temporary_runtime"]["lease_id"],
        "temporary_local_stream_closed": False, "temporary_local_stream_close_error": False,
        "temporary_primary_stream_bytes_yielded": 0, "temporary_primary_stream_end": "not_started",
        "temporary_fallback_stream_bytes_yielded": 0, "temporary_fallback_stream_end": "not_started",
        "temporary_fallback_attempt_count": 0, "temporary_fallback_attempted_models": "",
        "temporary_fallback_selected_model": None, "temporary_fallback_last_http_status": None,
        "temporary_fallback_candidate_count": len(fallback_plan.get("fallback_models", [])) if fallback_plan else 0,
        "temporary_fallback_policy": ("zenmux_to_exact_free_openrouter_pre_response_v1"
                                      if binding.get("provider") == "zenmux" else None),
        "temporary_fallback_outcome": (fallback_plan.get("reason", "not_configured")
                                        if fallback_plan is not None else "not_applicable")},
        "activity_callback": activity_callback, "fallback_plan": fallback_plan,
        "temporary_primary_attempted": False,
        # Raw task data remains request-scoped in memory and is never copied to
        # metrics, health records, lease files or logs.
        "fallback_source_request": fallback_source_request,
        "fallback_reasoning": fallback_reasoning}
    effort = policy.requested_reasoning_effort(current["binding"])
    if effort is not None:
        current["metrics"].update(temporary_reasoning_policy_version=1,
                                  temporary_requested_reasoning_effort=effort,
                                  temporary_wire_reasoning_effort=None)
    token = _CURRENT.set(current)
    try:
        yield current["metrics"]
    finally:
        current["fallback_source_request"] = None
        current["fallback_reasoning"] = None
        _CURRENT.reset(token)


def augment_settings(settings, leases=None):
    """Register only in-memory custom identities, without copying credentials."""
    from free_claude_code.config.custom_providers import CustomProviderDefinition
    definitions = list(settings.custom_providers)
    existing = {item.provider_id for item in definitions}
    for lease in policy.load()["leases"] if leases is None else leases:
        provider_id = "custom_" + lease["lease_id"]
        if provider_id in existing:
            raise policy.TemporaryModelError("Temporary provider identity conflicts with saved FCC configuration")
        definitions.append(CustomProviderDefinition.model_validate({
            "provider_id": provider_id, "display_name": "Temporary " + lease["model_id"],
            "base_url": BASE_URLS[lease["provider"]], "api_format": "openai_chat",
            "model_ids": [lease["model_id"]]}))
    return settings.model_copy(update={"custom_providers": tuple(definitions)})


def _failure():
    # Non-retryable status prevents the FCC admission layer from replaying a
    # temporary offer after its deadline or an ambiguous provider failure.
    return httpx2.Response(400, json={"error": {"type": "invalid_request_error",
                                              "message": "Temporary model request stopped; inspect retained route evidence before retrying"}})


async def _capture_error_metadata(response, binding, metrics):
    """Read a bounded error body for closed-vocabulary metadata, never response text."""
    status = "temporary_error_body_status"
    if response.headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
        metrics[status] = "unsupported_encoding"
        return
    remaining = policy._timestamp(binding["effective_cutoff"]) - time.time()
    if remaining <= 0:
        metrics[status] = "timeout"
        return
    data = bytearray()
    try:
        async with asyncio.timeout(min(ERROR_BODY_TIMEOUT_SECONDS, remaining)):
            # Pre-buffered MockTransport responses have already consumed their stream.
            # Streaming responses remain owned by _ExpiringStream and are closed there.
            if response.is_stream_consumed:
                if len(response.content) > ERROR_BODY_MAX_BYTES:
                    metrics[status] = "too_large"
                    return
                data.extend(response.content)
            else:
                async for chunk in response.stream:
                    # Also bound a stream that repeatedly yields empty chunks
                    # without awaiting transport IO itself.
                    await asyncio.sleep(0)
                    if len(data) + len(chunk) > ERROR_BODY_MAX_BYTES:
                        metrics[status] = "too_large"
                        return
                    data.extend(chunk)
        if not data:
            metrics[status] = "empty"
            return
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError, RecursionError):
            metrics[status] = "invalid_json"
            return
        metrics.update(error_metadata(value))
    except asyncio.CancelledError:
        metrics[status] = "cancelled"
        raise
    except TimeoutError:
        metrics[status] = "timeout"
    except (httpx2.HTTPError, OSError, ValueError, TypeError, NotImplementedError):
        metrics[status] = "read_error"


async def _capture_error_and_close(response, resources, binding, metrics):
    try:
        await _capture_error_metadata(response, binding, metrics)
    except BaseException as error:
        # Match pre-header cleanup: preserve cancellation/first failure, but do
        # not turn a new cancellation during cleanup into a successful response.
        try:
            await resources.aclose()
        except BaseException as cleanup_error:
            if isinstance(cleanup_error, asyncio.CancelledError) and not isinstance(error, asyncio.CancelledError):
                raise
        raise
    await resources.aclose()


def enforce_reasoning_policy(value, route):
    """Use one unambiguous wire control; never alter conversation history."""
    effort = policy.requested_reasoning_effort(route)
    if effort is None:
        return value
    if any(key in value for key in ("reasoning", "thinking", "think")):
        raise policy.TemporaryModelError("Ambiguous temporary-model reasoning controls")
    return {**value, "reasoning_effort": effort}


class _FallbackIneligible(ValueError):
    """A candidate cannot safely receive this exact FCC request."""


def _project_openrouter_fallback(current, model_id, lease, row):
    """Rebuild the original FCC request with OpenRouter's installed profile."""
    source_request = current.get("fallback_source_request")
    reasoning = current.get("fallback_reasoning")
    if source_request is None:
        raise _FallbackIneligible("Typed FCC request is unavailable")

    if __package__:
        from .context_budget import admit_request, catalog_limits
    else:
        from context_budget import admit_request, catalog_limits
    from free_claude_code.core.reasoning import DEFAULT_REASONING_POLICY
    from free_claude_code.providers.model_listing import extract_tool_capable_model_infos
    from free_claude_code.providers.open_router.client import OpenRouterChatBehavior, _PROFILE
    from free_claude_code.providers.reasoning_compatibility import prepare_messages_reasoning

    if reasoning is None:
        reasoning = DEFAULT_REASONING_POLICY
    infos = extract_tool_capable_model_infos({"data": [row]}, provider_name="OPENROUTER")
    model_info = next((item for item in infos if item.model_id == model_id), None)
    if model_info is None:
        raise _FallbackIneligible("OpenRouter model metadata does not prove tool support")

    request = source_request.model_copy(update={"model": model_id}, deep=True)
    prepared, wire_reasoning = prepare_messages_reasoning(
        request, reasoning, model_info=model_info,
        can_disable=bool(_PROFILE.reasoning.off_field),
        normal_max_tokens=_PROFILE.request_policy.default_max_tokens)
    behavior = OpenRouterChatBehavior(_PROFILE)
    body = behavior.build_messages_body(prepared, reasoning=wire_reasoning)

    # FCC's OpenAI SDK merges extra_body into the JSON root. Recreate that wire
    # form and reject collisions rather than nesting or overriding silently.
    extra = body.pop("extra_body", {})
    if not isinstance(extra, dict) or set(extra) & set(body):
        raise _FallbackIneligible("OpenRouter extra-body fields are ambiguous")
    body.update(extra)

    limits = catalog_limits(row)
    output = body.get("max_tokens")
    maximum = limits["max_completion_tokens"]
    if (type(output) is not int or output < 1
            or output > lease["max_completion_tokens"]
            or type(maximum) is not int or output > maximum):
        raise _FallbackIneligible("OpenRouter output capacity is insufficient")

    supported = row.get("supported_parameters")
    if not isinstance(supported, list) or not all(isinstance(item, str) for item in supported):
        raise _FallbackIneligible("OpenRouter parameter support is unknown")
    standard = {"model", "messages", "max_tokens", "stream", "stream_options", "provider"}
    parameter_aliases = {"reasoning_effort": "reasoning", "include_reasoning": "reasoning"}
    optional_parameters = {"temperature", "top_p", "top_k", "stop", "n",
                           "presence_penalty", "frequency_penalty", "logit_bias", "user",
                           "seed", "response_format", "metadata", "tools", "tool_choice",
                           "parallel_tool_calls", "reasoning", "reasoning_effort", "include_reasoning"}
    unknown = set(body) - standard - optional_parameters
    if unknown:
        raise _FallbackIneligible("Request contains an unreviewed OpenRouter parameter")
    required = {parameter_aliases.get(key, key) for key in body if key in optional_parameters}
    if not required <= set(supported):
        raise _FallbackIneligible("OpenRouter model does not advertise every request parameter")

    # Check both the original Anthropic request and FCC's newly projected
    # OpenRouter body against this row's real advertised limits.
    selection = {"context_limits": limits, "runtime_scope": "temporary_cloud_offer"}
    try:
        admit_request(source_request.model_dump(mode="json"), selection,
                      converted_payload={**body, "provider": OPENROUTER_ROUTING})
    except (ValueError, TypeError, KeyError) as error:
        raise _FallbackIneligible("OpenRouter model context is insufficient") from error
    return {**body, "provider": OPENROUTER_ROUTING}


class _ExpiringStream(httpx2.AsyncByteStream):
    def __init__(self, stream, binding, *, metrics=None, activity_callback=None,
                 owned_transport=None, on_closed=None, stream_kind="primary"):
        if stream_kind not in {"primary", "fallback"}:
            raise ValueError("Unknown temporary response stream kind")
        self.stream, self.binding = stream, binding
        self.owned_transport, self.on_closed = owned_transport, on_closed
        self.metrics = metrics if metrics is not None else {}
        self.activity_callback = activity_callback
        self._stream_bytes_key = f"temporary_{stream_kind}_stream_bytes_yielded"
        self._stream_end_key = f"temporary_{stream_kind}_stream_end"
        self.metrics.setdefault(self._stream_bytes_key, 0)
        self.metrics.setdefault(self._stream_end_key, "not_started")
        self._close_finished = self._close_failed = False
        self._close_lock = asyncio.Lock()

    async def __aiter__(self):
        iterator = self.stream.__aiter__()
        self.metrics[self._stream_end_key] = "reading"
        first_error = None
        try:
            while True:
                policy.verify_binding(self.binding)
                remaining = policy._timestamp(self.binding["effective_cutoff"]) - time.time()
                if remaining <= 0:
                    raise policy.TemporaryModelError("Temporary stream reached its cutoff")
                try:
                    async with asyncio.timeout(remaining):
                        chunk = await iterator.__anext__()
                except StopAsyncIteration:
                    self.metrics[self._stream_end_key] = "eof"
                    break
                policy.verify_binding(self.binding)
                self.metrics[self._stream_bytes_key] += len(chunk)
                yield chunk
        except asyncio.CancelledError as error:
            self.metrics[self._stream_end_key] = "cancelled"
            first_error = error
            raise
        except GeneratorExit as error:
            # A second iterator may already have drained the transport to EOF.
            if self.metrics.get(self._stream_end_key) != "eof":
                self.metrics[self._stream_end_key] = "consumer_closed_early"
            first_error = error
            raise
        except BaseException as error:
            self.metrics[self._stream_end_key] = "error"
            first_error = error
            raise
        finally:
            if self.metrics.get(self._stream_end_key) == "reading":
                self.metrics[self._stream_end_key] = "consumer_closed_early"
            try:
                await self.aclose()
            except BaseException:
                if first_error is None:
                    raise

    async def aclose(self):
        if self._close_finished:
            return
        if self.metrics.get(self._stream_end_key) == "reading":
            self.metrics[self._stream_end_key] = "consumer_closed_early"
        resources = [value for value in (self.stream, self.owned_transport) if value is not None]
        if not resources:
            # A borrowed transport cancelled before headers has no owned
            # resource to close. Its caller must retain unknown closure.
            if self.on_closed is not None:
                self.on_closed(self)
            return
        try:
            # ASGI disconnect cancellation must allow this same task to finish
            # bounded cleanup before middleware records a terminal receipt.
            # No detached shield task may change that receipt afterwards.
            with anyio.CancelScope(shield=True):
                async with asyncio.timeout(CLOSE_TIMEOUT_SECONDS):
                    async with self._close_lock:
                        if self._close_finished:
                            return
                        failure = None
                        for resource in resources:
                            try:
                                await resource.aclose()
                            except BaseException as error:
                                failure = failure or error
                                if isinstance(error, asyncio.CancelledError):
                                    break
                        if failure is not None:
                            raise failure
                        self._close_finished = True
                        self.metrics["temporary_local_stream_closed"] = not self._close_failed
                        if self.on_closed is not None:
                            self.on_closed(self)
        except BaseException:
            self._close_failed = True
            self.metrics.update(temporary_local_stream_close_error=True, temporary_local_stream_closed=False)
            raise
        finally:
            if self.activity_callback is not None:
                self.activity_callback()


class TemporaryTransport(httpx2.AsyncBaseTransport):
    def __init__(self, lease, *, transport=None, transport_factory=None, fallback_api_key=None):
        if transport is not None and transport_factory is not None:
            raise ValueError("Choose a borrowed transport or an owned transport factory")
        self.lease = lease
        self.transport = transport
        self.fallback_api_key = fallback_api_key if isinstance(fallback_api_key, str) and fallback_api_key else None
        # Temporary routes trade cross-request TLS/pool reuse for explicit
        # ownership even when cancellation happens before response headers.
        self._transport_factory = transport_factory or (lambda: httpx2.AsyncHTTPTransport(trust_env=False, retries=0))
        self._active = set()
        self._closed = False

    @staticmethod
    def _connect_failure(error):
        allowed = tuple(value for value in (getattr(httpx2, "ConnectError", None),
                                            getattr(httpx2, "ConnectTimeout", None),
                                            getattr(httpx2, "ProxyError", None))
                        if isinstance(value, type))
        return bool(allowed) and isinstance(error, allowed)

    @staticmethod
    def _transient_status(status):
        return isinstance(status, int) and status in ZENMUX_FAILOVER_STATUSES

    async def _free_fallback(self, current, payload, request):
        plan = current.get("fallback_plan")
        metrics = current["metrics"]
        if plan is None or not plan.get("enabled"):
            metrics["temporary_fallback_outcome"] = (
                plan.get("reason", "no_eligible_exact_free_models") if plan else "not_configured")
            return None
        if self.fallback_api_key is None:
            metrics["temporary_fallback_outcome"] = "openrouter_credential_unavailable"
            return None
        if current.get("fallback_source_request") is None:
            metrics["temporary_fallback_outcome"] = "typed_fcc_request_unavailable"
            return None
        import model_policy
        for index, model_id in enumerate(plan["fallback_models"]):
            # The temporary lease remains the request's deadline and identity
            # fence even after handing the request to an exact-free provider.
            try:
                lease = policy.verify_binding(current["binding"])
                if lease["provider"] != "zenmux" or lease["model_id"] != policy.ZENMUX_MODEL:
                    raise policy.TemporaryModelError("ZenMux route identity changed")
                row, _snapshot = await asyncio.to_thread(
                    policy.openrouter_row, model_id, require_image=plan["require_image"])
                fallback_payload = _project_openrouter_fallback(current, model_id, lease, row)
                policy.verify_binding(current["binding"])
                remaining = policy._timestamp(current["binding"]["effective_cutoff"]) - time.time()
                if remaining <= 0:
                    raise policy.TemporaryModelError("Temporary model reached its cutoff")
            except _FallbackIneligible:
                metrics["temporary_fallback_outcome"] = "candidate_request_incompatible"
                continue
            except (ValueError, TypeError, KeyError, OSError, RecursionError):
                metrics["temporary_fallback_outcome"] = "catalog_or_lease_revalidation_failed"
                return None

            raw = json.dumps(fallback_payload, separators=(",", ":"), allow_nan=False).encode()
            headers = {"Authorization": "Bearer " + self.fallback_api_key,
                       "Content-Type": "application/json",
                       "Accept": request.headers.get("accept", "application/json")}
            fallback_request = httpx2.Request(
                "POST", BASE_URLS["open_router"] + "/chat/completions", headers=headers,
                content=raw, extensions=request.extensions)
            transport = self._transport_factory()
            resources = _ExpiringStream(None, current["binding"], metrics=metrics,
                                        activity_callback=current["activity_callback"],
                                        owned_transport=transport, on_closed=self._active.discard,
                                        stream_kind="fallback")
            self._active.add(resources)
            metrics["temporary_attempt_count"] += 1
            metrics["temporary_fallback_attempt_count"] += 1
            metrics["temporary_dispatch_observed"] = True
            metrics["temporary_fallback_attempted_models"] = ",".join(filter(
                None, (metrics["temporary_fallback_attempted_models"], model_id)))
            try:
                if current["activity_callback"] is not None:
                    current["activity_callback"]()
                async with asyncio.timeout(min(policy.header_timeout_seconds(lease), remaining)):
                    response = await transport.handle_async_request(fallback_request)
            except BaseException as error:
                try:
                    await resources.aclose()
                except BaseException:
                    if isinstance(error, asyncio.CancelledError):
                        raise
                if not resources._close_finished or resources._close_failed:
                    metrics["temporary_fallback_outcome"] = "stream_close_uncertain"
                    return None
                if isinstance(error, asyncio.CancelledError):
                    metrics["temporary_fallback_outcome"] = "cancelled"
                    raise
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                if self._connect_failure(error) and index + 1 < len(plan["fallback_models"]):
                    metrics["temporary_fallback_outcome"] = "retrying_after_connect_error"
                    continue
                if self._connect_failure(error):
                    metrics["temporary_fallback_outcome"] = "free_routes_connect_failed"
                    return None
                metrics["temporary_fallback_outcome"] = "stopped_after_dispatch_error"
                return None

            resources.stream = response.stream
            metrics["temporary_fallback_last_http_status"] = response.status_code
            if self._transient_status(response.status_code):
                try:
                    await resources.aclose()
                except BaseException:
                    metrics["temporary_fallback_outcome"] = "stream_close_uncertain"
                    return None
                if not resources._close_finished or resources._close_failed:
                    metrics["temporary_fallback_outcome"] = "stream_close_uncertain"
                    return None
                if index + 1 < len(plan["fallback_models"]):
                    metrics["temporary_fallback_outcome"] = "retrying_after_free_route_unavailable"
                    continue
                metrics["temporary_fallback_outcome"] = "free_routes_exhausted"
                return None
            if not 200 <= response.status_code < 300:
                metrics["temporary_fallback_outcome"] = "non_retryable_free_route_error"
                await resources.aclose()
                return None

            metrics["temporary_fallback_selected_model"] = model_id
            metrics["temporary_fallback_outcome"] = "exact_free_route_selected"
            metrics["temporary_transport_status"] = "fallback_response_headers"
            if response.is_closed:
                metrics["temporary_fallback_stream_end"] = "buffered_unobserved"
                await resources.aclose()
                return response
            response.stream = resources
            if current["activity_callback"] is not None:
                try:
                    current["activity_callback"]()
                except BaseException:
                    try:
                        await response.aclose()
                    except BaseException:
                        pass
                    raise
            return response
        metrics["temporary_fallback_outcome"] = "free_routes_exhausted"
        return None

    async def handle_async_request(self, request):
        current = _CURRENT.get()
        if self._closed or current is None or current["binding"]["lease_id"] != self.lease["lease_id"]:
            return _failure()
        metrics = current["metrics"]
        if current["temporary_primary_attempted"]:
            metrics["temporary_transport_status"] = "retry_blocked"
            return _failure()
        try:
            lease = policy.verify_binding(current["binding"])
            if lease != self.lease:
                raise policy.TemporaryModelError("Temporary lease changed; restart its proxy")
            if request.method != "POST" or str(request.url) != BASE_URLS[lease["provider"]] + "/chat/completions":
                raise policy.TemporaryModelError("Unexpected temporary-model endpoint")
            raw = bytearray()
            async for chunk in request.stream:
                raw.extend(chunk)
                if len(raw) > MAX_REQUEST_BYTES:
                    raise policy.TemporaryModelError("Temporary-model request exceeds its byte bound")
            value = json.loads(raw, object_pairs_hook=policy._pairs, parse_constant=policy._constant)
            if (not isinstance(value, dict) or value.get("model") != lease["model_id"]
                    or any(key in value for key in ("models", "provider", "plugins", "route", "transforms", "extra_body"))):
                raise policy.TemporaryModelError("Temporary model routing changed")
            if "max_output_tokens" in value or ("max_tokens" in value and "max_completion_tokens" in value):
                raise policy.TemporaryModelError("Ambiguous temporary-model output limits")
            output = value.get("max_tokens", value.get("max_completion_tokens"))
            if type(output) is not int or not 1 <= output <= lease["max_completion_tokens"]:
                raise policy.TemporaryModelError("Temporary-model output exceeds its configured ceiling")
            if policy.requested_reasoning_effort(lease) is not None:
                value = enforce_reasoning_policy(value, lease)
                raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            if lease["provider"] == "open_router":
                await asyncio.to_thread(policy.openrouter_row, lease["model_id"])
                value["provider"] = OPENROUTER_ROUTING
                raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            policy.verify_binding(current["binding"])
            remaining = policy._timestamp(current["binding"]["effective_cutoff"]) - time.time()
            if remaining <= 0:
                raise policy.TemporaryModelError("Temporary model reached its cutoff")
        except (ValueError, TypeError, KeyError, OSError, RecursionError):
            metrics["temporary_transport_status"] = "request_rejected"
            return _failure()
        headers = [(key, value) for key, value in request.headers.multi_items()
                   if key.lower() not in {"content-length", "transfer-encoding", "cookie"}]
        request = httpx2.Request(request.method, request.url, headers=headers, content=bytes(raw), extensions=request.extensions)
        transport = self.transport if self.transport is not None else self._transport_factory()
        resources = _ExpiringStream(None, current["binding"], metrics=metrics,
                                    activity_callback=current["activity_callback"],
                                    owned_transport=transport if self.transport is None else None,
                                    on_closed=self._active.discard)
        self._active.add(resources)
        current["temporary_primary_attempted"] = True
        metrics.update(temporary_attempt_count=1, temporary_dispatch_observed=True, temporary_transport_status="dispatched")
        if policy.requested_reasoning_effort(lease) is not None:
            metrics["temporary_wire_reasoning_effort"] = value["reasoning_effort"]
        try:
            if current["activity_callback"] is not None:
                current["activity_callback"]()
            async with asyncio.timeout(min(policy.header_timeout_seconds(lease), remaining)):
                response = await transport.handle_async_request(request)
        except BaseException as error:
            if isinstance(error, (httpx2.HTTPError, TimeoutError)):
                metrics["temporary_transport_status"] = "network_error"
            try:
                await resources.aclose()
            except BaseException as cleanup_error:
                if isinstance(cleanup_error, asyncio.CancelledError) and not isinstance(error, asyncio.CancelledError):
                    raise
            if isinstance(error, (httpx2.HTTPError, TimeoutError)):
                if self._connect_failure(error) and lease["provider"] == "zenmux":
                    if not resources._close_finished or resources._close_failed:
                        metrics["temporary_fallback_outcome"] = "stream_close_uncertain"
                        return _failure()
                    metrics["temporary_transport_status"] = "primary_connect_error"
                    response = await self._free_fallback(current, value, request)
                    return response if response is not None else _failure()
                return _failure()
            raise
        resources.stream = response.stream
        metrics["temporary_http_status"] = response.status_code
        if not 200 <= response.status_code < 300:
            metrics["temporary_transport_status"] = "http_error"
            if lease["provider"] == "zenmux":
                provider_request_id = safe_zenmux_request_id(response.headers.get("x-zenmux-requestid"))
                if provider_request_id is not None:
                    metrics["temporary_provider_request_id"] = provider_request_id
            await _capture_error_and_close(response, resources, current["binding"], metrics)
            if lease["provider"] == "zenmux" and self._transient_status(response.status_code):
                if not resources._close_finished or resources._close_failed:
                    metrics["temporary_fallback_outcome"] = "stream_close_uncertain"
                    return _failure()
                metrics["temporary_fallback_outcome"] = "primary_unavailable"
                fallback = await self._free_fallback(current, value, request)
                return fallback if fallback is not None else _failure()
            if lease["provider"] == "zenmux":
                metrics["temporary_fallback_outcome"] = "non_retryable_primary_http_error"
            return _failure()
        metrics["temporary_transport_status"] = "response_headers"
        if lease["provider"] == "zenmux" and current.get("fallback_plan") is not None:
            metrics["temporary_fallback_outcome"] = "primary_response_headers"
        # Fallback is permanently closed after a successful response starts.
        # Drop duplicate typed-request references immediately rather than
        # retaining prompt/tool payloads for the lifetime of a long stream.
        current["fallback_source_request"] = None
        current["fallback_reasoning"] = None
        if response.is_closed:
            metrics["temporary_primary_stream_end"] = "buffered_unobserved"
            await resources.aclose()
            return response
        response.stream = resources
        try:
            if current["activity_callback"] is not None:
                current["activity_callback"]()
        except BaseException:
            # A failed journal write cannot transfer ownership of an open
            # upstream response to the caller. Close it, preserving the first
            # failure even if the cleanup observer also cannot persist.
            try:
                await response.aclose()
            except BaseException:
                pass
            raise
        return response

    async def aclose(self):
        self._closed = True
        failure = None
        for resources in tuple(self._active):
            try:
                await resources.aclose()
            except BaseException as error:
                failure = failure or error
        if self.transport is not None:
            try:
                await self.transport.aclose()
            except BaseException as error:
                failure = failure or error
        if failure is not None:
            raise failure


def runtime_factory(settings, registry, *, leases=None, provider_constructor=None):
    """Override only lease-specific custom IDs; delegate all ordinary providers."""
    from free_claude_code.config.provider_catalog import PROVIDER_CATALOG
    from free_claude_code.providers.runtime.config import build_provider_config
    from free_claude_code.providers.runtime.runtime import ProviderRuntime, create_provider
    from free_claude_code.providers.openai_chat import OpenAIChatProvider, OPENAI_CHAT_PROFILES
    from free_claude_code.providers.endpoint_types import HttpEndpoint
    from free_claude_code.providers.model_listing import model_infos_from_ids
    from free_claude_code.core.reasoning import ReasoningEffort, ReasoningPolicy
    from dataclasses import replace
    leases = {"custom_" + item["lease_id"]: item for item in (policy.load()["leases"] if leases is None else leases)}

    class TemporaryProvider(OpenAIChatProvider):
        # The upstream transport is used only with an explicit EndpointContext.
        # Keep the SDK's ordinary client away from every inference dispatch.
        def __init__(self, config, *, lease, endpoint_transport, **options):
            super().__init__(config, endpoint_transport=endpoint_transport, **options)
            self._temporary_endpoint = HttpEndpoint(config.base_url, {}, config.api_key)
            self._temporary_transport = endpoint_transport
            self._temporary_model = lease["model_id"]
            effort = policy.requested_reasoning_effort(lease)
            self._temporary_reasoning = ReasoningPolicy.on(effort=ReasoningEffort(effort)) if effort else None

        async def endpoint(self, *, force_refresh=False):
            return self._temporary_endpoint

        async def list_model_infos(self):
            return model_infos_from_ids([self._temporary_model])

        def stream_messages(self, request, input_tokens=0, **options):
            if self._temporary_reasoning is not None:
                options["reasoning"] = self._temporary_reasoning
            current = _CURRENT.get()
            fallback_plan = current.get("fallback_plan") if current is not None else None
            if (current is not None and isinstance(fallback_plan, dict)
                    and fallback_plan.get("enabled")
                    and current["binding"].get("provider") == "zenmux"):
                from free_claude_code.core.reasoning import DEFAULT_REASONING_POLICY
                current["fallback_source_request"] = request.model_copy(deep=True)
                current["fallback_reasoning"] = options.get("reasoning", DEFAULT_REASONING_POLICY)
            return super().stream_messages(request, input_tokens, **{**options, "endpoint_context": self})

        def stream_responses(self, request, input_tokens=0, **options):
            if self._temporary_reasoning is not None:
                options["reasoning"] = self._temporary_reasoning
            return super().stream_responses(request, input_tokens, **{**options, "endpoint_context": self})

        async def cleanup(self):
            try:
                await super().cleanup()
            finally:
                await self._temporary_transport.aclose()

    async def constructor(provider_id, current_settings, current_registry, api_key_number):
        lease = leases.get(provider_id)
        if lease is None:
            if policy.is_temporary(provider_id + "/reserved"):
                raise policy.TemporaryModelError("Unregistered temporary provider identity")
            constructor = provider_constructor or create_provider
            return await constructor(provider_id, current_settings, current_registry, api_key_number)
        if api_key_number != 1:
            raise policy.TemporaryModelError("Temporary offers do not rotate credentials")
        config = build_provider_config(PROVIDER_CATALOG[lease["provider"]], current_settings)
        config = replace(config, base_url=BASE_URLS[lease["provider"]], proxy=None)
        fallback_api_key = None
        if lease["provider"] == "zenmux":
            try:
                fallback_config = build_provider_config(PROVIDER_CATALOG["open_router"], current_settings)
                fallback_api_key = fallback_config.api_key
            except Exception:
                # The primary ZenMux route stays usable when the separate free
                # fallback credential is absent; no paid FCC fallback is added.
                fallback_api_key = None
        options = {"admission": current_registry.get(provider_id),
                   "endpoint_transport": TemporaryTransport(lease, fallback_api_key=fallback_api_key)}
        if lease["provider"] == "open_router":
            from free_claude_code.providers.open_router.client import OpenRouterChatBehavior, _PROFILE
            options["behavior"] = OpenRouterChatBehavior(_PROFILE)
        elif lease["provider"] == "zenmux":
            options["profile"] = OPENAI_CHAT_PROFILES["zenmux"]
        else:
            options["profile"] = OPENAI_CHAT_PROFILES["ollama_cloud"]
        return TemporaryProvider(config, lease=lease, **options)

    return ProviderRuntime(settings, registry, provider_constructor=constructor)

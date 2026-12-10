"""Request-owned OpenRouter transports with explicit local closure receipts.

The SDK and FCC keep their ordinary conversion, admission and retry policies.
Each physical HTTP request owns its pool so cancellation before headers can
close that request without touching another caller's connection.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

import anyio
import httpx2

_CURRENT = ContextVar("fcc_observed_request", default=None)
CLOSE_TIMEOUT_SECONDS = 3
MAX_FAILOVER_BODY_BYTES = 32 * 1024 * 1024
TRANSIENT_OPENROUTER_STATUSES = frozenset({404, 429, 500, 502, 503, 504, 529})
FREE_PRICE_ROUTING = {"allow_fallbacks": False, "require_parameters": True,
                      "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0}}
FAILOVER_COOLDOWN_SECONDS = 30
_COOLDOWN_LOCK = threading.Lock()
_MODEL_COOLDOWNS: dict[str, float] = {}
_RUN_COOLDOWNS: dict[str, float] = {}


def _unique_json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _retryable_connect_error(error):
    # Read/write failures may happen after the upstream has received a body.
    # Only connection establishment errors are eligible for route failover.
    allowed = tuple(value for value in (getattr(httpx2, "ConnectError", None),
                                        getattr(httpx2, "ConnectTimeout", None),
                                        getattr(httpx2, "ProxyError", None))
                    if isinstance(value, type))
    return bool(allowed) and isinstance(error, allowed)


def _openrouter_chat_request(request):
    return (request.method == "POST" and request.url.host == "openrouter.ai"
            and request.url.path.rstrip("/") == "/api/v1/chat/completions")


async def _read_request_body(request):
    raw = await request.aread()
    if len(raw) > MAX_FAILOVER_BODY_BYTES:
        raise ValueError("request body exceeds the failover parsing limit")
    return raw


def _rebuild_request(request, raw):
    headers = [(key, value) for key, value in request.headers.multi_items()
               if key.lower() not in {"content-length", "transfer-encoding", "cookie"}]
    return httpx2.Request(request.method, request.url, headers=headers, content=raw,
                          extensions=request.extensions)


def _failover_stopped_response(request):
    """Return one non-retryable adapter error after Harness owns the route budget."""
    return httpx2.Response(400,
                           headers={"x-harness-free-failover": "stopped", "retry-after": "5"},
                           json={"error": {"message": "Harness exhausted its bounded exact free-model route attempts"}},
                           request=request)


def _prune_cooldowns(table, now):
    for key, deadline in tuple(table.items()):
        if deadline <= now:
            table.pop(key, None)


def _is_cooled(table, key):
    now = time.monotonic()
    with _COOLDOWN_LOCK:
        _prune_cooldowns(table, now)
        return table.get(key, 0) > now


def _add_cooldown(table, key):
    if not isinstance(key, str):
        return
    now = time.monotonic()
    with _COOLDOWN_LOCK:
        _prune_cooldowns(table, now)
        if len(table) >= 2048:
            table.pop(next(iter(table)))
        table[key] = now + FAILOVER_COOLDOWN_SECONDS


def _cool_model(model_id):
    _add_cooldown(_MODEL_COOLDOWNS, model_id)


def _cool_run(run_id):
    _add_cooldown(_RUN_COOLDOWNS, run_id)


def _model_is_cooled(model_id):
    return _is_cooled(_MODEL_COOLDOWNS, model_id)


def _run_is_cooled(run_id):
    return _is_cooled(_RUN_COOLDOWNS, run_id)


class _RequestState:
    def __init__(self, callback=None, *, complete_dispatch_observation=False, free_failover=None):
        self.callback = callback
        self.complete_dispatch_observation = complete_dispatch_observation
        self.free_failover = free_failover
        self.free_failover_consumed = False
        self.free_failover_active_model = None
        self.free_failover_exhausted = False
        self.free_failover_attempt_models = []
        self.resources = set()
        self.finished = False
        self.failed = False
        self.metrics = {"upstream_dispatch_observed": False,
                        "upstream_local_stream_closed": False,
                        "upstream_local_stream_close_error": False}
        if free_failover is not None:
            self.metrics.update(free_failover_policy="exact_free_pre_response_v1",
                                free_failover_primary_model=free_failover["primary_model"],
                                free_failover_eligible_count=free_failover["eligible_count"],
                                free_failover_candidate_count=len(free_failover["fallback_models"]),
                                free_failover_cooldown_skipped_count=0,
                                free_failover_attempt_count=0, free_failover_attempted_models="",
                                free_failover_selected_model=None, free_failover_last_http_status=None,
                                free_failover_outcome="pending" if free_failover["fallback_models"] else free_failover["reason"],
                                free_failover_catalog_sha256=free_failover.get("catalog_sha256"))
            routes = [free_failover["primary_model"], *free_failover["fallback_models"]]
            self.free_failover_attempt_models = [route for route in routes if not _model_is_cooled(route)]
            self.metrics["free_failover_cooldown_skipped_count"] = len(routes) - len(self.free_failover_attempt_models)
            if not self.free_failover_attempt_models:
                self.free_failover_exhausted = True
                self.metrics["free_failover_outcome"] = "all_routes_in_cooldown"

    def update(self):
        self.metrics["upstream_local_stream_close_error"] = self.failed
        if self.callback is not None:
            self.callback()

    async def finish(self):
        self.finished = True
        for resource in tuple(self.resources):
            try:
                await resource.aclose()
            except BaseException:
                self.failed = True
        self.metrics["upstream_local_stream_closed"] = (
            (self.metrics["upstream_dispatch_observed"] or self.complete_dispatch_observation)
            and not self.resources and not self.failed)
        self.update()


@contextmanager
def request_scope(*, activity_callback=None, complete_dispatch_observation=False, free_failover=None):
    # Only the host which installed our transport for the selected route may
    # attest this coverage. An unknown transport's missing dispatch is not proof.
    if type(complete_dispatch_observation) is not bool:
        raise ValueError("Dispatch observation coverage must be a boolean")
    if free_failover is not None:
        if (not isinstance(free_failover, dict)
                or type(free_failover.get("enabled")) is not bool
                or not isinstance(free_failover.get("primary_model"), str)
                or not isinstance(free_failover.get("fallback_models"), list)
                or len(free_failover["fallback_models"]) > 3
                or type(free_failover.get("eligible_count")) is not int
                or free_failover["eligible_count"] < 0
                or type(free_failover.get("attempt_limit")) is not int
                or free_failover["attempt_limit"] != 1 + len(free_failover["fallback_models"])
                or free_failover["enabled"] != bool(free_failover["fallback_models"])
                or free_failover["eligible_count"] < len(free_failover["fallback_models"])
                or not isinstance(free_failover.get("run_id"), str)):
            raise ValueError("Automatic free-model fallback plan is malformed")
        if __package__:
            from .model_policy import is_exact_free_model_id
        else:
            from model_policy import is_exact_free_model_id
        models = [free_failover["primary_model"], *free_failover["fallback_models"]]
        if (any(not is_exact_free_model_id(value) for value in models)
                or len(set(models)) != len(models)):
            raise ValueError("Automatic free-model fallback plan is not exact and unique")
        if __package__:
            from .model_policy import RUN_ID_RE
        else:
            from model_policy import RUN_ID_RE
        if not RUN_ID_RE.fullmatch(free_failover["run_id"]):
            raise ValueError("Automatic free-model fallback plan has an invalid run binding")
    state = _RequestState(activity_callback,
                          complete_dispatch_observation=complete_dispatch_observation,
                          free_failover=free_failover)
    token = _CURRENT.set(state)
    try:
        yield state.metrics
    finally:
        _CURRENT.reset(token)


async def finish_request():
    state = _CURRENT.get()
    if state is not None:
        await state.finish()


class _OwnedResponse(httpx2.AsyncByteStream):
    def __init__(self, transport, state, on_closed):
        self.transport, self.state = transport, state
        self.on_closed = on_closed
        self.stream = None
        self.closed = False
        self.dispatch_task = asyncio.current_task()
        self.dispatch_done = False
        self.lock = asyncio.Lock()
        state.resources.add(self)

    async def __aiter__(self):
        try:
            async for chunk in self.stream:
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self):
        if not self.dispatch_done:
            # Closing a pool while DNS/connect/headers are still pending does
            # not prove the request stopped. Cancel and join its dispatch task
            # before acknowledging closure or releasing ownership.
            task = self.dispatch_task
            if task is None or task is asyncio.current_task():
                self.state.failed = True
                return
            task.cancel()
            _, pending = await asyncio.wait((task,), timeout=CLOSE_TIMEOUT_SECONDS)
            if pending or not self.dispatch_done:
                self.state.failed = True
                return
        if self.closed:
            return
        try:
            with anyio.CancelScope(shield=True):
                async with asyncio.timeout(CLOSE_TIMEOUT_SECONDS):
                    async with self.lock:
                        if self.closed:
                            return
                        error = None
                        for resource in (self.stream, self.transport):
                            if resource is None:
                                continue
                            try:
                                await resource.aclose()
                            except BaseException as caught:
                                error = error or caught
                                if isinstance(caught, asyncio.CancelledError):
                                    break
                        if error is not None:
                            raise error
                        self.closed = True
                        self.state.resources.discard(self)
                        self.on_closed(self)
        except BaseException:
            self.state.failed = True
            raise


class _HttpTransport(httpx2.AsyncBaseTransport):
    """Let HTTPX select configured/environment proxies for each destination."""
    def __init__(self, proxy):
        self.client = httpx2.AsyncClient(proxy=proxy)

    async def handle_async_request(self, request):
        # The outer SDK HTTP client owns redirects; each hop gets its own
        # closeable client here, with standard HTTPX NO_PROXY handling.
        return await self.client.send(request, stream=True, follow_redirects=False)

    async def aclose(self):
        await self.client.aclose()


class ObservedTransport(httpx2.AsyncBaseTransport):
    def __init__(self, *, proxy=None, transport_factory=None):
        self.factory = transport_factory or (lambda: _HttpTransport(proxy))
        self.active = set()
        self.closed = False

    async def handle_async_request(self, request):
        if self.closed:
            raise RuntimeError("Observed transport is closed")
        state = _CURRENT.get() or _RequestState()
        if state.finished:
            raise RuntimeError("Observed request has finished")
        original_request = request
        payload = None
        policy = state.free_failover
        is_candidate_call = False
        if policy is not None and _openrouter_chat_request(request):
            if state.free_failover_exhausted:
                return _failover_stopped_response(original_request)
            if _run_is_cooled(policy["run_id"]):
                state.free_failover_exhausted = True
                state.metrics["free_failover_outcome"] = "run_cooldown"
                return _failover_stopped_response(original_request)
            try:
                raw = await _read_request_body(request)
                payload = json.loads(raw, object_pairs_hook=_unique_json_object,
                                     parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
                if not isinstance(payload, dict):
                    raise ValueError("request body is not an object")
                model_id = payload.get("model")
                allowed_models = {policy["primary_model"], *policy["fallback_models"]}
                if model_id in allowed_models:
                    provider = payload.get("provider")
                    if provider is not None and provider != FREE_PRICE_ROUTING:
                        raise ValueError("unexpected upstream provider override")
                    if state.free_failover_active_model is not None:
                        model_id = state.free_failover_active_model
                    elif model_id == policy["primary_model"] and not state.free_failover_consumed:
                        state.free_failover_consumed = True
                        is_candidate_call = True
                        if not state.free_failover_attempt_models:
                            state.free_failover_exhausted = True
                            state.metrics["free_failover_outcome"] = "all_routes_in_cooldown"
                            return _failover_stopped_response(original_request)
                        model_id = state.free_failover_attempt_models[0]
                    payload["model"] = model_id
                    payload["provider"] = FREE_PRICE_ROUTING
                    request = _rebuild_request(request, json.dumps(payload, separators=(",", ":"),
                                               allow_nan=False).encode())
                else:
                    # The configured OpenRouter provider must not silently
                    # dispatch a different model under the free-only policy.
                    raise ValueError("upstream model differs from the selected exact free route")
            except (ValueError, TypeError, UnicodeError, RecursionError):
                return httpx2.Response(400, json={"error": {"message": "Harness rejected an invalid free-model request"}}, request=original_request)

        models = (state.free_failover_attempt_models
                  if is_candidate_call else [payload["model"]] if payload is not None else [None])
        attempt_models = models
        for index, model_id in enumerate(attempt_models):
            outgoing = request
            if model_id is not None and payload is not None and payload.get("model") != model_id:
                next_payload = {**payload, "model": model_id}
                outgoing = _rebuild_request(original_request, json.dumps(next_payload, separators=(",", ":"),
                                            allow_nan=False).encode())
            owned = _OwnedResponse(self.factory(), state, self.active.discard)
            self.active.add(owned)
            state.metrics["upstream_dispatch_observed"] = True
            if is_candidate_call:
                state.metrics["free_failover_attempt_count"] += 1
                state.metrics["free_failover_attempted_models"] = ",".join(
                    filter(None, (state.metrics["free_failover_attempted_models"], model_id)))
            try:
                # Admission can be sealed while FCC is waiting for its provider.
                state.update()
                response = await owned.transport.handle_async_request(outgoing)
                owned.stream = response.stream
                owned.dispatch_done = True
                if state.finished or self.closed:
                    await owned.aclose()
                    raise RuntimeError("Observed request finished during dispatch")
                status = getattr(response, "status_code", None)
                if is_candidate_call and status in TRANSIENT_OPENROUTER_STATUSES:
                    state.metrics["free_failover_last_http_status"] = status
                    _cool_model(model_id)
                    if index < len(attempt_models) - 1:
                        try:
                            await owned.aclose()
                        except BaseException:
                            state.metrics["free_failover_outcome"] = "stream_close_uncertain"
                            state.update()
                            state.free_failover_exhausted = True
                            _cool_run(policy["run_id"])
                            return _failover_stopped_response(outgoing)
                        if not owned.closed or state.failed or state.resources:
                            state.metrics["free_failover_outcome"] = "stream_close_uncertain"
                            state.update()
                            state.free_failover_exhausted = True
                            _cool_run(policy["run_id"])
                            return _failover_stopped_response(outgoing)
                        continue
                    state.metrics["free_failover_outcome"] = (
                        "primary_unavailable" if model_id == policy["primary_model"]
                        else "alternates_exhausted")
                    state.free_failover_exhausted = True
                    _cool_run(policy["run_id"])
                    try:
                        await owned.aclose()
                    except BaseException:
                        state.metrics["free_failover_outcome"] = "final_stream_close_uncertain"
                    if not owned.closed or state.failed or state.resources:
                        state.metrics["free_failover_outcome"] = "final_stream_close_uncertain"
                    state.update()
                    return _failover_stopped_response(outgoing)
                elif is_candidate_call:
                    if status is not None and status < 400:
                        state.metrics["free_failover_outcome"] = (
                            "primary_success" if model_id == policy["primary_model"] else "alternate_success")
                        state.free_failover_active_model = model_id
                        state.metrics["free_failover_selected_model"] = model_id
                    else:
                        state.metrics["free_failover_outcome"] = "non_retryable_http_error"
                        state.free_failover_active_model = model_id
                        state.metrics["free_failover_selected_model"] = model_id
                if response.is_closed:
                    await owned.aclose()
                else:
                    response.stream = owned
                return response
            except asyncio.CancelledError:
                # Cancellation is a control signal, never an availability error.
                # Close this request's owned pool, but do not start another model.
                owned.dispatch_done = True
                try:
                    await owned.aclose()
                except BaseException:
                    pass
                if is_candidate_call:
                    state.free_failover_exhausted = True
                    state.metrics["free_failover_outcome"] = "cancelled_during_dispatch"
                    try:
                        state.update()
                    except BaseException:
                        pass
                raise
            except (KeyboardInterrupt, SystemExit):
                owned.dispatch_done = True
                try:
                    await owned.aclose()
                except BaseException:
                    pass
                raise
            except BaseException as error:
                owned.dispatch_done = True
                try:
                    await owned.aclose()
                except BaseException:
                    pass
                if (is_candidate_call and _retryable_connect_error(error)
                        and index < len(attempt_models) - 1 and owned.closed
                        and not state.failed and not state.finished):
                    _cool_model(model_id)
                    state.metrics["free_failover_outcome"] = "retrying_after_connect_error"
                    state.update()
                    continue
                if is_candidate_call:
                    if _retryable_connect_error(error):
                        _cool_model(model_id)
                    state.metrics["free_failover_outcome"] = (
                        "connect_failure_exhausted" if _retryable_connect_error(error) and index == len(attempt_models) - 1
                        else "stopped_after_dispatch_error")
                    state.free_failover_exhausted = True
                    _cool_run(policy["run_id"])
                    state.update()
                    return _failover_stopped_response(outgoing)
                raise
            finally:
                owned.dispatch_task = None
        raise RuntimeError("Automatic free-model failover ended without a response")

    async def aclose(self):
        self.closed = True
        error = None
        for resource in tuple(self.active):
            try:
                await resource.aclose()
            except BaseException as caught:
                error = error or caught
        if error is not None:
            raise error


def openrouter_loader():
    from openai import AsyncOpenAI, DefaultAsyncHttpx2Client
    from free_claude_code.providers.openai_chat import OpenAIChatProvider
    from free_claude_code.providers.open_router.client import OpenRouterProvider, OpenRouterChatBehavior, _PROFILE
    from free_claude_code.core.failures import ExecutionFailure, FailureKind

    class ObservedOpenRouter(OpenRouterProvider):
        def __init__(self, config, admission, history_cache=None):
            timeout = httpx2.Timeout(config.http_read_timeout, connect=config.http_connect_timeout,
                                    read=config.http_read_timeout, write=config.http_write_timeout)
            client = AsyncOpenAI(api_key=config.api_key, base_url=_PROFILE.base_url(config.base_url).rstrip("/"),
                                 max_retries=0, timeout=timeout,
                                 http_client=DefaultAsyncHttpx2Client(transport=ObservedTransport(proxy=config.proxy), timeout=timeout))
            OpenAIChatProvider.__init__(self, config, behavior=HarnessFreeRouteBehavior(_PROFILE),
                                        admission=admission, client=client, history_cache=history_cache)

        async def cleanup(self):
            await self._client.close()

    class HarnessFreeRouteBehavior(OpenRouterChatBehavior):
        def failure_override(self, error):
            response = getattr(error, "response", None)
            headers = getattr(response, "headers", None)
            if headers is not None and headers.get("x-harness-free-failover") == "stopped":
                return ExecutionFailure(FailureKind.UPSTREAM, 503,
                                        "The harness exhausted its bounded exact free-model routes. "
                                        "Check the retained model-routing observation before retrying.",
                                        False)
            return super().failure_override(error)

    return lambda config, settings, admission, history_cache=None: ObservedOpenRouter(config, admission, history_cache)


async def create_provider(provider_id, settings, registry, api_key_number=1, history_cache=None):
    from free_claude_code.providers.runtime.runtime import create_provider as original
    return await original(provider_id, settings, registry, api_key_number, history_cache,
                          provider_loaders={"open_router": openrouter_loader})

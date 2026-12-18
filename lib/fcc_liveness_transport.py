"""Request-owned OpenRouter transports with explicit local closure receipts.

The SDK and FCC keep their ordinary conversion, admission and retry policies.
Each physical HTTP request owns its pool so cancellation before headers can
close that request without touching another caller's connection.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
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
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
FAILOVER_COOLDOWN_SECONDS = 30
# Hard cap for one logical call across providers and credentials. The route
# list is built before dispatch, so a call can never fan out without bound.
MAX_PROVIDER_FAILOVER_ATTEMPTS = 8
PROVIDER_COOLDOWN_DEFAULT_SECONDS = 60
PROVIDER_COOLDOWN_MAX_SECONDS = 24 * 3600
PROVIDER_COOLDOWN_MIN_SECONDS = 30
_COOLDOWN_LOCK = threading.Lock()
_MODEL_COOLDOWNS: dict[str, float] = {}
_RUN_COOLDOWNS: dict[str, float] = {}
# Provider-credential limit deadlines (quota reset, Retry-After). Keyed by a
# one-way fingerprint; raw credentials are never stored or logged.
_PROVIDER_COOLDOWNS: dict[str, float] = {}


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


def _request_api_key(request):
    value = request.headers.get("authorization")
    if not isinstance(value, str):
        return ""
    scheme, _, credential = value.partition(" ")
    return credential.strip() if scheme.lower() == "bearer" else ""


def _openrouter_keys():
    """Ordered unique OpenRouter credentials from the process environment.

    FCC accepts a single key or a JSON array in OPENROUTER_API_KEY; accept the
    same shape here plus an optional secondary variable.
    """
    raw = os.environ.get("OPENROUTER_API_KEY", "")
    keys = []
    text = raw.strip()
    if text.startswith("["):
        try:
            entries = json.loads(text)
        except ValueError:
            entries = []
        if isinstance(entries, list):
            keys.extend(item.strip() for item in entries if isinstance(item, str) and item.strip())
    elif text:
        keys.append(text)
    for name in ("OPENROUTER_API_KEY_SECONDARY", "OPENROUTER_API_KEY_2"):
        value = os.environ.get(name, "").strip()
        if value:
            keys.append(value)
    ordered = []
    for key in keys:
        if key not in ordered:
            ordered.append(key)
    return ordered


def _nvidia_nim_key():
    return os.environ.get("NVIDIA_NIM_API_KEY", "").strip()


def _key_fingerprint(provider, key):
    if not key:
        return None
    digest = hashlib.sha256((provider + "\0" + key).encode()).hexdigest()[:20]
    return provider + ":" + digest


def _provider_cooled(key_id):
    return bool(key_id) and _is_cooled(_PROVIDER_COOLDOWNS, key_id)


def _cool_provider(key_id, seconds):
    if not key_id or not isinstance(seconds, (int, float)) or seconds <= 0:
        return
    now = time.monotonic()
    deadline = now + max(PROVIDER_COOLDOWN_MIN_SECONDS,
                         min(float(seconds), PROVIDER_COOLDOWN_MAX_SECONDS))
    with _COOLDOWN_LOCK:
        _prune_cooldowns(_PROVIDER_COOLDOWNS, now)
        if len(_PROVIDER_COOLDOWNS) >= 2048:
            _PROVIDER_COOLDOWNS.pop(next(iter(_PROVIDER_COOLDOWNS)))
        _PROVIDER_COOLDOWNS[key_id] = max(_PROVIDER_COOLDOWNS.get(key_id, 0), deadline)


def _provider_limit_cooldown(response, *, default=None):
    """Return a credential cooldown in seconds when a 429 reports a quota limit."""
    if getattr(response, "status_code", None) != 429:
        return None
    headers = getattr(response, "headers", None)
    if headers is None:
        return default
    remaining = headers.get("x-ratelimit-remaining")
    reset = headers.get("x-ratelimit-reset")
    retry_after = headers.get("retry-after")
    quota_reported = isinstance(remaining, str) and remaining.strip() == "0"
    delay = None
    if isinstance(reset, str) and reset.strip():
        try:
            stamp = float(reset)
            if stamp > 1e11:
                stamp /= 1000.0
            delay = stamp - time.time()
        except ValueError:
            delay = None
    if delay is None and isinstance(retry_after, str) and retry_after.strip():
        try:
            delay = float(retry_after)
        except ValueError:
            delay = None
    if delay is None:
        if default is None and not quota_reported:
            return None
        delay = default if default is not None else PROVIDER_COOLDOWN_DEFAULT_SECONDS
    return max(PROVIDER_COOLDOWN_MIN_SECONDS, min(float(delay), PROVIDER_COOLDOWN_MAX_SECONDS))


def _rebuild_request(request, raw, *, url=None, authorization=None):
    headers = [(key, value) for key, value in request.headers.multi_items()
               if key.lower() not in {"content-length", "transfer-encoding", "cookie", "host"}
               and (authorization is None or key.lower() != "authorization")]
    if authorization is not None:
        headers.append(("authorization", authorization))
    return httpx2.Request(request.method, url or request.url, headers=headers, content=raw,
                          extensions=request.extensions)


def _attempt_request(original_request, payload, attempt):
    data = dict(payload)
    data["model"] = attempt["model"]
    if attempt["provider"] == "nvidia_nim":
        data.pop("provider", None)
    else:
        data["provider"] = FREE_PRICE_ROUTING
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    authorization = "Bearer " + attempt["key"] if attempt.get("key") else None
    return _rebuild_request(original_request, raw, url=httpx2.URL(attempt["url"]),
                            authorization=authorization)


def _nvidia_nim_models_for(policy, payload):
    from model_policy import NVIDIA_NIM_FREE_ROUTE_MAP, NVIDIA_NIM_MODEL_ORDER
    ordered = []
    for requested in (policy.get("primary_model"), payload.get("model")):
        mapped = NVIDIA_NIM_FREE_ROUTE_MAP.get(requested)
        if mapped and mapped not in ordered:
            ordered.append(mapped)
    for model_id in NVIDIA_NIM_MODEL_ORDER:
        if model_id not in ordered:
            ordered.append(model_id)
    return ordered[:3]


def _candidate_attempts(policy, state, request, payload):
    """Build the bounded ordered route list for the first call of one run."""
    from model_policy import NVIDIA_NIM_CHAT_URL
    original_key = _request_api_key(request)
    keys = [key for key in ([original_key] + [key for key in _openrouter_keys() if key != original_key]) if key]
    if not keys:
        keys = [""]
    or_models = list(state.free_failover_attempt_models)
    if not or_models:
        return []
    attempts = []
    seen = set()
    for index, key in enumerate(keys):
        key_id = _key_fingerprint("open_router", key)
        if _provider_cooled(key_id):
            continue
        # A second credential is tried with the primary route first; other
        # credentials are only used when the primary key hit a provider limit.
        candidates = or_models if index == 0 else ([policy["primary_model"]] if policy["primary_model"] in or_models else or_models[:1])
        for model_id in candidates:
            signature = ("open_router", model_id, key_id)
            if signature in seen:
                continue
            seen.add(signature)
            attempts.append({"provider": "open_router", "url": OPENROUTER_CHAT_URL,
                             "model": model_id, "key": key, "key_id": key_id,
                             "key_ordinal": index + 1, "multi_key": len(keys) > 1})
    nim_key = _nvidia_nim_key()
    if nim_key:
        nim_id = _key_fingerprint("nvidia_nim", nim_key)
        if not _provider_cooled(nim_id):
            for model_id in _nvidia_nim_models_for(policy, payload):
                if _model_is_cooled("nvidia_nim/" + model_id):
                    continue
                signature = ("nvidia_nim", model_id, nim_id)
                if signature in seen:
                    continue
                seen.add(signature)
                attempts.append({"provider": "nvidia_nim", "url": NVIDIA_NIM_CHAT_URL,
                                 "model": model_id, "key": nim_key, "key_id": nim_id})
    return attempts[:MAX_PROVIDER_FAILOVER_ATTEMPTS]


def _attempt_label(attempt):
    if attempt["provider"] == "nvidia_nim":
        return "nvidia_nim/" + attempt["model"]
    ordinal = attempt.get("key_ordinal", 1)
    if attempt.get("multi_key") and ordinal > 1:
        return f"{attempt['model']}@key{ordinal}"
    return attempt["model"]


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
        self.free_failover_active_route = None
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
                                free_failover_selected_model=None,
                                free_failover_selected_provider=None,
                                free_failover_last_http_status=None,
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
        attempts = [None]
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
                if model_id not in allowed_models:
                    # The configured OpenRouter provider must not silently
                    # dispatch a different model under the free-only policy.
                    raise ValueError("upstream model differs from the selected exact free route")
                provider = payload.get("provider")
                if provider is not None and provider != FREE_PRICE_ROUTING:
                    raise ValueError("unexpected upstream provider override")
            except (ValueError, TypeError, UnicodeError, RecursionError):
                return httpx2.Response(400, json={"error": {"message": "Harness rejected an invalid free-model request"}}, request=original_request)
            if state.free_failover_active_route is not None:
                attempts = [state.free_failover_active_route]
            elif model_id == policy["primary_model"] and not state.free_failover_consumed:
                state.free_failover_consumed = True
                is_candidate_call = True
                attempts = _candidate_attempts(policy, state, request, payload)
                if not attempts:
                    state.free_failover_exhausted = True
                    state.metrics["free_failover_outcome"] = "all_routes_in_cooldown"
                    return _failover_stopped_response(original_request)
            else:
                key = _request_api_key(request)
                attempts = [{"provider": "open_router", "url": OPENROUTER_CHAT_URL,
                             "model": model_id, "key": key,
                             "key_id": _key_fingerprint("open_router", key)}]

        last_attempt = None
        last_was_provider_limit = False
        nim_attempted = False
        for index, attempt in enumerate(attempts):
            if attempt is not None and _provider_cooled(attempt.get("key_id")):
                continue
            if attempt is None:
                outgoing = request
                model_id = None
                if is_candidate_call:
                    raise RuntimeError("Automatic free-model failover ended without a route")
            else:
                try:
                    outgoing = _attempt_request(original_request, payload, attempt)
                except (ValueError, TypeError, UnicodeError, RecursionError):
                    if is_candidate_call:
                        state.metrics["free_failover_outcome"] = "stopped_after_dispatch_error"
                        state.free_failover_exhausted = True
                        state.update()
                        return _failover_stopped_response(original_request)
                    raise
                model_id = attempt["model"]
                if attempt["provider"] == "nvidia_nim":
                    nim_attempted = True
            owned = _OwnedResponse(self.factory(), state, self.active.discard)
            self.active.add(owned)
            state.metrics["upstream_dispatch_observed"] = True
            if is_candidate_call:
                state.metrics["free_failover_attempt_count"] += 1
                state.metrics["free_failover_attempted_models"] = ",".join(
                    filter(None, (state.metrics["free_failover_attempted_models"], _attempt_label(attempt))))

            def has_usable_next():
                return any(item is None or not _provider_cooled(item.get("key_id"))
                           for item in attempts[index + 1:])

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
                    last_attempt = attempt
                    last_was_provider_limit = False
                    if attempt["provider"] == "open_router":
                        limit = _provider_limit_cooldown(response)
                        if limit is not None and attempt.get("key_id"):
                            # Provider quota/key limit: stop trying models on this
                            # credential and move to the next key or provider.
                            _cool_provider(attempt["key_id"], limit)
                            last_was_provider_limit = True
                            state.metrics["free_failover_outcome"] = "provider_limit_detected"
                        else:
                            _cool_model(model_id)
                    else:
                        limit = _provider_limit_cooldown(
                            response, default=PROVIDER_COOLDOWN_DEFAULT_SECONDS)
                        if limit is not None and attempt.get("key_id"):
                            _cool_provider(attempt["key_id"], limit)
                            last_was_provider_limit = True
                            state.metrics["free_failover_outcome"] = "provider_limit_detected"
                        _cool_model("nvidia_nim/" + model_id)
                    if has_usable_next():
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
                    if last_was_provider_limit:
                        outcome = "provider_limit_exhausted"
                    elif nim_attempted:
                        outcome = "provider_failover_exhausted"
                    else:
                        outcome = ("primary_unavailable" if model_id == policy["primary_model"]
                                   else "alternates_exhausted")
                    state.metrics["free_failover_outcome"] = outcome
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
                    label = _attempt_label(attempt)
                    state.metrics["free_failover_selected_provider"] = attempt["provider"]
                    state.metrics["free_failover_selected_model"] = label
                    if status is not None and status < 400:
                        if attempt["provider"] == "nvidia_nim":
                            state.metrics["free_failover_outcome"] = "provider_failover_success"
                        elif attempt["key"] and attempt["key"] != _request_api_key(original_request):
                            state.metrics["free_failover_outcome"] = "alternate_key_success"
                        else:
                            state.metrics["free_failover_outcome"] = (
                                "primary_success" if model_id == policy["primary_model"] else "alternate_success")
                        state.free_failover_active_model = label
                        state.free_failover_active_route = dict(attempt)
                    else:
                        state.metrics["free_failover_outcome"] = "non_retryable_http_error"
                        state.free_failover_active_model = label
                        state.free_failover_active_route = dict(attempt)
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
                        and attempt is not None and has_usable_next() and owned.closed
                        and not state.failed and not state.finished):
                    _cool_model(model_id)
                    state.metrics["free_failover_outcome"] = "retrying_after_connect_error"
                    state.update()
                    continue
                if is_candidate_call:
                    if attempt is not None and _retryable_connect_error(error):
                        _cool_model(model_id)
                    state.metrics["free_failover_outcome"] = (
                        "connect_failure_exhausted" if _retryable_connect_error(error) and attempt is not None and not has_usable_next()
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
            transport = ObservedTransport(proxy=config.proxy)
            timeout = httpx2.Timeout(config.http_read_timeout, connect=config.http_connect_timeout,
                                    read=config.http_read_timeout, write=config.http_write_timeout)
            client = AsyncOpenAI(api_key=config.api_key, base_url=config.base_url.rstrip("/"),
                                 max_retries=0, timeout=timeout,
                                 http_client=DefaultAsyncHttpx2Client(transport=transport, timeout=timeout))
            OpenAIChatProvider.__init__(self, config, behavior=HarnessFreeRouteBehavior(_PROFILE),
                                        admission=admission, client=client, history_cache=history_cache,
                                        endpoint_transport=transport)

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

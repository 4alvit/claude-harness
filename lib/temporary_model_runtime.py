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

_CURRENT = ContextVar("temporary_model_request", default=None)
BASE_URLS = {"ollama_cloud": "https://ollama.com/v1", "open_router": "https://openrouter.ai/api/v1"}
MAX_REQUEST_BYTES = 24 * 1024 * 1024
CLOSE_TIMEOUT_SECONDS = 3
OPENROUTER_ROUTING = {"allow_fallbacks": False, "require_parameters": True,
                      "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0}}


@contextmanager
def request_scope(selection, *, activity_callback=None):
    current = {"binding": selection["temporary_runtime"], "metrics": {
        "temporary_attempt_count": 0, "temporary_dispatch_observed": False,
        "temporary_http_status": None, "temporary_transport_status": "not_dispatched",
        "temporary_lease_id": selection["temporary_runtime"]["lease_id"],
        "temporary_local_stream_closed": False, "temporary_local_stream_close_error": False},
        "activity_callback": activity_callback}
    effort = policy.requested_reasoning_effort(current["binding"])
    if effort is not None:
        current["metrics"].update(temporary_reasoning_policy_version=1,
                                  temporary_requested_reasoning_effort=effort,
                                  temporary_wire_reasoning_effort=None)
    token = _CURRENT.set(current)
    try:
        yield current["metrics"]
    finally:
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


def enforce_reasoning_policy(value, route):
    """Use one unambiguous wire control; never alter conversation history."""
    effort = policy.requested_reasoning_effort(route)
    if effort is None:
        return value
    if any(key in value for key in ("reasoning", "thinking", "think")):
        raise policy.TemporaryModelError("Ambiguous temporary-model reasoning controls")
    return {**value, "reasoning_effort": effort}


class _ExpiringStream(httpx2.AsyncByteStream):
    def __init__(self, stream, binding, *, metrics=None, activity_callback=None,
                 owned_transport=None, on_closed=None):
        self.stream, self.binding = stream, binding
        self.owned_transport, self.on_closed = owned_transport, on_closed
        self.metrics = metrics if metrics is not None else {}
        self.activity_callback = activity_callback
        self._close_finished = self._close_failed = False
        self._close_lock = asyncio.Lock()

    async def __aiter__(self):
        iterator = self.stream.__aiter__()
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
                    break
                policy.verify_binding(self.binding)
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self):
        if self._close_finished:
            return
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
    def __init__(self, lease, *, transport=None, transport_factory=None):
        if transport is not None and transport_factory is not None:
            raise ValueError("Choose a borrowed transport or an owned transport factory")
        self.lease = lease
        self.transport = transport
        # Temporary routes trade cross-request TLS/pool reuse for explicit
        # ownership even when cancellation happens before response headers.
        self._transport_factory = transport_factory or (lambda: httpx2.AsyncHTTPTransport(trust_env=False, retries=0))
        self._active = set()
        self._closed = False

    async def handle_async_request(self, request):
        current = _CURRENT.get()
        if self._closed or current is None or current["binding"]["lease_id"] != self.lease["lease_id"]:
            return _failure()
        metrics = current["metrics"]
        if metrics["temporary_attempt_count"]:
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
                return _failure()
            raise
        resources.stream = response.stream
        metrics["temporary_http_status"] = response.status_code
        if not 200 <= response.status_code < 300:
            metrics["temporary_transport_status"] = "http_error"
            await resources.aclose()
            return _failure()
        metrics["temporary_transport_status"] = "response_headers"
        if response.is_closed:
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
        options = {"admission": current_registry.get(provider_id),
                   "endpoint_transport": TemporaryTransport(lease)}
        if lease["provider"] == "open_router":
            from free_claude_code.providers.open_router.client import OpenRouterChatBehavior, _PROFILE
            options["behavior"] = OpenRouterChatBehavior(_PROFILE)
        else:
            options["profile"] = OPENAI_CHAT_PROFILES["ollama_cloud"]
        return TemporaryProvider(config, lease=lease, **options)

    return ProviderRuntime(settings, registry, provider_constructor=constructor)

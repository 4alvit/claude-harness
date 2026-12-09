"""Optional fixed-route FCC transport to a configured loopback OmniRoute server.

The gateway remains a separate operator-owned service. This adapter never reads
FCC's saved credentials, switches routes, installs a gateway, or retries network
dispatch. Its evidence proves a request reached a local transport, not that an
upstream provider received it or used the model reported by the gateway.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import time

import httpx2

import gateway_policy as policy
from routing_observation import retry_after_seconds

MAX_REQUEST_BYTES = 24 * 1024 * 1024
_CURRENT = ContextVar("harness_gateway_request", default=None)


@contextmanager
def request_scope(selection):
    """Keep transport attempt evidence owned by one admitted ASGI request."""
    current = {"binding": selection["gateway_runtime"], "metrics": {
        "gateway_attempt_count": 0, "gateway_dispatch_observed": False,
        "gateway_http_status": None, "gateway_retry_after_seconds": None,
        "gateway_retry_after_observed_at": None, "gateway_route_metadata": "unobserved",
        "gateway_retry_blocked": False, "gateway_transport_status": "not_dispatched",
    }}
    token = _CURRENT.set(current)
    try:
        yield current["metrics"]
    finally:
        _CURRENT.reset(token)


def gateway_settings(config, *, port=18084):
    """Construct a credential-free FCC snapshot with exactly one custom provider."""
    from free_claude_code.config.settings import Settings
    from fcc_vision_server import harness_settings
    # Revalidate the complete public snapshot before admitting it as settings.
    if policy.config_fingerprint(config) != config["config_sha256"]:
        raise policy.GatewayPolicyError("Gateway settings fingerprint disagrees")
    model = policy.CUSTOM_PROVIDER_ID + "/" + next(iter(config["routes"].values()))
    settings = Settings.model_validate({
        "MODEL": model, "HOST": "127.0.0.1", "PORT": port, "FCC_OPEN_BROWSER": False,
        "PROXY_AUTH_ENABLED": True, "ANTHROPIC_AUTH_TOKEN": "freecc",
        "REASONING_POLICY": "client", "MESSAGING_PLATFORM": "none",
        "VOICE_NOTE_ENABLED": False,
        "FCC_CUSTOM_PROVIDERS": [{"provider_id": policy.CUSTOM_PROVIDER_ID,
            "display_name": "Harness OmniRoute", "base_url": config["base_url"],
            "api_format": "openai_chat", "reasoning_format": "provider_default",
            "reasoning_history_format": "disabled", "model_ids": list(config["routes"].values())}],
    })
    return harness_settings(settings, model)


def preview_request(payload, selection):
    """Project the same request policy and field stripping as FCC CustomProvider."""
    from free_claude_code.core.anthropic import MessagesRequest, ReasoningReplayMode
    from free_claude_code.core.reasoning import DEFAULT_REASONING_POLICY
    from free_claude_code.providers.openai_chat import NO_REASONING, OpenAIChatProfile, OpenAIChatRequestPolicy
    from free_claude_code.providers.openai_chat.behavior import OpenAIChatBehavior
    request = MessagesRequest.model_validate(payload)
    request = request.model_copy(update={"model": selection["gateway_runtime"]["model"], "thinking": None,
        "output_config": {key: value for key, value in (request.output_config or {}).items() if key != "effort"}})
    # FCC 6.19+ removed the "disabled" replay mode; for openai_chat it coerces
    # reasoning_history_format "disabled" to reasoning_content (see
    # config/custom_providers.py), so mirror that coercion here.
    profile = OpenAIChatProfile(OpenAIChatRequestPolicy(policy.CUSTOM_PROVIDER_ID, ReasoningReplayMode.REASONING_CONTENT),
                               NO_REASONING, reasoning_delta_fallback_field="reasoning")
    return OpenAIChatBehavior(profile).build_messages_body(request, reasoning=DEFAULT_REASONING_POLICY)


def _failure(message):
    # FCC's admission layer otherwise sleeps/retries on 429/5xx (including
    # Retry-After). Preserve those facts in request metrics, not a retryable
    # SDK response. This route permits exactly one outbound attempt.
    return httpx2.Response(400,
                          json={"error": {"type": "invalid_request_error", "message": message}})


def _one_header(response, name):
    values = response.headers.get_list(name)
    return values[0] if len(values) == 1 else None


def _request_json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate request field")
            value[key] = item
        return value
    def constant(_value):
        raise ValueError("Nonfinite request value")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)


class GatewayTransport(httpx2.AsyncBaseTransport):
    def __init__(self, config, *, transport=None):
        self.config = config
        self.transport = transport if transport is not None else httpx2.AsyncHTTPTransport(trust_env=False, retries=0)

    async def handle_async_request(self, request):
        current = _CURRENT.get()
        if current is None:
            return _failure("Gateway request lacks an admitted harness scope")
        metrics, binding = current["metrics"], current["binding"]
        if metrics["gateway_attempt_count"]:
            metrics.update(gateway_retry_blocked=True, gateway_transport_status="retry_blocked")
            return _failure("Gateway retry blocked; inspect the original request evidence")
        try:
            policy.verify_binding(binding)
            if binding["config_sha256"] != self.config["config_sha256"]:
                raise policy.GatewayPolicyError("Gateway configuration changed; restart its proxy")
            if request.method != "POST" or str(request.url) != self.config["base_url"] + "/chat/completions":
                raise policy.GatewayPolicyError("Gateway transport rejected an unexpected endpoint")
            raw = bytearray()
            async for chunk in request.stream:
                if len(raw) + len(chunk) > MAX_REQUEST_BYTES:
                    raise policy.GatewayPolicyError("Gateway request exceeds its size limit")
                raw.extend(chunk)
            value = _request_json(raw)
            if (not isinstance(value, dict) or value.get("model") != binding["model"]
                    or any(key in value for key in ("models", "provider", "plugins", "route", "transforms", "extra_body"))):
                raise policy.GatewayPolicyError("Gateway transport rejected a changed or extended route")
            credential = policy.resolve_credential(config_path=binding["config_path"],
                                                    expected_fingerprint=self.config["config_sha256"])
        except (ValueError, UnicodeError, RecursionError):
            metrics["gateway_transport_status"] = "request_rejected"
            return _failure("Gateway request or configuration failed validation")
        # Replace rather than merge ambient SDK headers. The credential exists
        # only in the owned outgoing request, never in settings or audit records.
        outgoing = httpx2.Request("POST", self.config["base_url"] + "/chat/completions", content=bytes(raw),
            headers={"authorization": "Bearer " + credential, "content-type": "application/json",
                     "accept": "text/event-stream", "x-omniroute-connection": binding["connection_id"]},
            extensions=request.extensions)
        del credential, value
        raw.clear()
        metrics.update(gateway_attempt_count=1, gateway_dispatch_observed=True, gateway_transport_status="dispatched")
        try:
            response = await self.transport.handle_async_request(outgoing)
        except httpx2.HTTPError:
            metrics["gateway_transport_status"] = "network_error"
            return _failure("Gateway connection failed; inspect request evidence before retrying")
        metrics["gateway_http_status"] = response.status_code
        observed_at = time.time()
        delay = retry_after_seconds(response.headers.raw, now=observed_at)
        metrics.update(gateway_retry_after_seconds=delay,
                       gateway_retry_after_observed_at=observed_at if delay is not None else None)
        if not 200 <= response.status_code < 300:
            metrics["gateway_transport_status"] = "http_error"
            await response.aclose()
            # Redirects are terminal and never followed; do not forward their
            # target or arbitrary gateway error text into reports or SDK logs.
            return _failure("Gateway returned an unsuccessful HTTP response; inspect gateway health evidence")
        provider = _one_header(response, "x-omniroute-provider")
        model = _one_header(response, "x-omniroute-model")
        if provider != "openrouter" or model not in {binding["catalog_id"], "openrouter/" + binding["catalog_id"]}:
            metrics.update(gateway_route_metadata="missing_or_mismatch", gateway_transport_status="route_rejected")
            await response.aclose()
            return _failure("Gateway response route metadata is absent or mismatched")
        metrics.update(gateway_route_metadata="matched", gateway_transport_status="response_headers",
                       gateway_metadata_status="accepted", gateway_metadata_provenance="trusted_gateway_report",
                       gateway_reported_provider="openrouter", gateway_reported_model=binding["catalog_id"])
        return response

    async def aclose(self):
        await self.transport.aclose()


def runtime_factory(config):
    """Inject the owned transport through FCC's public provider constructor API."""
    from free_claude_code.providers.custom import CustomProvider
    from free_claude_code.providers.runtime.config import build_custom_provider_config
    from free_claude_code.providers.runtime.runtime import ProviderRuntime

    async def constructor(provider_id, settings, registry, api_key_number, history_cache=None):
        if provider_id != policy.CUSTOM_PROVIDER_ID or api_key_number != 1:
            raise policy.GatewayPolicyError("Gateway runtime allows only its one configured provider")
        definition = settings.custom_provider(provider_id)
        provider_config = build_custom_provider_config(definition, settings)
        return CustomProvider(provider_config, definition=definition, admission=registry.get(provider_id),
                              openai_transport=GatewayTransport(config))

    def factory(settings, registry, history_cache=None):
        return ProviderRuntime(settings, registry, history_cache, provider_constructor=constructor)
    return factory

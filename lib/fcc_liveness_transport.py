"""Request-owned OpenRouter transports with explicit local closure receipts.

The SDK and FCC keep their ordinary conversion, admission and retry policies.
Each physical HTTP request owns its pool so cancellation before headers can
close that request without touching another caller's connection.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar

import anyio
import httpx2

_CURRENT = ContextVar("fcc_observed_request", default=None)
CLOSE_TIMEOUT_SECONDS = 3


class _RequestState:
    def __init__(self, callback=None, *, complete_dispatch_observation=False):
        self.callback = callback
        self.complete_dispatch_observation = complete_dispatch_observation
        self.resources = set()
        self.finished = False
        self.failed = False
        self.metrics = {"upstream_dispatch_observed": False,
                        "upstream_local_stream_closed": False,
                        "upstream_local_stream_close_error": False}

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
def request_scope(*, activity_callback=None, complete_dispatch_observation=False):
    # Only the host which installed our transport for the selected route may
    # attest this coverage. An unknown transport's missing dispatch is not proof.
    if type(complete_dispatch_observation) is not bool:
        raise ValueError("Dispatch observation coverage must be a boolean")
    state = _RequestState(activity_callback,
                          complete_dispatch_observation=complete_dispatch_observation)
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
        owned = _OwnedResponse(self.factory(), state, self.active.discard)
        self.active.add(owned)
        state.metrics["upstream_dispatch_observed"] = True
        try:
            # Admission can be sealed while FCC is waiting for its provider.
            # Persist before dispatch so that failure still blocks network IO.
            state.update()
            response = await owned.transport.handle_async_request(request)
            owned.stream = response.stream
            owned.dispatch_done = True
            if state.finished or self.closed:
                # A transport may suppress cancellation and return headers
                # after scope cleanup timed out. Close that late stream too.
                await owned.aclose()
                raise RuntimeError("Observed request finished during dispatch")
            if response.is_closed:
                await owned.aclose()
            else:
                response.stream = owned
            return response
        except BaseException:
            owned.dispatch_done = True
            try:
                await owned.aclose()
            except BaseException:
                pass
            raise
        finally:
            owned.dispatch_task = None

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

    class ObservedOpenRouter(OpenRouterProvider):
        def __init__(self, config, admission):
            timeout = httpx2.Timeout(config.http_read_timeout, connect=config.http_connect_timeout,
                                    read=config.http_read_timeout, write=config.http_write_timeout)
            client = AsyncOpenAI(api_key=config.api_key, base_url=_PROFILE.base_url(config.base_url).rstrip("/"),
                                 max_retries=0, timeout=timeout,
                                 http_client=DefaultAsyncHttpx2Client(transport=ObservedTransport(proxy=config.proxy), timeout=timeout))
            OpenAIChatProvider.__init__(self, config, behavior=OpenRouterChatBehavior(_PROFILE),
                                        admission=admission, client=client)

        async def cleanup(self):
            await self._client.close()

    return lambda config, settings, admission: ObservedOpenRouter(config, admission)


async def create_provider(provider_id, settings, registry, api_key_number=1):
    from free_claude_code.providers.runtime.runtime import create_provider as original
    return await original(provider_id, settings, registry, api_key_number,
                          provider_loaders={"open_router": openrouter_loader})

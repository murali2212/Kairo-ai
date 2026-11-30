"""The model hub: roles -> fallback chains, streaming with fallback, breakers,
accounting and prewarm. Implements ``kairo.assistant.interfaces.ModelHub``.

Event protocol of :meth:`ModelHub.stream`
----------------------------------------
Zero or more ``token`` (non-empty ``text``) and ``tool_call`` (``tool_call``
with the canonical dotted tool name and parsed ``arguments``) events, then
exactly one terminal event:

* ``done``: ``model`` is the ``provider:model`` that answered; ``usage`` holds
  ``input_tokens``, ``output_tokens``, ``tokens``, ``cost_usd`` (None when the
  price is unknown), ``ttft_ms`` and ``total_ms`` (both measured from the start
  of ``stream()``, so they include time spent on skipped models),
  ``finish_reason``, ``estimated`` (token counts were estimated) and
  ``fallbacks`` (why earlier models were skipped).
* ``error``: ``error`` explains why; nothing follows.

Fallback happens only while nothing has reached the caller: on connection
errors, timeouts, HTTP 5xx/429, a time-to-first-output over the role budget
(not enforced on the last model in the chain), auth/model-not-found errors, or
a stream that ends early. Once a token or tool call was emitted, a failure ends
the stream with ``error`` (no duplicate output). Invalid requests (HTTP
400/422) are reported without fallback.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Sequence

from kairo.assistant.contracts import Topic
from kairo.assistant.interfaces import ChatEvent, ChatMessage
from kairo.models.accounting import UsageLedger, UsageRecord
from kairo.models.breaker import CircuitBreaker
from kairo.models.catalog import (
    CHAT_ROLES,
    ModelRef,
    ProviderSpec,
    origin_of,
    parse_ref,
    resolve_provider,
)
from kairo.models.clock import Clock
from kairo.models.config import ModelConfig
from kairo.models.dialects.base import (
    OUTPUT_DELTAS,
    Backend,
    CallSpec,
    Finish,
    TextDelta,
    ToolCallDone,
    UsageDelta,
)
from kairo.models.errors import ModelError, StreamProtocolError, TTFTExceeded
from kairo.models.listing import KeyCheck, models_url
from kairo.models.listing import list_models as _list_models
from kairo.models.listing import validate_key as _validate_key
from kairo.models.pricing import cost_usd
from kairo.models.tools import ToolNameMap, normalize_tool
from kairo.models.transport import TRANSPORT_ERRORS, ClientPool
from kairo.models.vault import KeyVault

logger = logging.getLogger(__name__)

Publish = Callable[[str, Mapping[str, Any]], Awaitable[None] | None]


def estimate_tokens(messages: Sequence[ChatMessage]) -> int:
    """~4 characters per token, +4 per message, ~1000 per image."""
    chars = sum(len(m.content) for m in messages)
    images = sum(len(m.images) for m in messages)
    return max(1, chars // 4 + 4 * len(messages) + 1000 * images)


class Hub:
    """Streaming model hub with per-role fallback chains."""

    def __init__(
        self,
        *,
        config: ModelConfig,
        vault: KeyVault,
        backend: Backend,
        ledger: UsageLedger,
        clock: Clock | None = None,
        pool: ClientPool | None = None,
        publish: Publish | None = None,
        breaker_threshold: int = 3,
        breaker_cooldown: float = 30.0,
        fake: Any = None,
    ) -> None:
        self.config = config
        self.vault = vault
        self.backend = backend
        self.ledger = ledger
        self.clock = clock or Clock()
        self.pool = pool
        self.publish = publish
        self.fake = fake
        self._breakers: dict[str, CircuitBreaker] = {}
        self._breaker_kw = {
            "failure_threshold": breaker_threshold,
            "cooldown": breaker_cooldown,
        }
        self._state: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ roles
    def current(self) -> dict[str, list[str]]:
        return {role: list(chain) for role, chain in self.config.roles.items()}

    def set_chains(
        self, chains: Mapping[str, Sequence[str]], *, persist: bool = True
    ) -> None:
        """Replace the chains of the given roles (others unchanged)."""
        for role, chain in chains.items():
            for ref in chain:
                parse_ref(ref)
            self.config.roles[role] = list(chain)
        if persist:
            self.config.save()
        self._emit(Topic.MODEL_CHANGED.value, {"roles": self.current()})

    def provider(self, name: str) -> ProviderSpec | None:
        return resolve_provider(name, self.config.providers)

    def breaker(self, provider: str) -> CircuitBreaker:
        br = self._breakers.get(provider)
        if br is None:
            br = CircuitBreaker(self.clock, **self._breaker_kw)  # type: ignore[arg-type]
            self._breakers[provider] = br
        return br

    # ----------------------------------------------------------------- stream
    async def stream(
        self,
        role: str,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[Mapping[str, Any]] = (),
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> AsyncIterator[ChatEvent]:
        started = self.clock.now()
        chain = list(self.config.roles.get(role) or [])
        if not chain:
            yield ChatEvent("error", error=f"no models configured for role {role!r}")
            return
        try:
            norm_tools = [normalize_tool(t) for t in tools]
        except ValueError as exc:
            yield ChatEvent("error", error=f"invalid tool definition: {exc}")
            return
        names = ToolNameMap(t["name"] for t in norm_tools)
        needs_vision = any(m.images for m in messages)
        budget_ms = self.config.ttft_budget_ms.get(role)
        skipped: list[str] = []
        for attempt, raw in enumerate(chain):
            last = attempt == len(chain) - 1
            try:
                ref = parse_ref(raw)
            except ValueError:
                skipped.append(f"{raw}: malformed reference")
                continue
            spec, key, reason = self._check(ref, bool(norm_tools), needs_vision)
            if spec is None:
                skipped.append(f"{ref}: {reason}")
                continue
            breaker = self.breaker(spec.name)
            if not breaker.allow():
                skipped.append(f"{ref}: circuit open")
                continue
            call = CallSpec(
                provider=spec,
                model=ref.model,
                messages=messages,
                tools=norm_tools,
                names=names,
                max_tokens=max_tokens,
                temperature=temperature,
                key=key,
                state=self._state.setdefault(spec.name, {}),
                role=role,
            )
            t0 = self.clock.now()
            deadline = None if (last or not budget_ms) else t0 + budget_ms / 1000.0
            run = _Attempt()
            agen = self.backend.stream(call).__aiter__()
            error: ModelError | None = None
            try:
                while True:
                    timeout = None
                    if deadline is not None and run.first_output is None:
                        timeout = deadline - self.clock.now()
                    try:
                        delta = await self.clock.wait_for(agen.__anext__(), timeout)
                    except StopAsyncIteration:
                        break
                    except TimeoutError:
                        raise TTFTExceeded(
                            f"no output within {budget_ms:.0f} ms"
                        ) from None
                    now = self.clock.now()
                    if isinstance(delta, OUTPUT_DELTAS) and run.first_output is None:
                        run.first_output = now
                    if isinstance(delta, TextDelta):
                        if not delta.text:
                            continue
                        run.emitted = True
                        run.chars += len(delta.text)
                        yield ChatEvent("token", text=delta.text, model=str(ref))
                    elif isinstance(delta, ToolCallDone):
                        run.emitted = True
                        run.chars += len(str(delta.call.arguments)) + len(
                            delta.call.name
                        )
                        yield ChatEvent(
                            "tool_call", tool_call=delta.call, model=str(ref)
                        )
                    elif isinstance(delta, UsageDelta):
                        run.absorb(delta)
                    elif isinstance(delta, Finish):
                        run.finish = delta.reason
            except ModelError as exc:
                error = exc
            except TRANSPORT_ERRORS as exc:  # a backend that did not map it
                error = StreamProtocolError(f"{type(exc).__name__}")
            except (KeyError, ValueError, TypeError) as exc:  # malformed payloads
                error = StreamProtocolError(f"unexpected provider payload: {exc!r}")
            except (GeneratorExit, asyncio.CancelledError):
                breaker.release()  # caller stopped listening: no verdict
                raise
            finally:
                await _aclose(agen)
            end = self.clock.now()
            rec = self._record(role, ref, attempt, run, messages, t0, end, error)
            if error is None:
                breaker.record_success()
                self._spawn(self.ledger.aadd(rec))
                ttft = (
                    None
                    if run.first_output is None
                    else (run.first_output - started) * 1000.0
                )
                usage = {
                    "input_tokens": rec.input_tokens,
                    "output_tokens": rec.output_tokens,
                    "tokens": rec.input_tokens + rec.output_tokens,
                    "cost_usd": rec.cost_usd,
                    "ttft_ms": ttft,
                    "total_ms": (end - started) * 1000.0,
                    "finish_reason": run.finish or "stop",
                    "estimated": rec.estimated,
                    "fallbacks": list(skipped),
                }
                yield ChatEvent("done", model=str(ref), usage=usage)
                return
            if error.counts_for_breaker:
                breaker.record_failure(retry_after=error.retry_after)
            else:
                breaker.release()
            self._spawn(self.ledger.aadd(rec))
            logger.info("model %s failed (%s): %s", ref, error.kind, error)
            if run.emitted or not error.fallback:
                yield ChatEvent(
                    "error",
                    model=str(ref),
                    error=f"{ref}: {error}",
                    usage={
                        "input_tokens": rec.input_tokens,
                        "output_tokens": rec.output_tokens,
                        "total_ms": (end - started) * 1000.0,
                    },
                )
                return
            skipped.append(f"{ref}: {error}")
        yield ChatEvent(
            "error",
            error=f"no model could answer for role {role!r}: " + "; ".join(skipped),
            usage={"fallbacks": skipped},
        )

    def _check(
        self, ref: ModelRef, needs_tools: bool, needs_vision: bool
    ) -> tuple[ProviderSpec | None, str | None, str]:
        spec = self.provider(ref.provider)
        if spec is None:
            return None, None, "unknown provider"
        if needs_tools and not spec.tools:
            return None, None, "provider does not support tool calls"
        if needs_vision and not spec.supports_vision(ref.model):
            return None, None, "model does not accept images"
        secret = self.vault.get(spec.name) if spec.key_name else None
        if spec.needs_key and secret is None:
            return None, None, "no API key"
        return spec, (secret.reveal() if secret else None), ""

    def _record(
        self,
        role: str,
        ref: ModelRef,
        attempt: int,
        run: "_Attempt",
        messages: Sequence[ChatMessage],
        t0: float,
        end: float,
        error: ModelError | None,
    ) -> UsageRecord:
        estimated = run.input_tokens is None or run.output_tokens is None
        inp = (
            run.input_tokens
            if run.input_tokens is not None
            else estimate_tokens(messages)
        )
        out = (
            run.output_tokens if run.output_tokens is not None else (run.chars + 3) // 4
        )
        return UsageRecord(
            role=role,
            model=str(ref),
            provider=ref.provider,
            ok=error is None,
            input_tokens=int(inp),
            output_tokens=int(out),
            estimated=estimated,
            cost_usd=cost_usd(ref.provider, ref.model, int(inp), int(out)),
            ttft_ms=None
            if run.first_output is None
            else (run.first_output - t0) * 1000.0,
            total_ms=(end - t0) * 1000.0,
            attempt=attempt,
            finish_reason=run.finish,
            error="" if error is None else f"{error.kind}: {error}"[:300],
        )

    # ----------------------------------------------------------------- keys
    async def validate_key(self, provider: str, key: str) -> KeyCheck:
        spec = self.provider(provider)
        if spec is None:
            return KeyCheck(provider, False, None, f"unknown provider {provider!r}")
        if self.pool is None:  # fake hub: accept anything non-empty
            return KeyCheck(provider, bool(key.strip()), None, "fake validation")
        return await _validate_key(spec, key, self.pool.client(spec))

    async def set_key(
        self, provider: str, key: str, *, validate: bool = True
    ) -> dict[str, Any]:
        """Validate (when possible) and store a key. Raises ``ValueError`` when
        the provider definitely rejects it. The key is never logged or returned."""
        provider = provider.strip().lower()
        if self.provider(provider) is None:
            raise ValueError(f"unknown provider {provider!r}")
        key = key.strip()
        if not key:
            raise ValueError("empty API key")
        check = await self.validate_key(provider, key) if validate else None
        if check is not None and check.ok is False:
            raise ValueError(check.message)
        self.vault.set(provider, key)
        self.breaker(provider).record_success()
        self._emit(
            Topic.MODEL_CHANGED.value, {"roles": self.current(), "keys": provider}
        )
        return {
            "provider": provider,
            "stored": True,
            "validated": None if check is None else check.ok,
            "message": "" if check is None else check.message,
        }

    def remove_key(self, provider: str) -> bool:
        return self.vault.delete(provider.strip().lower())

    # -------------------------------------------------------------- listing
    async def list_models(self, provider: str) -> list[str]:
        spec = self.provider(provider)
        if spec is None:
            raise ValueError(f"unknown provider {provider!r}")
        if self.pool is None:
            return sorted(
                {
                    parse_ref(r).model
                    for c in self.config.roles.values()
                    for r in c
                    if r.startswith(f"{provider}:")
                }
            )
        secret = self.vault.get(spec.name)
        return await _list_models(
            spec, secret.reveal() if secret else None, self.pool.client(spec)
        )

    # -------------------------------------------------------------- prewarm
    async def prewarm(
        self,
        roles: Sequence[str] | None = None,
        *,
        load_local: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, dict[str, Any]]:
        """Open (HTTP/2 where available) connections to every provider used by
        *roles* with one cheap authenticated call, so the first real request
        skips DNS/TCP/TLS. With ``load_local``, ask Ollama to load its models."""
        refs: list[ModelRef] = []
        for role in roles or CHAT_ROLES:
            for raw in self.config.roles.get(role, []):
                try:
                    refs.append(parse_ref(raw))
                except ValueError:
                    continue
        providers = sorted({r.provider for r in refs})
        results: dict[str, dict[str, Any]] = {}

        async def warm(name: str) -> None:
            spec, key, reason = self._check(ModelRef(name, "-"), False, False)
            if spec is None:
                results[name] = {"ok": False, "reason": reason}
                return
            if self.pool is None:
                results[name] = {"ok": True, "reason": "fake"}
                return
            url = models_url(spec) or spec.base_url
            if not url:
                results[name] = {"ok": False, "reason": "no base URL"}
                return
            from kairo.models.dialects.headers import auth_headers

            t0 = self.clock.now()
            try:
                resp = await self.pool.client(spec).get(
                    url, headers=auth_headers(spec, key), timeout=timeout
                )
                results[name] = {
                    "ok": resp.status_code < 500,
                    "status": resp.status_code,
                    "ms": (self.clock.now() - t0) * 1000.0,
                }
            except TRANSPORT_ERRORS as exc:
                results[name] = {"ok": False, "reason": type(exc).__name__}

        await asyncio.gather(*(warm(p) for p in providers))
        if load_local and self.pool is not None:
            spec = self.provider("ollama")
            for ref in {r for r in refs if r.provider == "ollama"}:
                if spec is None:
                    break
                try:
                    await self.pool.client(spec).post(
                        f"{origin_of(spec.base_url)}/api/generate",
                        json={"model": ref.model, "keep_alive": "30m"},
                        timeout=120.0,
                    )
                except TRANSPORT_ERRORS as exc:
                    logger.info("could not preload %s: %s", ref, type(exc).__name__)
        return results

    # --------------------------------------------------------------- misc
    def _emit(self, topic: str, payload: Mapping[str, Any]) -> None:
        if self.publish is None:
            return
        try:
            out = self.publish(topic, payload)
        except Exception:  # noqa: BLE001 - UI notifications must not break switching
            logger.warning("publish(%s) failed", topic, exc_info=True)
            return
        if asyncio.iscoroutine(out):
            self._spawn(out)

    def _spawn(self, aw: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(aw)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for pending ledger writes / notifications (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def aclose(self) -> None:
        await self.drain()
        if self.pool is not None:
            await self.pool.aclose()
        self.ledger.close()


class _Attempt:
    __slots__ = (
        "emitted",
        "chars",
        "finish",
        "first_output",
        "input_tokens",
        "output_tokens",
    )

    def __init__(self) -> None:
        self.emitted = False
        self.chars = 0
        self.finish = ""
        self.first_output: float | None = None
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None

    def absorb(self, u: UsageDelta) -> None:
        if u.input_tokens is not None:
            self.input_tokens = int(u.input_tokens)
        if u.output_tokens is not None:
            self.output_tokens = int(u.output_tokens)


async def _aclose(agen: Any) -> None:
    close = getattr(agen, "aclose", None)
    if close is None:
        return
    try:
        await close()
    except Exception:  # noqa: BLE001 - best-effort cleanup
        logger.debug("backend stream did not close cleanly", exc_info=True)


__all__ = ["Hub", "Publish", "estimate_tokens"]

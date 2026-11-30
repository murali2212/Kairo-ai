"""Error taxonomy for the model layer.

The hub decides what to do with a failed attempt from two flags:

* ``fallback``: try the next model in the role chain (only allowed before any
  output reached the caller).
* ``counts_for_breaker``: the provider itself is unhealthy (network, 5xx, 429,
  timeouts, latency budget breach), so the per-provider circuit breaker records
  a failure. Auth/model-not-found problems are configuration, not health.
"""

from __future__ import annotations


class ModelError(Exception):
    """Base class for model-layer failures. Messages never contain API keys."""

    fallback: bool = True
    counts_for_breaker: bool = True
    kind: str = "error"

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class ProviderUnavailable(ModelError):
    """Connection error, timeout, HTTP 5xx/429, or a stream cut off mid-way."""

    kind = "unavailable"


class RateLimited(ProviderUnavailable):
    kind = "rate_limited"


class TTFTExceeded(ProviderUnavailable):
    """No output within the role's time-to-first-token budget."""

    kind = "ttft_budget"


class ProviderAuthError(ModelError):
    """401/403 (bad or missing key) or 404 (unknown model/endpoint)."""

    counts_for_breaker = False
    kind = "auth"


class ProviderRequestError(ModelError):
    """The request itself is invalid (400/413/422): another provider is unlikely
    to accept it either, so the hub reports it instead of falling back."""

    fallback = False
    counts_for_breaker = False
    kind = "bad_request"


class StreamProtocolError(ModelError):
    """The provider sent something we cannot parse (bad JSON, malformed tool
    arguments, an error event)."""

    kind = "protocol"


def error_for_status(
    status: int, detail: str, *, retry_after: float | None = None
) -> ModelError:
    """Map an HTTP status to the right error class."""
    msg = f"HTTP {status}" + (f": {detail}" if detail else "")
    if status == 429:
        return RateLimited(msg, status=status, retry_after=retry_after)
    if status >= 500 or status in (408, 409, 425):
        return ProviderUnavailable(msg, status=status, retry_after=retry_after)
    if status in (401, 403, 404):
        return ProviderAuthError(msg, status=status)
    return ProviderRequestError(msg, status=status)


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a ``Retry-After`` header (delta-seconds form only)."""
    if not value:
        return None
    try:
        secs = float(value.strip())
    except ValueError:
        return None
    return secs if secs >= 0 else None


__all__ = [
    "ModelError",
    "ProviderAuthError",
    "ProviderRequestError",
    "ProviderUnavailable",
    "RateLimited",
    "StreamProtocolError",
    "TTFTExceeded",
    "error_for_status",
    "parse_retry_after",
]

"""The user's Anthropic key: read it, use it for one request, map failures to plain messages.

Rules (launch checklist, "User key handling"):
- The key lives only in local variables for one request. It is never stored, cached, logged,
  or put in an exception message, error response, or log record.
- There is no fallback key. `make_client` always passes `api_key=` explicitly, which makes
  the SDK ignore ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / profiles in our environment, and
  pins `base_url` so an ANTHROPIC_BASE_URL in the environment can never redirect a user's
  key to another host.
- Failures name the provider and say what to do, never echoing the key or Anthropic's raw
  error body.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping

import anthropic

log = logging.getLogger(__name__)

KEY_HEADER = "x-provider-key"
ANTHROPIC_BASE_URL = "https://api.anthropic.com"
# Printable ASCII, no spaces; Anthropic keys are ~108 chars. Generous so a future key format
# still fits, strict enough that pasted junk (a whole .env, whitespace) is rejected unread.
_KEY_SHAPE = re.compile(r"[\x21-\x7e]{20,256}")


class ClaudeFailure(Exception):
    """A failure safe to show the user: fixed text, never the key or a provider body."""

    def __init__(self, status_code: int, message: str, retry_after: str | None = None) -> None:
        super().__init__(f"{status_code}: {message}")  # a stray log of it is still safe
        self.status_code = status_code
        self.message = message
        self.retry_after = retry_after


def read_provider_key(headers: Mapping[str, str]) -> str:
    """Return the caller's key from X-Provider-Key, or raise a 401 that never echoes it."""
    key = headers.get(KEY_HEADER, "").strip()
    if not key:
        raise ClaudeFailure(
            401,
            "This feature runs on your own Anthropic API key. Add it in settings; it is sent "
            "with each AI request, used once, and never stored.",
        )
    if not _KEY_SHAPE.fullmatch(key):
        raise ClaudeFailure(401, "That does not look like an Anthropic API key. Paste it again.")
    return key


ClientFactory = Callable[[str], anthropic.Anthropic]


def make_client(
    key: str, *, http_client: anthropic.DefaultHttpxClient | None = None, max_retries: int = 2
) -> anthropic.Anthropic:
    """A client for one request on the caller's key.

    Tests pass `http_client` (a fake transport) through `client_factory`; production never does.
    """
    return anthropic.Anthropic(
        api_key=key,
        base_url=ANTHROPIC_BASE_URL,
        timeout=120.0,
        max_retries=max_retries,
        http_client=http_client,
    )


def client_factory() -> ClientFactory:
    """FastAPI dependency, so tests can swap in a client with a fake transport."""
    return make_client


def to_failure(exc: anthropic.AnthropicError, model: str) -> ClaudeFailure:
    """Map an SDK error to a user-facing failure. Logs only the class and status code."""
    status = getattr(exc, "status_code", None)
    log.warning("Claude call failed: %s (status %s)", type(exc).__name__, status)
    if isinstance(exc, anthropic.AuthenticationError):
        return ClaudeFailure(
            401, "Your Anthropic key was rejected. Check that it is correct and still active."
        )
    if isinstance(exc, anthropic.PermissionDeniedError):
        return ClaudeFailure(403, f"Your Anthropic key is not allowed to use {model}.")
    if isinstance(exc, anthropic.RateLimitError):
        retry_after = exc.response.headers.get("retry-after")
        return ClaudeFailure(
            429, "Anthropic is rate limiting your key. Wait a moment and try again.", retry_after
        )
    if isinstance(exc, anthropic.BadRequestError) and _mentions_credit(exc):
        return ClaudeFailure(
            402, "Your Anthropic account is out of credit. Add credit in the Anthropic Console."
        )
    if isinstance(exc, anthropic.NotFoundError):
        return ClaudeFailure(502, f"The model {model} is not available to your Anthropic key.")
    if isinstance(exc, anthropic.APITimeoutError):
        return ClaudeFailure(504, "Claude took too long to answer. Try again.")
    if isinstance(exc, anthropic.APIConnectionError):
        return ClaudeFailure(503, "Could not reach Anthropic. Try again shortly.")
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code >= 500:
        return ClaudeFailure(503, "Claude is unavailable right now. Try again shortly.")
    return ClaudeFailure(502, "Claude could not handle this request.")


def _mentions_credit(exc: anthropic.APIStatusError) -> bool:
    body = exc.body if isinstance(exc.body, dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    return "credit" in str(error.get("message", "")).lower()

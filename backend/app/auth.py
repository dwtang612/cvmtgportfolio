"""Sign-in (Phase 4): check a Supabase access token and return who it belongs to.

The frontend signs in with Supabase Auth and sends the access token as
`Authorization: Bearer <token>`. We check it locally against the project's PUBLIC keys
(`<SUPABASE_URL>/auth/v1/.well-known/jwks.json`), so no secret of ours or Supabase's is
needed. The user ID used by every account query comes from the verified token's `sub`
claim and nowhere else (launch checklist: "user ID from the token only").

Checks, all required: the signature, against a published asymmetric key whose algorithm
matches the token's (ES256 or RS256 only, so an `alg: none` or HS256 token signed with a
public key as a "secret" is refused); `exp` in the future and `iat` present; `iss` this
project; `aud` and `role` both "authenticated"; `sub` a UUID; not an anonymous user.

Keys are cached for 10 minutes (Supabase's own guidance). A token naming an unknown key ID
triggers one refetch, at most every 30 seconds, so random key IDs cannot make us hammer
Supabase. The token itself is never logged, stored, or echoed in an error.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
import jwt
from jwt import PyJWK

log = logging.getLogger(__name__)

ALLOWED_ALGORITHMS = frozenset({"ES256", "RS256"})
AUDIENCE = "authenticated"
KEYS_TTL_SECONDS = 600
MIN_REFETCH_SECONDS = 30
LEEWAY_SECONDS = 30  # clock skew between Supabase and us
MAX_TOKEN_CHARS = 8_000


class AuthError(Exception):
    """A sign-in failure with a fixed, safe message (never the token or library detail)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


SIGN_IN_REQUIRED = AuthError(401, "Sign in required.")
INVALID_TOKEN = AuthError(401, "Your sign-in is invalid or has expired. Sign in again.")
NOT_CONFIGURED = AuthError(503, "Sign-in is not configured on this server.")
KEYS_UNAVAILABLE = AuthError(503, "Sign-in cannot be checked right now. Try again shortly.")


@dataclass(frozen=True, slots=True)
class AuthUser:
    id: UUID
    email: str | None
    session_id: str | None


class SigningKeys:
    """The project's public signing keys, fetched from its JWKS endpoint and cached."""

    def __init__(
        self,
        jwks_url: str,
        fetch: Callable[[str], dict[str, Any]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.jwks_url = jwks_url
        self._fetch = fetch
        self._clock = clock
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._lock = threading.Lock()

    def get(self, kid: str) -> PyJWK | None:
        with self._lock:
            now = self._clock()
            stale = self._fetched_at is None or now - self._fetched_at > KEYS_TTL_SECONDS
            unknown_and_may_refetch = kid not in self._keys and (
                self._fetched_at is None or now - self._fetched_at > MIN_REFETCH_SECONDS
            )
            if stale or unknown_and_may_refetch:
                self._refresh(now)
            return self._keys.get(kid)

    def _refresh(self, now: float) -> None:
        try:
            data = self._fetch(self.jwks_url)
        except Exception:
            log.warning("could not fetch signing keys from %s", self.jwks_url)
            if not self._keys:
                raise KEYS_UNAVAILABLE from None
            return  # keep serving the keys we have; Supabase publishes new ones early
        keys: dict[str, PyJWK] = {}
        for entry in data.get("keys") or []:
            kid, alg = entry.get("kid"), entry.get("alg")
            if not kid or alg not in ALLOWED_ALGORITHMS:
                continue  # e.g. a legacy symmetric key: never usable here
            try:
                keys[kid] = PyJWK(entry, algorithm=alg)
            except jwt.PyJWKError:
                log.warning("skipping unreadable signing key %s", kid)
        self._keys = keys
        self._fetched_at = now


def _http_fetch(url: str) -> dict[str, Any]:
    response = httpx.get(url, timeout=5.0, headers={"Accept": "application/json"})
    response.raise_for_status()
    return response.json()


_keys_by_url: dict[str, SigningKeys] = {}
_keys_lock = threading.Lock()


def signing_keys_for(supabase_url: str) -> SigningKeys:
    url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    with _keys_lock:
        if url not in _keys_by_url:
            _keys_by_url[url] = SigningKeys(url, _http_fetch)
        return _keys_by_url[url]


def reset_signing_keys() -> None:
    """Forget cached keys (tests; or after revoking a key in an emergency)."""
    with _keys_lock:
        _keys_by_url.clear()


def verify_token(token: str, supabase_url: str | None, keys: SigningKeys | None = None) -> AuthUser:
    """The signed-in user for a Supabase access token, or AuthError. Pure apart from key fetch."""
    if not supabase_url:
        raise NOT_CONFIGURED
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise INVALID_TOKEN
    keys = keys or signing_keys_for(supabase_url)
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise INVALID_TOKEN from None
    alg, kid = header.get("alg"), header.get("kid")
    if alg not in ALLOWED_ALGORITHMS or not isinstance(kid, str):
        raise INVALID_TOKEN
    key = keys.get(kid)
    if key is None or key.algorithm_name != alg:
        raise INVALID_TOKEN
    try:
        claims = jwt.decode(
            token,
            key.key,
            algorithms=[alg],
            audience=AUDIENCE,
            issuer=f"{supabase_url}/auth/v1",
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError:
        raise INVALID_TOKEN from None
    if claims.get("role") != AUDIENCE or claims.get("is_anonymous") is True:
        raise INVALID_TOKEN
    try:
        user_id = UUID(str(claims["sub"]))
    except ValueError:
        raise INVALID_TOKEN from None
    email = claims.get("email")
    session = claims.get("session_id")
    return AuthUser(
        id=user_id,
        email=email if isinstance(email, str) and email else None,
        session_id=session if isinstance(session, str) else None,
    )

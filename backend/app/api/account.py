"""Signed-in routes (Phase 4). Every one takes the user from `current_user` and nowhere else.

Order on each request, cheapest first: HTTPS rule, per-IP rate limit, then the token check.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.limits import free_rate_limit, require_https
from app.auth import SIGN_IN_REQUIRED, AuthError, AuthUser, verify_token
from app.config import get_settings

# auto_error=False: our own dependency decides the status and message, and /docs still shows
# an Authorize box for pasting a Supabase access token.
sign_in_docs = HTTPBearer(
    auto_error=False,
    scheme_name="SupabaseSignIn",
    description="A Supabase access token (the frontend sends it after sign-in).",
)


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(sign_in_docs)],
) -> AuthUser:
    """The signed-in user, from a verified Supabase access token; 401 or 503 otherwise."""
    try:
        settings = get_settings()
        if credentials is None and settings.supabase_url:
            raise SIGN_IN_REQUIRED
        token = credentials.credentials if credentials else ""
        return verify_token(token, settings.supabase_url)
    except AuthError as exc:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
        raise HTTPException(exc.status, exc.message, headers=headers) from None


CurrentUser = Annotated[AuthUser, Depends(current_user)]

router = APIRouter(
    tags=["account"], dependencies=[Depends(require_https), Depends(free_rate_limit)]
)


@router.get("/api/me")
def me(user: CurrentUser) -> dict[str, Any]:
    """Who the token belongs to. The frontend calls it to confirm sign-in worked."""
    return {"user_id": str(user.id), "email": user.email}

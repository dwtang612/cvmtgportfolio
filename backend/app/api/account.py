"""Signed-in routes (Phase 4). Every one takes the user from `current_user` and nowhere else.

Order on each request, cheapest first: HTTPS rule, per-IP rate limit, then the token check.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.limits import free_rate_limit, require_https
from app.auth import SIGN_IN_REQUIRED, AuthError, AuthUser, verify_token
from app.config import get_settings
from app.db import get_pool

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


CONFIRM_DELETE = "delete-my-account"


@router.delete("/api/me")
def delete_account(
    user: CurrentUser,
    confirm: Annotated[str, Query(description=f'Must be "{CONFIRM_DELETE}"')],
) -> dict[str, Any]:
    """Delete your account: your whole collection and your sign-in. Cannot be undone.

    One call to `app_private.delete_account`, the only privileged act the backend has, with
    the user ID from your verified token. `account_deleted` is false where there is no
    Supabase user table (local development) or the account was already gone. The token you
    used stays valid until it expires (an hour at most), so the frontend signs out at once.
    """
    if confirm != CONFIRM_DELETE:
        raise HTTPException(400, f"Add ?confirm={CONFIRM_DELETE} to delete your account.")
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT deleted_entries, account_deleted FROM app_private.delete_account(%s)",
            (user.id,),
        ).fetchone()
    return {"deleted_entries": row["deleted_entries"], "account_deleted": row["account_deleted"]}

"""Collection routes (Phase 4c). Signed in only; the user comes from `CurrentUser` alone.

Request bodies name a printing by `scryfall_id`, or by `set` and `number` ("C21", "263"),
never by user: there is no user field to send, so there is nothing to spoof.
"""

from __future__ import annotations

from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.account import CurrentUser
from app.api.limits import free_rate_limit, require_https
from app.db import get_pool
from app.services import inventory as inv

router = APIRouter(
    prefix="/api/inventory",
    tags=["inventory"],
    dependencies=[Depends(require_https), Depends(free_rate_limit)],
)


class CopyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a stray "user_id" field is an error, not ignored

    scryfall_id: UUID | None = None
    set: Annotated[str | None, Field(min_length=2, max_length=8, pattern=r"^\w+$")] = None
    number: Annotated[str | None, Field(min_length=1, max_length=16)] = None
    finish: inv.Finish = "nonfoil"
    condition: inv.Condition = "NM"
    language: inv.Language = "en"
    quantity: Annotated[int, Field(ge=1, le=1000)] = 1

    @model_validator(mode="after")
    def one_way_to_name_the_printing(self) -> Self:
        by_id = self.scryfall_id is not None
        by_code = self.set is not None and self.number is not None
        half_a_code = (self.set is None) != (self.number is None)
        if half_a_code or by_id == by_code:
            raise ValueError("give either scryfall_id, or both set and number")
        return self


def _run(fn, *args) -> Any:
    try:
        with get_pool().connection() as conn:
            return fn(conn, *args)
    except inv.InventoryError as exc:
        raise HTTPException(exc.status, exc.message) from None


def _key(conn, body: CopyRequest) -> inv.CopyKey:
    printing = inv.find_printing(
        conn, scryfall_id=body.scryfall_id, set_code=body.set, number=body.number
    )
    return inv.CopyKey(printing["scryfall_id"], body.finish, body.condition, body.language)


@router.get("")
def list_collection(
    user: CurrentUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    """Your collection by card name, one page at a time, with totals over all of it."""
    return _run(lambda c: inv.list_collection(c, user.id, q=q, limit=limit, offset=offset))


@router.post("/add")
def add(user: CurrentUser, body: CopyRequest) -> dict[str, Any]:
    """Add copies of a printing. Returns how many of that entry you now own."""

    def go(conn) -> dict[str, Any]:
        key = _key(conn, body)
        owned = inv.add_copies(conn, user.id, key, body.quantity)
        return {"scryfall_id": str(key.scryfall_id), "quantity": owned}

    return _run(go)


@router.post("/remove")
def remove(user: CurrentUser, body: CopyRequest) -> dict[str, Any]:
    """Remove copies. Removing more than you own is refused; reaching 0 deletes the entry."""

    def go(conn) -> dict[str, Any]:
        key = _key(conn, body)
        left = inv.remove_copies(conn, user.id, key, body.quantity)
        return {"scryfall_id": str(key.scryfall_id), "quantity": left}

    return _run(go)


@router.get("/cards/{oracle_id}")
def card(user: CurrentUser, oracle_id: UUID) -> dict[str, Any]:
    """Every copy you own of one card, across its printings."""
    return _run(lambda c: inv.card_holdings(c, user.id, oracle_id))


@router.delete("")
def delete_all(
    user: CurrentUser,
    confirm: Annotated[str, Query(description='Must be "everything"')],
) -> dict[str, Any]:
    """Delete your whole collection. Cannot be undone; needs ?confirm=everything."""
    if confirm != "everything":
        raise HTTPException(400, "Add ?confirm=everything to delete your whole collection.")
    return {"deleted_entries": _run(lambda c: inv.delete_collection(c, user.id))}

"""FastAPI entry point.

Run from the repo root:
    uv run --project backend uvicorn app.main:app --app-dir backend --port 8010 --reload
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from app.api import account, cards, deck, inventory, printings
from app.db import close_pool, open_pool
from app.services.llm.client import ClaudeFailure

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    open_pool()
    yield
    close_pool()


app = FastAPI(title="MTG AI Deckbuilder", lifespan=lifespan)
app.include_router(cards.router)
app.include_router(deck.router)
app.include_router(printings.router)
app.include_router(account.router)
app.include_router(inventory.router)


@app.exception_handler(ClaudeFailure)
def claude_failure(_: Request, exc: ClaudeFailure) -> JSONResponse:
    """Plain, fixed messages naming the provider; never the key or Anthropic's error body."""
    headers = {"Retry-After": exc.retry_after} if exc.retry_after else None
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code, headers=headers)


@app.exception_handler(RequestValidationError)
def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's default 422 echoes the offending input back; ours never repeats it."""
    errors = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return JSONResponse({"detail": errors}, status_code=422)


@app.get("/", include_in_schema=False)
def dev_card_browser() -> FileResponse:
    """Throwaway data browser until the real frontend lands in Phase 5."""
    # no-cache: the browser revalidates every load (a cheap 304), so an edited page is never
    # replaced by a stale copy. Without it, browsers guess a cache lifetime from Last-Modified.
    return FileResponse(STATIC_DIR / "card_browser.html", headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

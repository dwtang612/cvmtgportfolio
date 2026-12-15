"""FastAPI entry point.

Run from the repo root:
    uv run --project backend uvicorn app.main:app --app-dir backend --port 8010 --reload
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api import cards
from app.db import close_pool, open_pool

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    open_pool()
    yield
    close_pool()


app = FastAPI(title="MTG AI Deckbuilder", lifespan=lifespan)
app.include_router(cards.router)


@app.get("/", include_in_schema=False)
def dev_card_browser() -> FileResponse:
    """Throwaway data browser until the real frontend lands in Phase 4."""
    return FileResponse(STATIC_DIR / "card_browser.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

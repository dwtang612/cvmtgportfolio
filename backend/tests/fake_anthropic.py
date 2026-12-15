"""Anthropic faked at the HTTP layer: the real SDK talks to `httpx2.MockTransport`.

Tests exercise real request building, response parsing and typed errors, with no key and
no network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2

from app.services.llm.client import make_client

GOOD_AUDIT = {
    "summary": "A mono-blue pile of Islands with one Sol Ring.",
    "game_plan": "Play lands.",
    "strengths": ["Sol Ring is fast mana."],
    "weaknesses": ["No way to win."],
    "roles": [
        {"role": "ramp", "cards": ["sol ring", "Black Lotus"]},  # wrong case; not in deck
        {"role": "win_condition", "cards": []},
    ],
    "upgrade_priorities": ["Add win conditions."],
}


def message(
    text: str = "", stop_reason: str = "end_turn", content: list[dict] | None = None
) -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": content if content is not None else [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }


def tool_call(query: Any, call_id: str = "toolu_1", name: str = "search_cards") -> dict:
    tool_input = query if isinstance(query, dict) else {"query": query}
    return message(
        stop_reason="tool_use",
        content=[{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}],
    )


def payload(request: httpx2.Request) -> dict:
    return json.loads(request.content)


class FakeAnthropic:
    """Records outgoing requests; answers with whatever `respond` returns."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.respond: Callable[[httpx2.Request], httpx2.Response] = lambda r: httpx2.Response(
            200, json=message(json.dumps(GOOD_AUDIT))
        )

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.respond(request)

    def factory(self, key: str) -> anthropic.Anthropic:
        transport = httpx2.MockTransport(self.handler)
        return make_client(
            key, http_client=anthropic.DefaultHttpxClient(transport=transport), max_retries=0
        )

    def calls_to(self, model: str) -> list[dict]:
        return [p for p in map(payload, self.requests) if p["model"] == model]

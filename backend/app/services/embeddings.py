"""Gemini embeddings, shared by ingestion (documents) and search (queries)."""

from __future__ import annotations

import logging
import math
import random
import time
from collections.abc import Sequence
from typing import Literal, Protocol

from google import genai
from google.genai import errors, types

from app.config import EMBEDDING_DIMENSIONS

log = logging.getLogger(__name__)

TaskType = Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"]

MAX_BATCH = 100  # Gemini embed_content accepts at most 100 inputs per request
RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}


class Embedder(Protocol):
    model: str

    def embed(self, texts: Sequence[str], task_type: TaskType) -> list[list[float]]: ...


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """Truncated (768-dim) gemini-embedding-001 vectors are not unit length."""
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        return list(vector)
    return [x / norm for x in vector]


class GeminiEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str,
        dimensions: int = EMBEDDING_DIMENSIONS,
        max_retries: int = 6,
    ) -> None:
        self.model = model
        self._dimensions = dimensions
        self._max_retries = max_retries
        self._client = genai.Client(api_key=api_key)

    def embed(self, texts: Sequence[str], task_type: TaskType) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), MAX_BATCH):
            out.extend(self._embed_batch(texts[start : start + MAX_BATCH], task_type))
        return out

    def _embed_batch(self, texts: Sequence[str], task_type: TaskType) -> list[list[float]]:
        config = types.EmbedContentConfig(
            task_type=task_type, output_dimensionality=self._dimensions
        )
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._client.models.embed_content(
                    model=self.model, contents=list(texts), config=config
                )
                vectors = [l2_normalize(e.values or []) for e in resp.embeddings or []]
                if len(vectors) != len(texts) or any(len(v) != self._dimensions for v in vectors):
                    raise ValueError(
                        f"Gemini returned {len(vectors)} vectors for {len(texts)} inputs "
                        f"(expected {self._dimensions} dims each)"
                    )
                return vectors
            except errors.APIError as exc:
                if exc.code not in RETRYABLE_CODES or attempt == self._max_retries:
                    raise
                delay = min(60.0, 2**attempt) + random.uniform(0, 1)
                log.warning(
                    "Gemini %s, retrying in %.1fs (attempt %d)", exc.code, delay, attempt + 1
                )
                time.sleep(delay)
        raise AssertionError("unreachable")

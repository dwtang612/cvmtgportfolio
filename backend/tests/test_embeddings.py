"""GeminiEmbedder batching, normalization and retries, with a fake Gemini client (no network)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.genai import errors

from app.services import embeddings
from app.services.embeddings import GeminiEmbedder, l2_normalize

DIMS = 4


def api_error(code: int) -> errors.APIError:
    return errors.APIError(code, {"error": {"code": code, "message": "fake", "status": "X"}})


class FakeModels:
    """Plays a script of outcomes: an exception to raise, or "ok" to return vectors."""

    def __init__(self, script=(), vectors_per_call=None, dims=DIMS):
        self.script = list(script)
        self.calls: list[dict] = []
        self.vectors_per_call = vectors_per_call
        self.dims = dims

    def embed_content(self, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        outcome = self.script.pop(0) if self.script else "ok"
        if isinstance(outcome, Exception):
            raise outcome
        count = self.vectors_per_call if self.vectors_per_call is not None else len(contents)
        vector = [3.0, 4.0] + [0.0] * (self.dims - 2)  # length 5, normalizes to 0.6, 0.8
        return SimpleNamespace(embeddings=[SimpleNamespace(values=vector) for _ in range(count)])


@pytest.fixture
def make_embedder(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(embeddings.time, "sleep", sleeps.append)
    monkeypatch.setattr(embeddings.random, "uniform", lambda a, b: 0.0)

    def build(models: FakeModels, max_retries: int = 6) -> GeminiEmbedder:
        monkeypatch.setattr(
            embeddings.genai, "Client", lambda api_key: SimpleNamespace(models=models)
        )
        embedder = GeminiEmbedder("test-key", "gemini-embedding-001", DIMS, max_retries)
        embedder.sleeps = sleeps
        return embedder

    return build


def test_l2_normalize():
    assert l2_normalize([3.0, 4.0]) == [0.6, 0.8]
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]  # zero vector left alone, no divide by zero


def test_splits_into_batches_of_100_and_normalizes(make_embedder):
    models = FakeModels()
    vectors = make_embedder(models).embed([f"card {i}" for i in range(250)], "RETRIEVAL_DOCUMENT")
    assert [len(c["contents"]) for c in models.calls] == [100, 100, 50]
    assert len(vectors) == 250
    assert vectors[0] == pytest.approx([0.6, 0.8, 0.0, 0.0])


def test_sends_model_task_type_and_dimensions(make_embedder):
    models = FakeModels()
    make_embedder(models).embed(["Sol Ring"], "RETRIEVAL_QUERY")
    call = models.calls[0]
    assert call["model"] == "gemini-embedding-001"
    assert call["config"].task_type == "RETRIEVAL_QUERY"
    assert call["config"].output_dimensionality == DIMS


def test_empty_input_makes_no_calls(make_embedder):
    models = FakeModels()
    assert make_embedder(models).embed([], "RETRIEVAL_DOCUMENT") == []
    assert models.calls == []


@pytest.mark.parametrize("code", [408, 429, 500, 503])
def test_retries_transient_errors_with_backoff(make_embedder, code):
    models = FakeModels(script=[api_error(code), api_error(code), "ok"])
    embedder = make_embedder(models)
    assert len(embedder.embed(["a"], "RETRIEVAL_DOCUMENT")) == 1
    assert len(models.calls) == 3
    assert embedder.sleeps == [1.0, 2.0]  # 2**attempt, jitter patched to 0


@pytest.mark.parametrize("code", [400, 401, 403])
def test_does_not_retry_permanent_errors(make_embedder, code):
    models = FakeModels(script=[api_error(code)])
    embedder = make_embedder(models)
    with pytest.raises(errors.APIError):
        embedder.embed(["a"], "RETRIEVAL_DOCUMENT")
    assert len(models.calls) == 1
    assert embedder.sleeps == []


def test_gives_up_after_max_retries(make_embedder):
    models = FakeModels(script=[api_error(429)] * 10)
    with pytest.raises(errors.APIError):
        make_embedder(models, max_retries=2).embed(["a"], "RETRIEVAL_DOCUMENT")
    assert len(models.calls) == 3  # first try + 2 retries


def test_backoff_is_capped_at_a_minute(make_embedder):
    models = FakeModels(script=[api_error(503)] * 8)
    embedder = make_embedder(models, max_retries=8)
    embedder.embed(["a"], "RETRIEVAL_DOCUMENT")
    assert max(embedder.sleeps) == 60.0


def test_wrong_vector_count_is_an_error(make_embedder):
    with pytest.raises(ValueError, match="returned 1 vectors for 2 inputs"):
        make_embedder(FakeModels(vectors_per_call=1)).embed(["a", "b"], "RETRIEVAL_DOCUMENT")


def test_wrong_dimensions_is_an_error(make_embedder):
    with pytest.raises(ValueError, match="expected 4 dims"):
        make_embedder(FakeModels(dims=3)).embed(["a"], "RETRIEVAL_DOCUMENT")

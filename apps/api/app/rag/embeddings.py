"""Embedding providers. OpenAI in production; a deterministic hashing embedder for tests."""

from __future__ import annotations

import hashlib
import math
from typing import Protocol

import numpy as np
from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from app.core.config import get_settings

_RETRYABLE = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)


class Embedder(Protocol):
    dim: int

    async def embed(self, texts: list[str]) -> list[np.ndarray]: ...


class OpenAIEmbedder:
    def __init__(self, model: str | None = None, dim: int | None = None, batch_size: int = 64):
        s = get_settings()
        self.model = model or s.embedding_model
        self.dim = dim or s.embedding_dim
        self.batch_size = batch_size
        self._client = AsyncOpenAI(
            api_key=s.openai_api_key or "missing-key", timeout=20.0, max_retries=0
        )

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential_jitter(multiplier=0.5, max=8),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    async def _embed_batch(self, batch: list[str]) -> list[np.ndarray]:
        resp = await self._client.embeddings.create(model=self.model, input=batch)
        return [np.asarray(d.embedding, dtype=np.float32) for d in resp.data]

    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(await self._embed_batch(texts[i : i + self.batch_size]))
        return out


class HashingEmbedder:
    """Deterministic bag-of-words hashing embedder — offline tests only, not for prod."""

    def __init__(self, dim: int = 1536):
        self.dim = dim

    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        vecs = []
        for text in texts:
            v = np.zeros(self.dim, dtype=np.float32)
            for token in text.lower().split():
                h = int(hashlib.md5(token.encode()).hexdigest(), 16)
                v[h % self.dim] += 1.0
            norm = math.sqrt(float((v * v).sum())) or 1.0
            vecs.append(v / norm)
        return vecs


def get_embedder() -> Embedder:
    return OpenAIEmbedder()

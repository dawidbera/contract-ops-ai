"""Deterministic offline and cloud-backed text embeddings for pgvector RAG."""

import hashlib
import math
import re

from openai import OpenAI

from contract_ops.core.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def deterministic_embed(text: str, dim: int = 384) -> list[float]:
    """Generate a deterministic L2-normalized embedding vector without external APIs.

    Uses signed feature hashing over unigrams and bigrams so semantically
    overlapping legal clauses exhibit high cosine similarity at zero cost.

    Args:
        text: Input clause or query text.
        dim: Output vector dimension (must match pgvector column dimension).

    Returns:
        list[float]: L2-normalized embedding vector of length `dim`.
    """
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        vec[0] = 1.0
        return vec

    features = list(tokens) + [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class EmbeddingProvider:
    """Routes embedding generation to OpenAI/Azure OpenAI or deterministic offline mode."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the embedding provider from runtime settings.

        Args:
            settings: Active application configuration.
        """
        self._settings = settings

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of strings into vectors of dimension `settings.embedding_dim`.

        Falls back to deterministic offline embeddings whenever `llm_provider` is
        `mock` or `anthropic` (which has no native embedding API) or when keys are unset.

        Args:
            texts: Batch of non-empty text chunks.

        Returns:
            list[list[float]]: List of fixed-dimension embedding vectors.
        """
        if not texts:
            return []

        if self._settings.llm_provider == "openai" and self._settings.openai_api_key:
            client = OpenAI(api_key=self._settings.openai_api_key)
            resp = client.embeddings.create(
                model="text-embedding-3-small",
                input=texts,
                dimensions=self._settings.embedding_dim,
            )
            return [list(item.embedding) for item in resp.data]

        return [deterministic_embed(text, dim=self._settings.embedding_dim) for text in texts]

    def embed_query(self, query: str) -> list[float]:
        """Embed a single search query string.

        Args:
            query: User search or legal question string.

        Returns:
            list[float]: Query embedding vector.
        """
        return self.embed_texts([query])[0]

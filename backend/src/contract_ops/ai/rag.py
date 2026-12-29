"""Hybrid pgvector + PostgreSQL full-text RAG search with Reciprocal Rank Fusion."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.ai.embeddings import EmbeddingProvider
from contract_ops.core.config import Settings
from contract_ops.db.models import DocumentChunk


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    """Intermediate retrieval candidate used as input to Reciprocal Rank Fusion."""

    chunk_id: str
    document_id: str
    clause_ref: str
    page_number: int
    content: str


@dataclass(frozen=True, slots=True)
class CitationResult:
    """Final grounded citation returned by hybrid RRF search."""

    chunk_id: str
    document_id: str
    clause_ref: str
    page_number: int
    excerpt: str
    score: float


def reciprocal_rank_fusion(
    dense_list: list[RankedCandidate],
    fts_list: list[RankedCandidate],
    *,
    rrf_k: int = 60,
    top_k: int = 5,
) -> list[CitationResult]:
    """Combine dense vector and full-text ranked lists using Reciprocal Rank Fusion.

    Args:
        dense_list: Candidates ordered by pgvector cosine similarity.
        fts_list: Candidates ordered by PostgreSQL `ts_rank_cd`.
        rrf_k: RRF smoothing constant (standard default 60).
        top_k: Maximum fused citations to return.

    Returns:
        list[CitationResult]: Deduplicated citations ordered by descending RRF score.
    """
    scores: dict[str, float] = {}
    items: dict[str, RankedCandidate] = {}

    for rank, cand in enumerate(dense_list, start=1):
        scores[cand.chunk_id] = scores.get(cand.chunk_id, 0.0) + 1.0 / (rrf_k + rank)
        items[cand.chunk_id] = cand

    for rank, cand in enumerate(fts_list, start=1):
        scores[cand.chunk_id] = scores.get(cand.chunk_id, 0.0) + 1.0 / (rrf_k + rank)
        items[cand.chunk_id] = cand

    ordered_ids = sorted(scores.keys(), key=lambda cid: scores[cid], reverse=True)[:top_k]
    return [
        CitationResult(
            chunk_id=cid,
            document_id=items[cid].document_id,
            clause_ref=items[cid].clause_ref,
            page_number=items[cid].page_number,
            excerpt=items[cid].content[:320],
            score=round(scores[cid], 6),
        )
        for cid in ordered_ids
    ]


async def hybrid_search_matter_chunks(
    session: AsyncSession,
    settings: Settings,
    *,
    tenant_id: uuid.UUID,
    matter_id: uuid.UUID,
    query: str,
    top_k: int = 5,
) -> list[CitationResult]:
    """Run tenant-scoped pgvector cosine + PostgreSQL tsvector search with RRF fusion.

    Args:
        session: Active async database session.
        settings: Runtime settings for embedding provider.
        tenant_id: Authenticated tenant UUID (strictly enforced).
        matter_id: Target matter UUID.
        query: Natural-language legal query.
        top_k: Maximum number of grounded citations to return.

    Returns:
        list[CitationResult]: Fused, ranked, tenant-isolated citations.
    """
    query_vec = EmbeddingProvider(settings).embed_query(query)
    # Over-fetch from each retriever before RRF fusion so merged results stay full at top_k.
    fetch_limit = max(top_k * 2, 10)

    dense_stmt = (
        select(DocumentChunk)
        .where(
            DocumentChunk.tenant_id == tenant_id,
            DocumentChunk.matter_id == matter_id,
        )
        .order_by(DocumentChunk.embedding.cosine_distance(query_vec))
        .limit(fetch_limit)
    )
    dense_rows = list((await session.execute(dense_stmt)).scalars().all())
    dense_candidates = [
        RankedCandidate(
            chunk_id=str(row.id),
            document_id=str(row.document_id),
            clause_ref=row.clause_ref,
            page_number=row.page_number,
            content=row.content,
        )
        for row in dense_rows
    ]

    fts_sql = text(
        "SELECT id, document_id, clause_ref, page_number, content "
        "FROM document_chunks "
        "WHERE tenant_id = :tenant_id AND matter_id = :matter_id "
        "AND to_tsvector('english', content) @@ plainto_tsquery('english', :q) "
        "ORDER BY ts_rank_cd(to_tsvector('english', content), plainto_tsquery('english', :q)) DESC "
        "LIMIT :lim"
    )
    fts_result = await session.execute(
        fts_sql,
        {
            "tenant_id": tenant_id,
            "matter_id": matter_id,
            "q": query,
            "lim": fetch_limit,
        },
    )
    fts_candidates = [
        RankedCandidate(
            chunk_id=str(r.id),
            document_id=str(r.document_id),
            clause_ref=str(r.clause_ref),
            page_number=int(r.page_number),
            content=str(r.content),
        )
        for r in fts_result.fetchall()
    ]

    return reciprocal_rank_fusion(dense_candidates, fts_candidates, top_k=top_k)


def generate_grounded_tokens(query: str, citations: list[CitationResult]) -> Iterator[str]:
    """Yield word-level answer tokens grounded strictly in retrieved citations.

    Args:
        query: User legal question.
        citations: Grounded citations from hybrid retrieval.

    Yields:
        str: Token delta strings for SSE streaming.
    """
    if not citations:
        answer = (
            f"No matching clauses were found in this matter for '{query}'. "
            "Upload and ingest a contract before querying."
        )
    else:
        refs = ", ".join(f"[Clause {c.clause_ref}, p.{c.page_number}]" for c in citations[:3])
        lead = citations[0].excerpt.strip()
        answer = (
            f"Based on the ingested contract clauses ({refs}), the relevant provision states: "
            f"{lead}"
        )

    words = answer.split(" ")
    for idx, word in enumerate(words):
        yield word if idx == 0 else f" {word}"

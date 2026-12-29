"""Unit tests for Reciprocal Rank Fusion and grounded SSE answer generation."""

from contract_ops.ai.rag import (
    CitationResult,
    RankedCandidate,
    generate_grounded_tokens,
    reciprocal_rank_fusion,
)


def test_reciprocal_rank_fusion_boosts_items_in_both_lists() -> None:
    """Verify RRF prioritizes candidates appearing near the top of both dense and FTS lists."""
    c1 = RankedCandidate("id-1", "doc-1", "1.1", 1, "Liability cap twelve months")
    c2 = RankedCandidate("id-2", "doc-1", "1.2", 1, "Indemnification notice")
    c3 = RankedCandidate("id-3", "doc-1", "2.1", 2, "Governing law Delaware")

    fused = reciprocal_rank_fusion([c1, c2, c3], [c2, c1], top_k=2)
    assert len(fused) == 2
    assert {c.chunk_id for c in fused} == {"id-1", "id-2"}
    assert fused[0].score >= fused[1].score


def test_generate_grounded_tokens_cites_clauses() -> None:
    """Verify SSE token stream includes grounded clause/page citations."""
    citations = [
        CitationResult(
            chunk_id="c1",
            document_id="d1",
            clause_ref="2.1",
            page_number=3,
            excerpt="Aggregate liability shall not exceed twelve months of fees.",
            score=0.032,
        )
    ]
    text = "".join(generate_grounded_tokens("What is the liability cap?", citations))
    assert "Clause 2.1, p.3" in text
    assert "twelve months" in text

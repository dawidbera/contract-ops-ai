"""Unit tests for document parsing, clause chunking, and deterministic embeddings."""

import io
import math

from docx import Document as DocxDocument

from contract_ops.ai.embeddings import deterministic_embed
from contract_ops.ai.parser import parse_document_bytes


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_parse_txt_extracts_sections_and_clauses() -> None:
    """Verify TXT parser splits numbered legal sections into structured clauses and chunks."""
    contract = (
        b"1. DEFINITIONS\n"
        b"Confidential Information means all non-public business data.\n"
        b"2. LIMITATION OF LIABILITY\n"
        b"Supplier liability shall not exceed twelve months of fees.\n"
    )
    result = parse_document_bytes(contract, "msa.txt")
    assert result.page_count == 1
    assert len(result.sections) >= 1
    all_clauses = [c for s in result.sections for c in s["clauses"]]
    assert len(all_clauses) == 2
    assert len(result.chunks) >= 2
    assert "Confidential Information" in result.chunks[0].content


def test_parse_docx_extracts_paragraphs() -> None:
    """Verify DOCX parser extracts text from Word documents into chunks."""
    doc = DocxDocument()
    doc.add_paragraph("1. GOVERNING LAW")
    doc.add_paragraph("This Agreement is governed by the laws of England and Wales.")
    buf = io.BytesIO()
    doc.save(buf)

    result = parse_document_bytes(buf.getvalue(), "contract.docx")
    assert result.page_count == 1
    assert any("England and Wales" in chunk.content for chunk in result.chunks)


def test_deterministic_embeddings_preserve_keyword_similarity() -> None:
    """Verify deterministic embeddings yield unit norm and higher similarity on matching topics."""
    v1 = deterministic_embed("Limitation of liability cap twelve months fees")
    v2 = deterministic_embed("liability cap and fees limitation")
    v3 = deterministic_embed("office catering menu banana sandwich")

    assert len(v1) == 384
    assert math.isclose(sum(x * x for x in v1), 1.0, rel_tol=1e-5)
    assert _cosine(v1, v2) > _cosine(v1, v3)

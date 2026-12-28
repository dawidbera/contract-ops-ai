"""Legal document parser producing clause ASTs and chunked text segments."""

import io
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from docx import Document as DocxDocument
from pypdf import PdfReader

_HEADING_RE = re.compile(
    r"^(?:(?:#{1,3}\s+)|(?:(?:SECTION|ARTICLE|CLAUSE)\s+\d+[.:]?\s+)|(?:\d+(?:\.\d+)*[.)]\s+))(.+)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedChunk:
    """Flattened text chunk ready for embedding and pgvector persistence."""

    chunk_index: int
    page_number: int
    clause_ref: str
    content: str


@dataclass(frozen=True, slots=True)
class ParsedDocumentResult:
    """Structured parse output containing MongoDB section AST and pgvector chunks."""

    page_count: int
    sections: list[dict[str, Any]]
    chunks: list[ParsedChunk]


def _extract_pages(raw_bytes: bytes, filename: str) -> list[tuple[int, str]]:
    """Extract per-page text from PDF, DOCX, TXT, or MD bytes."""
    ext = PurePosixPath(filename).suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages: list[tuple[int, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append((idx, text))
        return pages or [(1, "")]

    if ext == ".docx":
        doc = DocxDocument(io.BytesIO(raw_bytes))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        combined = "\n".join(paragraphs)
        return [(1, combined)]

    text = raw_bytes.decode("utf-8", errors="replace").strip()
    return [(1, text)]


def _split_long_text(text: str, max_chars: int = 800) -> list[str]:
    """Split oversized clause text into bounded character segments on word boundaries."""
    if len(text) <= max_chars:
        return [text]
    words = text.split()
    segments: list[str] = []
    current: list[str] = []
    current_len = 0
    for word in words:
        if current and current_len + len(word) + 1 > max_chars:
            segments.append(" ".join(current))
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += len(word) + (1 if current_len else 0)
    if current:
        segments.append(" ".join(current))
    return segments


def parse_document_bytes(raw_bytes: bytes, filename: str) -> ParsedDocumentResult:
    """Parse contract bytes into hierarchical sections/clauses and retrieval chunks.

    Args:
        raw_bytes: Raw file bytes downloaded from Azure Blob Storage.
        filename: Original filename used to infer parser strategy.

    Returns:
        ParsedDocumentResult: Structured section AST and flat retrieval chunks.
    """
    pages = _extract_pages(raw_bytes, filename)
    sections: list[dict[str, Any]] = []
    chunks: list[ParsedChunk] = []

    current_section_title = "General Provisions"
    current_clauses: list[dict[str, Any]] = []
    section_counter = 1
    clause_counter = 1

    def _flush_section(page_end: int) -> None:
        nonlocal section_counter, current_clauses
        if not current_clauses:
            return
        sections.append(
            {
                "section_id": f"sec-{section_counter}",
                "title": current_section_title,
                "page_start": current_clauses[0]["page_number"],
                "page_end": page_end,
                "clauses": current_clauses,
            }
        )
        section_counter += 1
        current_clauses = []

    last_page = 1
    for page_num, page_text in pages:
        last_page = page_num
        lines = [line.strip() for line in page_text.splitlines() if line.strip()]
        buffer_lines: list[str] = []
        active_clause_title = current_section_title

        def _flush_clause(title: str, pnum: int) -> None:
            nonlocal clause_counter, buffer_lines
            if not buffer_lines:
                return
            body = " ".join(buffer_lines).strip()
            clause_id = f"c-{clause_counter}"
            clause_ref = f"{section_counter}.{len(current_clauses) + 1}"
            current_clauses.append(
                {
                    "clause_id": clause_id,
                    "clause_ref": clause_ref,
                    "heading": title,
                    "text": body,
                    "page_number": pnum,
                }
            )
            for segment in _split_long_text(f"{title}: {body}"):
                chunks.append(
                    ParsedChunk(
                        chunk_index=len(chunks),
                        page_number=pnum,
                        clause_ref=clause_ref,
                        content=segment,
                    )
                )
            clause_counter += 1
            buffer_lines = []

        for line in lines:
            match = _HEADING_RE.match(line)
            if match:
                _flush_clause(active_clause_title, page_num)
                if current_clauses and len(current_clauses) >= 3:
                    _flush_section(page_num)
                heading_title = line.lstrip("#").strip()
                current_section_title = heading_title
                active_clause_title = heading_title
            else:
                buffer_lines.append(line)

        _flush_clause(active_clause_title, page_num)

    _flush_section(last_page)

    if not chunks:
        fallback = "(Empty document)"
        sections.append(
            {
                "section_id": "sec-1",
                "title": "Document Body",
                "page_start": 1,
                "page_end": len(pages),
                "clauses": [
                    {
                        "clause_id": "c-1",
                        "clause_ref": "1.1",
                        "heading": "Document Body",
                        "text": fallback,
                        "page_number": 1,
                    }
                ],
            }
        )
        chunks.append(ParsedChunk(chunk_index=0, page_number=1, clause_ref="1.1", content=fallback))

    return ParsedDocumentResult(
        page_count=max(1, len(pages)),
        sections=sections,
        chunks=chunks,
    )

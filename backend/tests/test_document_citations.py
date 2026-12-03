"""Prompts and citations name the document, not the collection UUID (#2782)."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.prompts.lesson import format_rag_context_for_lesson
from app.ai.rag.citations import chunk_source_ref
from app.ai.rag.retriever import SearchResult, SemanticRetriever
from app.domain.models.document_chunk import DocumentChunk

COLLECTION = "3ea0271a-8ac5-4e60-91ea-1edcbc363713"


def _chunk(**overrides) -> DocumentChunk:
    fields = dict(
        id=uuid.uuid4(),
        content="Heuristics are mental shortcuts.",
        source=COLLECTION,
        chapter=None,
        page=228,
        level=None,
        language="en",
        token_count=6,
        chunk_index=0,
    )
    fields.update(overrides)
    return DocumentChunk(**fields)


class TestChunkSourceRef:
    def test_uses_the_document_label(self):
        result = SearchResult(chunk=_chunk(), similarity_score=0.8, source_label="Mindware")
        assert chunk_source_ref(result) == "Mindware, p.228"

    def test_adds_chapter_and_page(self):
        result = SearchResult(
            chunk=_chunk(chapter="3", page=43), similarity_score=0.8, source_label="Triola"
        )
        assert chunk_source_ref(result) == "Triola Ch.3, p.43"

    def test_falls_back_to_the_source_key_without_a_label(self):
        legacy = SearchResult(chunk=_chunk(source="donaldson", page=None), similarity_score=0.8)
        assert chunk_source_ref(legacy) == "Donaldson"
        assert chunk_source_ref(_chunk(source="donaldson", page=2)) == "Donaldson, p.2"

    def test_ignores_a_label_that_is_not_text(self):
        result = MagicMock()
        result.chunk = _chunk(source="triola", page=None)
        assert chunk_source_ref(result) == "Triola"


@pytest.mark.asyncio
async def test_retriever_resolves_the_document_name():
    row = SimpleNamespace(
        id=uuid.uuid4(),
        content="text",
        source=COLLECTION,
        chapter=None,
        page=12,
        level=None,
        language="en",
        token_count=1,
        chunk_index=0,
        created_at=datetime(2026, 12, 3, tzinfo=UTC),
        document_name="Mindware__Tools_for_Smart_Thinking",
        similarity=0.71,
    )
    orphan = SimpleNamespace(**{**row.__dict__, "id": uuid.uuid4(), "document_name": None})
    session = AsyncMock()
    session.execute = AsyncMock(return_value=MagicMock(fetchall=lambda: [row, orphan]))

    results = await SemanticRetriever(AsyncMock())._perform_search(
        [0.1] * 4, 8, 0.3, {"source": [COLLECTION]}, session
    )

    sql = str(session.execute.await_args.args[0])
    assert "course_resources" in sql and "document_name" in sql
    assert results[0].source_label == "Mindware Tools For Smart Thinking"
    assert results[1].source_label is None


def test_lesson_prompt_names_documents_not_the_collection():
    results = [
        SearchResult(chunk=_chunk(page=228), similarity_score=0.8, source_label="Mindware"),
        SearchResult(chunk=_chunk(page=5), similarity_score=0.7, source_label="Influence"),
    ]

    prompt = format_rag_context_for_lesson(results, "heuristics", "Module 1", "1.1", "fr")

    assert "[Extrait 1 - Mindware, p.228]" in prompt
    assert "- Influence, p.5" in prompt
    assert COLLECTION not in prompt.lower()

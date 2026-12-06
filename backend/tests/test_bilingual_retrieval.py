"""Retrieval searches with both languages and keeps each chunk's best score (#2796)."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai.rag.retriever import SearchResult, SemanticRetriever, _distinct_queries
from app.domain.services.lesson_service import LessonGenerationService, other_language


def _hit(chunk_id, score, label):
    return SearchResult(
        chunk=SimpleNamespace(id=chunk_id), similarity_score=score, source_label=label
    )


def test_distinct_queries_drops_blanks_and_duplicates():
    assert _distinct_queries("  a ") == ["a"]
    assert _distinct_queries(["a", "", " a", None, "b"]) == ["a", "b"]


def test_other_language():
    assert other_language("fr") == "en"
    assert other_language("en") == "fr"


@pytest.mark.asyncio
async def test_two_queries_are_embedded_once_and_merged_by_best_score():
    embeddings = AsyncMock()
    embeddings.generate_embeddings_batch = AsyncMock(return_value=[[1.0], [2.0]])
    retriever = SemanticRetriever(embeddings)
    shared, fr_only, en_only = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    per_query = {
        1.0: [_hit(fr_only, 0.60, "French book"), _hit(shared, 0.50, "English guide")],
        2.0: [_hit(shared, 0.70, "English guide"), _hit(en_only, 0.65, "English guide")],
    }

    async def fake_search(embedding, top_k, min_similarity, filters, session):
        return per_query[embedding[0]]

    with patch.object(retriever, "_perform_search", side_effect=fake_search):
        results = await retriever.search(
            ["unité en français", "unit in English"], top_k=2, session=MagicMock()
        )

    embeddings.generate_embeddings_batch.assert_awaited_once_with(
        ["unité en français", "unit in English"]
    )
    embeddings.generate_embedding.assert_not_called()
    # Shared chunk keeps its best score (0.70); top 2 overall.
    assert [(r.chunk.id, r.similarity_score) for r in results] == [(shared, 0.70), (en_only, 0.65)]


@pytest.mark.asyncio
async def test_a_single_query_keeps_the_single_embedding_path():
    embeddings = AsyncMock()
    embeddings.generate_embedding = AsyncMock(return_value=[1.0])
    retriever = SemanticRetriever(embeddings)
    hit = _hit(uuid.uuid4(), 0.5, None)

    with patch.object(retriever, "_perform_search", AsyncMock(return_value=[hit])):
        # Identical phrasings collapse to one query.
        results = await retriever.search(["same", "same "], session=MagicMock())

    assert results == [hit]
    embeddings.generate_embedding.assert_awaited_once_with("same")
    embeddings.generate_embeddings_batch.assert_not_called()


@pytest.mark.asyncio
async def test_lesson_retrieval_searches_in_both_languages():
    service = LessonGenerationService(MagicMock(), MagicMock())
    module = SimpleNamespace(
        id=uuid.uuid4(),
        title_fr="Module FR",
        title_en="Module EN",
        bloom_level=None,
        course=None,
        books_sources=None,
    )

    async def build(module, unit_id, language, session):
        return f"query-{language}"

    captured = {}

    async def fake_retrieve(retriever, module, books_sources, query, *args, **kwargs):
        captured["query"] = query
        raise RuntimeError("stop after retrieval")

    with (
        patch.object(service, "_resolve_unit", AsyncMock(return_value=None)),
        patch.object(service, "_build_lesson_query", side_effect=build),
        patch("app.domain.services.lesson_service.retrieve_with_fallback", fake_retrieve),
        pytest.raises(RuntimeError, match="stop after retrieval"),
    ):
        await service._generate_lesson_content(module, "1.1", "fr", "CI", 1, MagicMock())

    assert captured["query"] == ["query-fr", "query-en"]

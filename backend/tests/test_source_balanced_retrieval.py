"""Module-scoped retrieval keeps a share for every relevant document (#2819).

A plain top-k let the best-matching document fill every slot, so a course
built from two books never mixed them within a unit: statistics case studies
of a global-health + statistics course got no statistics chunk at all.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_service import ClaudeService
from app.ai.rag import retriever as retriever_module
from app.ai.rag.retriever import (
    DEFAULT_MIN_CHUNKS_PER_SOURCE,
    DEFAULT_SOURCE_MIN_SIMILARITY,
    MIN_CHUNKS_PER_SOURCE_SETTING,
    SOURCE_MIN_SIMILARITY_SETTING,
    SearchResult,
    SemanticRetriever,
    balance_by_source,
)
from app.domain.models.module import Module
from app.domain.models.module_unit import ModuleUnit
from app.domain.services.lesson_service import CaseStudyGenerationService, retrieve_with_fallback
from app.infrastructure.config.platform_defaults import DEFAULTS_BY_KEY

COLLECTION = "15b19c92-12ea-4074-a626-bfb8f0316e92"


def _hit(score, label, source=COLLECTION):
    return SearchResult(
        chunk=SimpleNamespace(id=uuid.uuid4(), source=source),
        similarity_score=score,
        source_label=label,
    )


def _labels(results):
    return [r.source_label for r in results]


# ---- balance_by_source ----


def test_second_document_above_the_floor_keeps_its_share():
    health = [_hit(0.70 - i * 0.01, "Global Health") for i in range(10)]
    stats = [_hit(0.49, "Triola"), _hit(0.47, "Triola"), _hit(0.46, "Triola")]

    out = balance_by_source(health + stats, top_k=8, per_source=2, min_similarity=0.45)

    assert len(out) == 8
    assert _labels(out).count("Triola") == 2
    assert _labels(out).count("Global Health") == 6
    # The two kept are the document's best, and the result stays score-ordered.
    assert {r.similarity_score for r in out if r.source_label == "Triola"} == {0.49, 0.47}
    assert [r.similarity_score for r in out] == sorted(
        (r.similarity_score for r in out), reverse=True
    )


def test_second_document_below_the_floor_gets_nothing():
    health = [_hit(0.70 - i * 0.01, "Global Health") for i in range(10)]
    stats = [_hit(0.44, "Triola"), _hit(0.40, "Triola")]

    out = balance_by_source(health + stats, top_k=8, per_source=2, min_similarity=0.45)

    assert _labels(out) == ["Global Health"] * 8


def test_single_document_is_the_plain_top_k():
    hits = [_hit(0.9 - i * 0.05, "Only book") for i in range(10)]

    out = balance_by_source(hits, top_k=8, per_source=2, min_similarity=0.45)

    assert out == hits[:8]


def test_document_already_in_the_top_k_changes_nothing():
    hits = [
        _hit(0.80, "A"),
        _hit(0.75, "B"),
        _hit(0.70, "A"),
        _hit(0.65, "B"),
        _hit(0.60, "A"),
    ]

    out = balance_by_source(hits, top_k=4, per_source=2, min_similarity=0.45)

    assert out == hits[:4]


def test_fewer_results_than_top_k_returns_them_all():
    hits = [_hit(0.6, "A"), _hit(0.5, "B")]

    out = balance_by_source(hits, top_k=8, per_source=2, min_similarity=0.45)

    assert out == hits


def test_zero_per_source_turns_balancing_off():
    health = [_hit(0.70 - i * 0.01, "Global Health") for i in range(10)]
    stats = [_hit(0.60, "Triola")]
    ranked = sorted(health + stats, key=lambda r: r.similarity_score, reverse=True)

    out = balance_by_source(health + stats, top_k=8, per_source=0, min_similarity=0.45)

    assert out == ranked[:8]


def test_chunks_without_a_document_are_never_reserved():
    named = [_hit(0.70 - i * 0.01, "Global Health") for i in range(10)]
    unnamed = [_hit(0.50, None), _hit(0.49, None)]

    out = balance_by_source(named + unnamed, top_k=8, per_source=2, min_similarity=0.45)

    assert _labels(out) == ["Global Health"] * 8


def test_same_name_in_another_collection_is_another_document():
    hits = [_hit(0.70 - i * 0.01, "Book") for i in range(10)]
    other = [_hit(0.50, "Book", source="legacy-collection")]

    out = balance_by_source(hits + other, top_k=8, per_source=2, min_similarity=0.45)

    assert other[0] in out


def test_short_slots_give_every_document_its_best_first():
    hits = [
        _hit(0.90, "A"),
        _hit(0.89, "A"),
        _hit(0.88, "A"),
        _hit(0.60, "B"),
        _hit(0.59, "B"),
        _hit(0.55, "C"),
    ]

    out = balance_by_source(hits, top_k=3, per_source=2, min_similarity=0.45)

    assert sorted(_labels(out)) == ["A", "B", "C"]


# ---- search() ----


@pytest.mark.asyncio
async def test_balanced_search_asks_for_per_document_candidates_and_balances():
    embeddings = AsyncMock()
    embeddings.generate_embeddings_batch = AsyncMock(return_value=[[1.0], [2.0]])
    retriever = SemanticRetriever(embeddings)
    health = [_hit(0.70 - i * 0.01, "Global Health") for i in range(8)]
    stats = [_hit(0.48, "Triola"), _hit(0.46, "Triola")]
    calls = []

    async def fake_search(embedding, top_k, min_similarity, filters, session, **kwargs):
        calls.append(kwargs)
        return health + stats if embedding[0] == 1.0 else health

    with (
        patch.object(retriever, "_perform_search", side_effect=fake_search),
        patch.object(retriever_module, "_source_balance_settings", return_value=(2, 0.45)),
    ):
        results = await retriever.search(
            ["requête", "query"], top_k=8, session=MagicMock(), balance_sources=True
        )

    assert calls == [{"per_source": 2, "source_min_similarity": 0.45}] * 2
    assert len(results) == 8
    assert _labels(results).count("Triola") == 2


@pytest.mark.asyncio
async def test_balancing_set_to_zero_falls_back_to_the_plain_search():
    embeddings = AsyncMock()
    embeddings.generate_embedding = AsyncMock(return_value=[1.0])
    retriever = SemanticRetriever(embeddings)
    hits = [_hit(0.6, "A")]
    perform = AsyncMock(return_value=hits)

    with (
        patch.object(retriever, "_perform_search", perform),
        patch.object(retriever_module, "_source_balance_settings", return_value=(0, 0.45)),
    ):
        results = await retriever.search("q", top_k=8, session=MagicMock(), balance_sources=True)

    assert results == hits
    assert perform.await_args.kwargs == {}


@pytest.mark.asyncio
async def test_search_for_module_balances_sources():
    retriever = SemanticRetriever(AsyncMock())

    with patch.object(retriever, "search", new=AsyncMock(return_value=[])) as search:
        await retriever.search_for_module(
            query="q", user_level=1, user_language="fr", books_sources={COLLECTION: []}
        )

    assert search.call_args.kwargs["balance_sources"] is True


@pytest.mark.asyncio
async def test_relaxed_fallback_pass_balances_sources_too():
    retriever = AsyncMock(spec=SemanticRetriever)
    retriever._build_module_filters = MagicMock(return_value={"level": {"$lte": 1}})
    retriever.search_for_module.return_value = []
    retriever.search.return_value = [MagicMock(spec=SearchResult)]

    await retrieve_with_fallback(
        retriever, MagicMock(id=uuid.uuid4()), {COLLECTION: []}, "q", "3.10", 1, "fr", AsyncMock()
    )

    assert retriever.search.call_args.kwargs["balance_sources"] is True


# ---- _perform_search SQL ----


def _session_capturing(statements):
    session = MagicMock()

    async def execute(statement):
        statements.append(statement)
        result = MagicMock()
        result.fetchall.return_value = []
        return result

    session.execute = execute
    return session


@pytest.mark.asyncio
async def test_perform_search_selects_each_documents_best_chunks():
    statements = []
    retriever = SemanticRetriever(AsyncMock())

    await retriever._perform_search(
        [0.1, 0.2],
        8,
        0.3,
        {"source": [COLLECTION]},
        _session_capturing(statements),
        per_source=2,
        source_min_similarity=0.45,
    )

    sql = str(statements[0])
    params = statements[0].compile().params
    assert "PARTITION BY source, document_name" in sql
    assert "LIMIT" not in sql
    assert params["per_source"] == 2
    assert params["source_min_similarity"] == 0.45
    assert params["limit"] == 8


@pytest.mark.asyncio
async def test_perform_search_without_balancing_is_the_plain_top_k():
    statements = []
    retriever = SemanticRetriever(AsyncMock())

    await retriever._perform_search(
        [0.1, 0.2], 8, 0.3, {"source": [COLLECTION]}, _session_capturing(statements)
    )

    sql = str(statements[0])
    params = statements[0].compile().params
    assert "PARTITION BY" not in sql
    assert "LIMIT :limit" in sql
    assert "per_source" not in params


# ---- settings ----


def test_settings_are_defined_with_the_code_defaults():
    per_source = DEFAULTS_BY_KEY[MIN_CHUNKS_PER_SOURCE_SETTING]
    min_similarity = DEFAULTS_BY_KEY[SOURCE_MIN_SIMILARITY_SETTING]
    assert (per_source.default, per_source.value_type) == (DEFAULT_MIN_CHUNKS_PER_SOURCE, "integer")
    assert (min_similarity.default, min_similarity.value_type) == (
        DEFAULT_SOURCE_MIN_SIMILARITY,
        "float",
    )


# ---- case-study query ----


@pytest.mark.asyncio
async def test_case_study_query_names_the_modules_method():
    service = CaseStudyGenerationService(
        claude_service=AsyncMock(spec=ClaudeService),
        semantic_retriever=AsyncMock(spec=SemanticRetriever),
    )
    module = Module(
        id=uuid.uuid4(),
        module_number=4,
        level=1,
        title_fr="Inférence statistique : intervalles de confiance et tests d'hypothèses",
        title_en="Statistical Inference: Confidence Intervals and Hypothesis Testing",
    )
    unit = ModuleUnit(
        id=uuid.uuid4(),
        module_id=module.id,
        unit_number="4.8",
        title_fr="Étude de cas — Couverture vaccinale en Côte d'Ivoire",
        title_en="Case Study — Vaccination Coverage Evaluation in Côte d'Ivoire",
        description_en="Assess whether coverage meets national targets.",
    )
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    result.scalar_one_or_none.return_value = unit
    session.execute = AsyncMock(return_value=result)

    query_en = await service._build_case_study_query(module, "4.8", "en", session)
    query_fr = await service._build_case_study_query(module, "4.8", "fr", session)

    assert query_en.startswith("Case Study — Vaccination Coverage")
    assert query_en.endswith("Statistical Inference: Confidence Intervals and Hypothesis Testing")
    assert "Assess whether coverage" in query_en
    assert query_fr.endswith(
        "Inférence statistique : intervalles de confiance et tests d'hypothèses"
    )

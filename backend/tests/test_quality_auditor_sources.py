"""The unit auditor searches the course's collection, like the generators (#2798)."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.domain.services.quality_agent_service import CourseQualityService


def _session(rag_collection_id):
    result = MagicMock()
    result.scalar_one_or_none.return_value = rag_collection_id
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    return session


@pytest.mark.asyncio
async def test_ai_course_searches_its_collection_not_pdf_names():
    module = SimpleNamespace(course_id=uuid.uuid4(), books_sources={"RDQA Guidelines 2010": []})
    sources = await CourseQualityService._resolve_books_sources(module, _session("c99a3cb0"))
    assert sources == {"c99a3cb0": []}


@pytest.mark.asyncio
async def test_legacy_course_keeps_its_books_sources():
    module = SimpleNamespace(course_id=uuid.uuid4(), books_sources={"donaldson": ["ch1"]})
    sources = await CourseQualityService._resolve_books_sources(module, _session(None))
    assert sources == {"donaldson": ["ch1"]}


@pytest.mark.asyncio
async def test_excerpts_are_retrieved_from_the_collection():
    retriever = MagicMock()
    retriever.search_for_module = AsyncMock(return_value=[])
    service = CourseQualityService(MagicMock(), retriever)
    gc = SimpleNamespace(
        id=uuid.uuid4(),
        content={"unit_title": "Data quality", "introduction": "Seven dimensions."},
        level=1,
        language="fr",
    )
    module = SimpleNamespace(course_id=uuid.uuid4(), books_sources={"Guide": []})

    await service._build_rag_excerpts(gc=gc, module=module, session=_session("col-1"))

    assert retriever.search_for_module.await_args.kwargs["books_sources"] == {"col-1": []}

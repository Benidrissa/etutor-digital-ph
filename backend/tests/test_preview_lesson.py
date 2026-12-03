"""The wizard's lesson preview builds a working lesson service (#2794)."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1 import admin_courses
from app.api.v1.content import get_lesson_service


def test_preview_uses_the_learner_lesson_service_dependency():
    import inspect

    param = inspect.signature(admin_courses.preview_lesson).parameters["service"]
    assert param.default.dependency is get_lesson_service


def test_lesson_service_dependency_builds_with_its_collaborators():
    service = get_lesson_service(claude_service=MagicMock(), semantic_retriever=MagicMock())
    assert service.claude_service is not None and service.semantic_retriever is not None


@pytest.mark.asyncio
async def test_preview_generates_with_the_request_settings():
    lesson = MagicMock()
    lesson.model_dump.return_value = {"unit_id": "1.1"}
    service = SimpleNamespace(get_or_generate_lesson=AsyncMock(return_value=lesson))
    user = SimpleNamespace(id=str(uuid.uuid4()))
    module_id = uuid.uuid4()

    with patch(
        "app.domain.services.citation_formatter.rewrite_response_citations",
        new_callable=AsyncMock,
    ):
        resp = await admin_courses.preview_lesson(
            course_id=uuid.uuid4(),
            module_id=module_id,
            unit_id="1.1",
            request=admin_courses.PreviewLessonRequest(language="en", country="SN", level=2),
            current_user=user,
            db=MagicMock(),
            service=service,
        )

    assert resp == {"unit_id": "1.1"}
    kwargs = service.get_or_generate_lesson.await_args.kwargs
    assert (kwargs["module_id"], kwargs["unit_id"]) == (module_id, "1.1")
    assert (kwargs["language"], kwargs["country"], kwargs["level"]) == ("en", "SN", 2)

"""Syllabus prompt truncation keeps every source and the objectives (#2780)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.domain.services.course_agent_service import (
    _SOURCE_SEPARATOR,
    CourseAgentService,
    _shrink_sections,
)


class TestShrinkSections:
    def test_every_section_keeps_its_head(self):
        sections = [f"### Book {i}\n" + "x" * 1_000 for i in range(4)]
        text = _SOURCE_SEPARATOR.join(sections)

        shrunk = _shrink_sections(text, excess_chars=2_000)

        parts = shrunk.split(_SOURCE_SEPARATOR)
        assert len(parts) == 4
        for i, part in enumerate(parts):
            assert part.startswith(f"### Book {i}")
        assert len(shrunk) <= len(text) - 2_000

    def test_sections_shrink_in_proportion(self):
        text = _SOURCE_SEPARATOR.join(["a" * 3_000, "b" * 1_000])

        big, small = _shrink_sections(text, excess_chars=2_000).split(_SOURCE_SEPARATOR)

        assert len(big) == 1_500
        assert len(small) == 500

    def test_no_excess_returns_text_unchanged(self):
        assert _shrink_sections("abc", 0) == "abc"


@pytest.mark.asyncio
async def test_truncated_prompt_keeps_objectives_and_last_source():
    sources = [f"### Source {i}\n" + "lorem ipsum " * 2_000 for i in range(3)]
    resource_text = _SOURCE_SEPARATOR.join(sources)

    captured: dict = {}

    async def _complete(**kwargs):
        captured["prompt"] = kwargs["messages"][0]["content"]
        return SimpleNamespace(
            tool_calls=[SimpleNamespace(input={"modules": [{"title_fr": "M1", "title_en": "M1"}]})],
            stop_reason="tool_use",
            text="",
        )

    provider = MagicMock()
    provider.complete = AsyncMock(side_effect=_complete)
    # A window small enough that the ~72k-char sources must be shortened.
    caps = {"context_window_tokens": 20_000, "max_output_tokens": 4_000, "chars_per_token": 4.0}
    cache = MagicMock()
    cache.get.side_effect = lambda key, default=None: default

    with (
        patch(
            "app.domain.services.course_agent_service.get_model_caps",
            return_value=caps,
        ),
        patch(
            "app.domain.services.course_agent_service.resolve_provider",
            return_value=provider,
        ),
        patch(
            "app.domain.services.platform_settings_service.SettingsCache.instance",
            return_value=cache,
        ),
    ):
        modules = await CourseAgentService().generate_course_structure(
            title_fr="Cours",
            title_en="Course",
            estimated_hours=10,
            resource_text=resource_text,
            objectives_json={"fr": ["Objectif unique XYZ"], "en": ["Unique objective XYZ"]},
        )

    assert modules[0]["title_en"] == "M1"
    prompt = captured["prompt"]
    assert "Unique objective XYZ" in prompt
    assert "### Source 2" in prompt  # the last source survives truncation
    assert len(prompt) < len(resource_text)

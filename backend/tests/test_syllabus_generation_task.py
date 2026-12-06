"""Unit tests for the syllabus generation Celery task (issue #876 fix).

Verifies that:
- Phase 3 DB save uses sync SQLAlchemy (no asyncio.run()) to avoid fork-pool deadlock
- Course-not-found returns a failed result dict without raising
- Successful generation returns the expected structure
"""

import uuid
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def sample_module_dicts():
    return [
        {
            "title_fr": "Introduction à la santé publique",
            "title_en": "Introduction to Public Health",
            "description_fr": "Les bases.",
            "description_en": "The basics.",
            "estimated_hours": 20,
            "bloom_level": "remember",
            "units": [
                {
                    "title_fr": "Unité 1",
                    "title_en": "Unit 1",
                    "description_fr": "Desc FR",
                    "description_en": "Desc EN",
                }
            ],
        }
    ]


class TestNormalizeModuleHours:
    """Unit tests for _normalize_module_hours — the deterministic reconciliation of
    per-module hours with the admin's target so the displayed course duration
    (SUM of module hours) matches it. See #2504.
    """

    @staticmethod
    def _hours(mods):
        return [m["estimated_hours"] for m in mods]

    def test_overshoot_rescaled_down_to_target(self):
        """8 modules summing to 23h are rescaled so they total exactly the 10h target."""
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 3} for _ in range(7)] + [{"estimated_hours": 2}]
        assert sum(self._hours(mods)) == 23

        _normalize_module_hours(mods, 10)

        assert sum(self._hours(mods)) == 10
        assert all(h >= 1 for h in self._hours(mods))

    def test_relative_weights_preserved(self):
        """A module the LLM judged longer stays longer after rescaling."""
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 30}, {"estimated_hours": 10}, {"estimated_hours": 10}]
        _normalize_module_hours(mods, 20)

        h = self._hours(mods)
        assert sum(h) == 20
        assert h[0] > h[1] and h[0] > h[2]

    def test_missing_hours_even_split(self):
        """When the LLM omits hours everywhere, the target is divided evenly."""
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{}, {}, {}, {}]
        _normalize_module_hours(mods, 20)

        assert self._hours(mods) == [5, 5, 5, 5]

    def test_already_on_target_is_idempotent(self):
        """Modules already summing to the target come out unchanged."""
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 4}, {"estimated_hours": 3}, {"estimated_hours": 3}]
        _normalize_module_hours(mods, 10)

        assert sum(self._hours(mods)) == 10

    def test_single_module_gets_full_target(self):
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 25}]
        _normalize_module_hours(mods, 8)

        assert self._hours(mods) == [8]

    def test_target_smaller_than_module_count_floors_at_one(self):
        """A 3h target across 5 modules can't go below 1h each → settles at 5h total."""
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 4} for _ in range(5)]
        _normalize_module_hours(mods, 3)

        h = self._hours(mods)
        assert all(v == 1 for v in h)
        assert sum(h) == 5  # cannot go below 1 per module

    def test_no_target_is_noop(self):
        from app.tasks.syllabus_generation import _normalize_module_hours

        mods = [{"estimated_hours": 7}, {"estimated_hours": 9}]
        _normalize_module_hours(mods, 0)

        assert self._hours(mods) == [7, 9]


class TestSyllabusGenerationTaskUnit:
    """Unit tests for generate_course_syllabus.

    We call .run() directly (not .apply()) to avoid needing a real Redis backend.
    .run() is the plain Python function; .update_state is patched to a no-op.
    """

    def _run(self, course_id, estimated_hours, **patches):
        """Call the task's underlying .run() with update_state mocked out."""
        from app.tasks.syllabus_generation import generate_course_syllabus

        with patch.object(generate_course_syllabus, "update_state", MagicMock()):
            return generate_course_syllabus.run(course_id, estimated_hours)

    def test_course_not_found_returns_failed_dict(self):
        """When asyncio.run returns None (course not found), task returns failed dict."""
        course_id = str(uuid.uuid4())
        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: default

        with (
            patch("asyncio.run", return_value=None),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 20)

        assert result["status"] == "failed"
        assert "not found" in result["error"].lower()
        assert result["modules_count"] == 0
        assert result["modules"] == []

    def test_phase3_uses_sync_db_not_asyncio(self, sample_module_dicts):
        """Phase 3 DB save must use sqlalchemy.create_engine (sync), not asyncio.run.

        asyncio.run() must be called exactly twice:
          1. _fetch_course  — async read course metadata
          2. _call_claude   — async Claude API call
        NOT a third time for the DB write phase.
        """
        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Santé Publique",
            "title_en": "Public Health",
            "description_fr": "",
            "description_en": "",
            "course_hours": 20,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_sync_engine = MagicMock()
        mock_sync_engine.dispose = MagicMock()

        asyncio_run_calls = []

        def track_asyncio_run(coro):
            asyncio_run_calls.append(getattr(coro, "__name__", repr(coro)))
            if len(asyncio_run_calls) == 1:
                return course_data
            return sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: default

        with (
            patch("asyncio.run", side_effect=track_asyncio_run),
            patch("pathlib.Path.exists", return_value=False),
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine) as mock_ce,
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 20)

        assert result["status"] == "complete"
        assert result["modules_count"] == 1

        assert mock_ce.call_count >= 1
        for call in mock_ce.call_args_list:
            engine_url_arg = call[0][0]
            assert "postgresql" in engine_url_arg
            assert "asyncpg" not in engine_url_arg, (
                "All create_engine calls must use the sync DB URL — no asyncpg driver"
            )
        assert mock_sync_engine.dispose.call_count >= 1

        assert len(asyncio_run_calls) == 2, (
            "asyncio.run should be called exactly twice (_fetch_course + _call_claude), "
            f"but was called {len(asyncio_run_calls)} time(s): {asyncio_run_calls}"
        )

    def test_saved_modules_match_claude_output(self, sample_module_dicts):
        """Result modules list must mirror Claude's module_dicts output."""
        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Épidémiologie",
            "title_en": "Epidemiology",
            "description_fr": "",
            "description_en": "",
            "course_hours": 30,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_sync_engine = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: default

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=False),
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 30)

        assert result["status"] == "complete"
        assert result["modules_count"] == len(sample_module_dicts)
        assert len(result["modules"]) == len(sample_module_dicts)
        assert result["modules"][0]["title_fr"] == sample_module_dicts[0]["title_fr"]
        assert result["modules"][0]["title_en"] == sample_module_dicts[0]["title_en"]
        assert result["modules"][0]["units_count"] == len(sample_module_dicts[0]["units"])

    def test_small_pdfs_bypass_summarization(self, sample_module_dicts):
        """PDFs under _CONTEXT_BUDGET_CHARS use raw text — summarize_pdfs_sync is NOT called."""
        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Test",
            "title_en": "Test",
            "description_fr": "",
            "description_en": "",
            "course_hours": 10,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute.return_value.scalars.return_value.all.return_value = []
        mock_sync_engine = MagicMock()

        small_pdf_text = "x" * 1000
        mock_fitz_doc = MagicMock()
        mock_fitz_doc.get_toc.return_value = []
        mock_fitz_doc.__iter__ = MagicMock(
            return_value=iter([MagicMock(get_text=MagicMock(return_value=small_pdf_text))])
        )
        mock_fitz_doc.close = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: default

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=True),
            patch(
                "pathlib.Path.glob",
                return_value=[MagicMock(stem="test_pdf", __str__=lambda s: "test.pdf")],
            ),
            patch("fitz.open", return_value=mock_fitz_doc),
            patch("app.ai.pdf_summarizer.summarize_pdfs_sync") as mock_summarize,
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 10)

        mock_summarize.assert_not_called()
        assert result["status"] == "complete"

    def test_large_pdfs_use_summarization(self, sample_module_dicts):
        """PDFs over context budget trigger summarize_pdfs_sync."""
        _CONTEXT_BUDGET_CHARS = 400_000

        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Test",
            "title_en": "Test",
            "description_fr": "",
            "description_en": "",
            "course_hours": 10,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        # Return empty list for existing resources AND None for dedup lookup
        mock_session.execute.return_value.scalars.return_value.all.return_value = []
        mock_session.execute.return_value.scalar_one_or_none.return_value = None
        mock_sync_engine = MagicMock()

        large_pdf_text = "x" * (_CONTEXT_BUDGET_CHARS + 1)
        mock_fitz_doc = MagicMock()
        mock_fitz_doc.get_toc.return_value = []
        mock_fitz_doc.__iter__ = MagicMock(
            return_value=iter([MagicMock(get_text=MagicMock(return_value=large_pdf_text))])
        )
        mock_fitz_doc.close = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: (
            _CONTEXT_BUDGET_CHARS if key == "syllabus-context-budget-chars" else default
        )

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=True),
            patch(
                "pathlib.Path.glob",
                return_value=[MagicMock(stem="large_pdf", __str__=lambda s: "large.pdf")],
            ),
            patch("fitz.open", return_value=mock_fitz_doc),
            patch(
                "app.ai.pdf_summarizer.summarize_pdfs_sync", return_value=["summary text"]
            ) as mock_summarize,
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 10)

        mock_summarize.assert_called_once()
        assert result["status"] == "complete"

    def test_sync_engine_disposed_on_db_error(self, sample_module_dicts):
        """sync_engine.dispose() must be called even if session.commit() raises."""
        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Test",
            "title_en": "Test",
            "description_fr": "",
            "description_en": "",
            "course_hours": 10,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.commit.side_effect = RuntimeError("DB commit failed")
        mock_sync_engine = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: default

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=False),
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
            pytest.raises(RuntimeError, match="DB commit failed"),
        ):
            self._run(course_id, 10)

        assert mock_sync_engine.dispose.call_count >= 1

    def test_summary_reused_from_same_resource(self, sample_module_dicts):
        """If a resource already has summary_text, summarize_pdfs_sync is NOT called."""
        _CONTEXT_BUDGET_CHARS = 100

        course_id = str(uuid.uuid4())
        course_data = {
            "title_fr": "Test",
            "title_en": "Test",
            "description_fr": "",
            "description_en": "",
            "course_hours": 10,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_resource = MagicMock()
        mock_resource.raw_text = "x" * (_CONTEXT_BUDGET_CHARS + 1)
        mock_resource.toc_json = []
        mock_resource.filename = "existing_pdf"
        mock_resource.summary_text = "cached summary"
        mock_resource.summary_model = "claude-sonnet-4-6"
        mock_resource.content_hash = "abc123"
        mock_resource.id = uuid.uuid4()

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute.return_value.scalars.return_value.all.return_value = [mock_resource]
        mock_session.execute.return_value.scalar_one_or_none.return_value = None
        mock_sync_engine = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: (
            _CONTEXT_BUDGET_CHARS if key == "syllabus-context-budget-chars" else default
        )

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=False),
            patch("app.ai.pdf_summarizer.summarize_pdfs_sync") as mock_summarize,
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 10)

        mock_summarize.assert_not_called()
        assert result["status"] == "complete"

    def test_summary_reused_from_other_course_by_hash(self, sample_module_dicts):
        """If another CourseResource with same hash has a summary, it is reused — zero API call."""
        _CONTEXT_BUDGET_CHARS = 100

        course_id = str(uuid.uuid4())
        other_course_id = uuid.uuid4()
        course_data = {
            "title_fr": "Test",
            "title_en": "Test",
            "description_fr": "",
            "description_en": "",
            "course_hours": 10,
            "rag_collection_id": None,
            "domain_slugs": [],
            "level_slugs": [],
            "audience_slugs": [],
        }

        mock_resource = MagicMock()
        mock_resource.raw_text = "x" * (_CONTEXT_BUDGET_CHARS + 1)
        mock_resource.toc_json = []
        mock_resource.filename = "some_pdf"
        mock_resource.summary_text = None
        mock_resource.summary_model = None
        mock_resource.content_hash = "deabc123"
        mock_resource.id = uuid.uuid4()

        existing_with_summary = MagicMock()
        existing_with_summary.summary_text = "reused summary from other course"
        existing_with_summary.summary_model = "claude-sonnet-4-6"
        existing_with_summary.course_id = other_course_id

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute.return_value.scalars.return_value.all.return_value = [mock_resource]
        mock_session.execute.return_value.scalar_one_or_none.return_value = existing_with_summary
        mock_sync_engine = MagicMock()

        call_count = 0

        def mock_run(coro):
            nonlocal call_count
            call_count += 1
            return course_data if call_count == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = lambda key, default=None: (
            _CONTEXT_BUDGET_CHARS if key == "syllabus-context-budget-chars" else default
        )

        with (
            patch("asyncio.run", side_effect=mock_run),
            patch("pathlib.Path.exists", return_value=False),
            patch("app.ai.pdf_summarizer.summarize_pdfs_sync") as mock_summarize,
            patch("sqlalchemy.create_engine", return_value=mock_sync_engine),
            patch("sqlalchemy.orm.Session", return_value=mock_session),
            patch(
                "app.domain.services.platform_settings_service.SettingsCache.instance",
                return_value=mock_cache,
            ),
        ):
            result = self._run(course_id, 10)

        mock_summarize.assert_not_called()
        assert result["status"] == "complete"


def _course_data():
    return {
        "title_fr": "Test",
        "title_en": "Test",
        "description_fr": "",
        "description_en": "",
        "course_hours": 10,
        "rag_collection_id": None,
        "domain_slugs": [],
        "level_slugs": [],
        "audience_slugs": [],
    }


def _resource(filename, raw_text, *, summary=None, content_hash=None, status="done"):
    res = MagicMock()
    res.id = uuid.uuid4()
    res.filename = filename
    res.raw_text = raw_text
    res.toc_json = []
    res.summary_text = summary
    res.summary_status = "complete" if summary else None
    res.content_hash = content_hash
    res.extraction_status = status
    return res


def _syllabus_context(mock_session) -> str:
    """The resource_text the task saved as courses.syllabus_context."""
    for call in mock_session.execute.call_args_list:
        params = call.args[1] if len(call.args) > 1 else {}
        if isinstance(params, dict) and "ctx" in params:
            return params["ctx"]
    raise AssertionError("syllabus_context was not saved")


class TestSyllabusSourceInput:
    """#2780 — the syllabus sees every source, each with its own summary."""

    def _run(self, mock_session, sample_module_dicts, cache_get, extra_patches=()):
        from contextlib import ExitStack

        from app.tasks.syllabus_generation import generate_course_syllabus

        calls = {"n": 0}

        def mock_run(coro):
            coro.close()
            calls["n"] += 1
            return _course_data() if calls["n"] == 1 else sample_module_dicts

        mock_cache = MagicMock()
        mock_cache.get.side_effect = cache_get
        update_state = MagicMock()
        with ExitStack() as stack:
            stack.enter_context(patch("asyncio.run", side_effect=mock_run))
            stack.enter_context(patch("pathlib.Path.exists", return_value=False))
            stack.enter_context(patch("sqlalchemy.create_engine", return_value=MagicMock()))
            stack.enter_context(patch("sqlalchemy.orm.Session", return_value=mock_session))
            stack.enter_context(
                patch(
                    "app.domain.services.platform_settings_service.SettingsCache.instance",
                    return_value=mock_cache,
                )
            )
            stack.enter_context(
                patch.object(generate_course_syllabus, "update_state", update_state)
            )
            for p in extra_patches:
                stack.enter_context(p)
            result = generate_course_syllabus.run(str(uuid.uuid4()), 10)
        return result, update_state

    @staticmethod
    def _session(resource_batches):
        session = MagicMock()
        session.__enter__ = MagicMock(return_value=session)
        session.__exit__ = MagicMock(return_value=False)
        session.execute.return_value.scalars.return_value.all.side_effect = resource_batches
        session.execute.return_value.scalar_one_or_none.return_value = None
        return session

    def test_text_less_resource_does_not_shift_summaries(self, sample_module_dicts):
        scan = _resource("scan", "")
        book_b = _resource("book_b", "b" * 200, summary="SUMMARY OF B", content_hash="hb")
        book_c = _resource("book_c", "c" * 200, content_hash="hc")
        session = self._session([[scan, book_b, book_c]])

        def fake_summarize(entries, **kwargs):
            return [f"SUMMARY FROM {entries[0][0]}"]

        budget = 100
        result, _ = self._run(
            session,
            sample_module_dicts,
            lambda key, default=None: budget if key == "syllabus-context-budget-chars" else default,
            extra_patches=(
                patch("app.ai.pdf_summarizer.summarize_pdfs_sync", side_effect=fake_summarize),
            ),
        )

        assert result["status"] == "complete"
        context = _syllabus_context(session)
        assert "### book b\nSUMMARY OF B" in context
        assert "### book c\nSUMMARY FROM book c" in context
        # Summaries land on their own rows.
        assert book_c.summary_text == "SUMMARY FROM book c"
        assert book_b.summary_text == "SUMMARY OF B"
        assert scan.summary_text is None

    def test_waits_for_pending_extraction_before_reading_sources(self, sample_module_dicts):
        pending = _resource("late_upload", "", status="pending")
        done = _resource("late_upload", "text of the late upload")
        session = self._session([[pending], [done]])

        with patch("time.sleep") as sleep:
            result, update_state = self._run(
                session,
                sample_module_dicts,
                lambda key, default=None: default,
            )

        assert result["status"] == "complete"
        sleep.assert_called_once()
        steps = [c.kwargs.get("meta", {}).get("step") for c in update_state.call_args_list]
        assert "extracting_text" in steps
        assert "text of the late upload" in _syllabus_context(session)

    def test_failed_summary_falls_back_to_the_start_of_the_text(self, sample_module_dicts):
        book_a = _resource("book_a", "TABLE OF CONTENTS A " + "a" * 300, content_hash="ha")
        book_b = _resource("book_b", "b" * 300, content_hash="hb")
        session = self._session([[book_a, book_b]])

        def fake_summarize(entries, **kwargs):
            if entries[0][0] == "book a":
                raise RuntimeError("provider down")
            return [f"SUMMARY FROM {entries[0][0]}"]

        budget = 100
        result, _ = self._run(
            session,
            sample_module_dicts,
            lambda key, default=None: budget if key == "syllabus-context-budget-chars" else default,
            extra_patches=(
                patch("app.ai.pdf_summarizer.summarize_pdfs_sync", side_effect=fake_summarize),
            ),
        )

        assert result["status"] == "complete"
        context = _syllabus_context(session)
        # book a is present with the start of its own text (its share: 100 // 2)
        assert "### book a\nTABLE OF CONTENTS A " + "a" * 30 in context
        assert "### book b\nSUMMARY FROM book b" in context
        assert book_a.summary_text is None  # a fallback excerpt is not saved as a summary


class TestSmallSourcesKeptRaw:
    """#2792 — sources that fit their share of the budget aren't summarized."""

    def test_fair_share_allocation(self):
        from app.tasks.syllabus_generation import _sources_kept_raw

        # Staging test course: RDQA, M&E guide, WHO guideline vs a 400k budget.
        assert _sources_kept_raw([46_444, 101_401, 425_907], 400_000) == {0, 1}
        assert _sources_kept_raw([500, 500], 900) == set()
        assert _sources_kept_raw([1_000, 10], 500) == {1}
        assert _sources_kept_raw([], 500) == set()

    def test_small_source_goes_in_raw_and_only_the_large_one_is_summarized(
        self, sample_module_dicts
    ):
        small = _resource("handout", "SMALL SOURCE TEXT " * 2)  # 36 chars
        large = _resource("textbook", "L" * 300, content_hash="hl")
        session = TestSyllabusSourceInput._session([[small, large]])
        summarized = []

        def fake_summarize(entries, **kwargs):
            summarized.append(entries[0][0])
            return [f"SUMMARY FROM {entries[0][0]}"]

        result, _ = TestSyllabusSourceInput()._run(
            session,
            sample_module_dicts,
            lambda key, default=None: 200 if key == "syllabus-context-budget-chars" else default,
            extra_patches=(
                patch("app.ai.pdf_summarizer.summarize_pdfs_sync", side_effect=fake_summarize),
            ),
        )

        assert result["status"] == "complete"
        assert summarized == ["textbook"]
        context = _syllabus_context(session)
        assert "### handout\nSMALL SOURCE TEXT SMALL SOURCE TEXT" in context
        assert "### textbook\nSUMMARY FROM textbook" in context
        assert small.summary_text is None  # raw text isn't stored as a summary

    def test_a_summary_longer_than_its_source_is_replaced_by_the_source(self, sample_module_dicts):
        a = _resource("a", "A" * 150, summary="LONG " * 80, content_hash="ha")  # 400 chars
        b = _resource("b", "B" * 150, summary="short b", content_hash="hb")
        session = TestSyllabusSourceInput._session([[a, b]])

        result, _ = TestSyllabusSourceInput()._run(
            session,
            sample_module_dicts,
            lambda key, default=None: 200 if key == "syllabus-context-budget-chars" else default,
            extra_patches=(patch("app.ai.pdf_summarizer.summarize_pdfs_sync"),),
        )

        assert result["status"] == "complete"
        context = _syllabus_context(session)
        assert "### a\n" + "A" * 150 in context
        assert "### b\nshort b" in context

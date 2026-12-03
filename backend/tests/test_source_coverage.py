"""Every source a course is given is either used or flagged (#2787)."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1 import admin_courses
from app.tasks import rag_indexation

# ---- files that arrive while an indexation runs ----


def test_files_added_during_run_lists_pdfs_the_run_did_not_know(tmp_path, monkeypatch):
    course_id = str(uuid.uuid4())
    course_dir = tmp_path / course_id
    course_dir.mkdir()
    for name in ("a.pdf", "b.pdf", "notes.txt"):
        (course_dir / name).write_bytes(b"%PDF")
    monkeypatch.setattr(rag_indexation, "UPLOAD_DIR", tmp_path)

    assert rag_indexation.files_added_during_run(course_id, {"known_files": ["a.pdf"]}) == ["b.pdf"]
    assert rag_indexation.files_added_during_run(course_id, {"known_files": []}) == [
        "a.pdf",
        "b.pdf",
    ]
    assert rag_indexation.files_added_during_run(course_id, None) == ["a.pdf", "b.pdf"]
    assert rag_indexation.files_added_during_run(None, None) == []


class TestOnSuccessFollowUp:
    def _task(self):
        return rag_indexation.index_course_resources

    def test_late_files_get_their_own_run_and_course_stays_indexing(self):
        with (
            patch.object(rag_indexation, "files_added_during_run", return_value=["late.pdf"]),
            patch.object(rag_indexation, "dispatch_follow_up", return_value="next") as follow,
            patch.object(rag_indexation, "finalize_indexation_state") as finalize,
        ):
            self._task().on_success({}, "task-1", ("course-1", "rag-1"), {})

        follow.assert_called_once_with("course-1", "rag-1", "task-1", ["late.pdf"])
        finalize.assert_not_called()

    def test_no_late_files_finalizes_as_before(self):
        with (
            patch.object(rag_indexation, "files_added_during_run", return_value=[]),
            patch.object(rag_indexation, "dispatch_follow_up") as follow,
            patch.object(rag_indexation, "finalize_indexation_state") as finalize,
        ):
            self._task().on_success({}, "task-1", ("course-1", "rag-1"), {})

        follow.assert_not_called()
        finalize.assert_called_once_with("course-1", transition=("indexing", "indexed"))

    def test_finalizes_when_the_follow_up_is_not_started(self):
        with (
            patch.object(rag_indexation, "files_added_during_run", return_value=["late.pdf"]),
            patch.object(rag_indexation, "dispatch_follow_up", return_value=None),
            patch.object(rag_indexation, "finalize_indexation_state") as finalize,
        ):
            self._task().on_success({}, "task-1", ("course-1", "rag-1"), {})

        finalize.assert_called_once_with("course-1", transition=("indexing", "indexed"))


class TestDispatchFollowUp:
    @staticmethod
    def _db(rowcount: int):
        session = MagicMock()
        session.__enter__ = MagicMock(return_value=session)
        session.__exit__ = MagicMock(return_value=False)
        session.execute.return_value.rowcount = rowcount
        return session

    def test_dispatches_only_the_late_files_when_still_owner(self):
        session = self._db(rowcount=1)
        with (
            patch("sqlalchemy.create_engine"),
            patch("sqlalchemy.orm.Session", return_value=session),
            patch.object(rag_indexation.index_course_resources, "apply_async") as apply,
        ):
            new_id = rag_indexation.dispatch_follow_up("c1", "rag-1", "old", ["late.pdf"])

        assert new_id is not None
        params = session.execute.call_args.args[1]
        assert params == {"new": new_id, "cid": "c1", "old": "old"}
        # Only the pointer decides: creation_step is often 'generating' by now.
        assert "creation_step" not in str(session.execute.call_args.args[0])
        apply.assert_called_once_with(
            args=["c1", "rag-1"], kwargs={"only_files": ["late.pdf"]}, task_id=new_id
        )

    def test_nothing_dispatched_when_the_admin_restarted_or_cancelled(self):
        with (
            patch("sqlalchemy.create_engine"),
            patch("sqlalchemy.orm.Session", return_value=self._db(rowcount=0)),
            patch.object(rag_indexation.index_course_resources, "apply_async") as apply,
        ):
            assert rag_indexation.dispatch_follow_up("c1", "rag-1", "old", ["x.pdf"]) is None

        apply.assert_not_called()


def test_only_files_restricts_the_run_and_reports_every_known_file(tmp_path, monkeypatch):
    course_id = str(uuid.uuid4())
    (tmp_path / course_id).mkdir()
    (tmp_path / course_id / "early.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(rag_indexation, "UPLOAD_DIR", tmp_path)
    session = MagicMock()
    session.__enter__ = MagicMock(return_value=session)
    session.__exit__ = MagicMock(return_value=False)
    session.execute.return_value.scalars.return_value.all.return_value = []

    task = rag_indexation.index_course_resources
    with (
        patch("sqlalchemy.create_engine"),
        patch("sqlalchemy.orm.Session", return_value=session),
        patch.object(task, "update_state"),
    ):
        result = task.run(course_id, "rag-1", only_files=["not-there.pdf"])

    # Nothing to index for this run, but it knew about early.pdf.
    assert result["status"] == "failed"
    assert result["known_files"] == ["early.pdf"]


# ---- sources with no text (scanned PDFs) ----


@pytest.mark.parametrize(
    ("raw_text", "expected"),
    [
        (None, False),
        ("", False),
        ("TABLE OF CONTENTS:\nChapter 1\nChapter 2\n\nCONTENT:\n", False),
        ("TABLE OF CONTENTS:\nChapter 1\n\nCONTENT:\n" + "word " * 100, True),
        ("Scanned by CamScanner", False),
        ("word " * 100, True),
    ],
)
def test_has_body_text(raw_text, expected):
    assert admin_courses._has_body_text(raw_text) is expected


class _Result:
    def __init__(self, *, scalar=None, scalars_all=None, rows=None):
        self._scalar, self._scalars_all, self._rows = scalar, scalars_all, rows

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        inner = MagicMock()
        inner.all.return_value = self._scalars_all
        return inner

    def all(self):
        return self._rows


@pytest.mark.asyncio
async def test_scanned_source_is_reported_as_text_less_not_unindexed(tmp_path, monkeypatch):
    course_id = uuid.uuid4()
    when = datetime(2026, 12, 3, tzinfo=UTC)
    book = SimpleNamespace(
        id=uuid.uuid4(),
        filename="book",
        parent_filename=None,
        raw_text="word " * 500,
        char_count=2500,
        extraction_status="done",
        extracted_at=when,
    )
    scan = SimpleNamespace(
        id=uuid.uuid4(),
        filename="scan",
        parent_filename=None,
        raw_text="TABLE OF CONTENTS:\nPart 1\n\nCONTENT:\n",
        char_count=36,
        extraction_status="done",
        extracted_at=when,
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                _Result(scalar=SimpleNamespace(id=course_id, rag_collection_id="rag-1")),
                _Result(scalars_all=[book, scan]),
                _Result(rows=[(book.id, 7)]),
            ]
        )
    )
    monkeypatch.setattr(admin_courses, "UPLOAD_DIR", tmp_path)

    resp = await admin_courses.list_course_resources(course_id=course_id, current_user=None, db=db)

    by_name = {f["name"]: f for f in resp["files"]}
    assert by_name["book.pdf"]["has_text"] is True
    assert by_name["book.pdf"]["indexed"] is True
    assert by_name["scan.pdf"]["has_text"] is False
    # Re-indexing can't help a scanned PDF, so it isn't an "unindexed" source.
    assert by_name["scan.pdf"]["indexed"] is None

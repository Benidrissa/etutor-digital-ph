"""Course slugs built from the course title (#2817).

The database is a mock: each ``execute`` returns the next prepared result.
"""

from __future__ import annotations

import importlib.util
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.v1 import admin_courses
from app.api.v1.admin_courses import UpdateCourseRequest, update_course
from app.domain.models.course import Course, CourseSlugAlias
from app.domain.services.course_slug_service import (
    FALLBACK_SLUG,
    SLUG_MAX_LENGTH,
    change_course_slug,
    course_slug_title,
    find_course_by_slug,
    refresh_draft_slug,
    slugify_title,
    unique_course_slug,
)

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "rename_placeholder_course_slugs.py"
_spec = importlib.util.spec_from_file_location("rename_placeholder_course_slugs", _SCRIPT)
rename_script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rename_script
_spec.loader.exec_module(rename_script)


def _result(*, scalars: list | None = None, one=None) -> MagicMock:
    result = MagicMock()
    result.scalars.return_value.all.return_value = scalars or []
    result.scalar_one_or_none.return_value = one
    return result


def _db(*results: MagicMock) -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.add = MagicMock()
    return db


def _course(slug: str, title_fr: str, title_en: str, *, published: bool = False) -> Course:
    return Course(
        id=uuid.uuid4(),
        slug=slug,
        title_fr=title_fr,
        title_en=title_en,
        languages="fr,en",
        status="published" if published else "draft",
        published_at=datetime.now(UTC) if published else None,
    )


# ── slugify_title ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        # Real staging titles that sit behind new-course-ai-N today.
        (
            "Santé publique en Afrique de l'Ouest : méthodes avancées et analyse des données",
            "sante-publique-en-afrique-de-l-ouest-methodes-avancees",
        ),
        (
            "Assurer la qualité des données MEAL : maîtriser l'outil RDQA",
            "assurer-la-qualite-des-donnees-meal-maitriser-l-outil-rdqa",
        ),
        (
            "The Young Scientist's Toolkit: Thinking Clearly from Ages 7 to 12",
            "the-young-scientists-toolkit-thinking-clearly-from-ages-7",
        ),
        ("Éthique des affaires", "ethique-des-affaires"),
        # Curly apostrophe, "qu'" elision, ligature.
        ("Système de santé en Côte d’Ivoire", "systeme-de-sante-en-cote-d-ivoire"),
        ("Qu'est-ce que le cœur ?", "qu-est-ce-que-le-coeur"),
        ("New course (AI)", "new-course-ai"),
    ],
)
def test_slugify_title(title: str, slug: str) -> None:
    assert slugify_title(title) == slug


def test_slug_is_cut_on_a_word_boundary() -> None:
    title = "Public Health in West Africa: Advanced Methods and Data-Driven Decision Making"
    slug = slugify_title(title)
    assert len(slug) <= SLUG_MAX_LENGTH
    assert slug == "public-health-in-west-africa-advanced-methods-and-data"


def test_slug_does_not_end_in_a_small_word() -> None:
    assert slugify_title("Data and", max_length=60) == "data"
    assert slugify_title("Introduction à la statistique", max_length=18) == "introduction"


def test_single_word_longer_than_max_is_cut() -> None:
    assert slugify_title("a" * 80) == "a" * SLUG_MAX_LENGTH


@pytest.mark.parametrize("title", ["", None, "   ", "!!! ???", "Санитария"])
def test_title_without_latin_letters_gives_fallback(title: str | None) -> None:
    assert slugify_title(title) == FALLBACK_SLUG


# ── course_slug_title ────────────────────────────────────────────────


def test_slug_title_uses_the_first_language() -> None:
    assert course_slug_title("Santé", "Health", "fr,en") == "Santé"
    assert course_slug_title("Santé", "Health", "en,fr") == "Health"
    assert course_slug_title("Santé", "Health", "en") == "Health"


def test_slug_title_falls_back_to_the_other_title() -> None:
    assert course_slug_title("", "Health", "fr,en") == "Health"
    assert course_slug_title("Santé", "  ", "en") == "Santé"
    assert course_slug_title("Santé", "Health", None) == "Santé"
    assert course_slug_title(None, None, "fr,en") == ""


# ── unique_course_slug ───────────────────────────────────────────────


async def test_unique_slug_keeps_a_free_base() -> None:
    db = _db(_result(scalars=["sante-2"]))
    assert await unique_course_slug(db, "sante") == "sante"


async def test_unique_slug_numbers_a_taken_base() -> None:
    db = _db(_result(scalars=["sante"]))
    assert await unique_course_slug(db, "sante") == "sante-2"

    db = _db(_result(scalars=["sante", "sante-2", "sante-4"]))
    assert await unique_course_slug(db, "sante") == "sante-3"


async def test_unique_slug_counts_old_slugs_and_frees_the_course_own() -> None:
    course_id = uuid.uuid4()
    db = _db(_result(scalars=[]))
    await unique_course_slug(db, "sante", course_id)
    sql = str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "course_slug_aliases" in sql
    assert f"courses.id != '{course_id.hex}'" in sql or f"courses.id != '{course_id}'" in sql


# ── change_course_slug ───────────────────────────────────────────────


async def test_change_slug_keeps_the_old_one_when_asked() -> None:
    course = _course("new-course-ai-8", "Santé", "Health", published=True)
    db = _db(_result())
    await change_course_slug(db, course, "sante", keep_old=True)
    assert course.slug == "sante"
    alias = db.add.call_args.args[0]
    assert isinstance(alias, CourseSlugAlias)
    assert (alias.slug, alias.course_id) == ("new-course-ai-8", course.id)


async def test_change_slug_without_keeping_the_old_one() -> None:
    course = _course("nouveau-cours-ai", "Santé", "Health")
    db = _db(_result())
    await change_course_slug(db, course, "sante", keep_old=False)
    assert course.slug == "sante"
    db.add.assert_not_called()


async def test_change_to_the_same_slug_does_nothing() -> None:
    course = _course("sante", "Santé", "Health")
    db = _db()
    await change_course_slug(db, course, "sante", keep_old=True)
    db.execute.assert_not_awaited()
    db.add.assert_not_called()


# ── refresh_draft_slug ───────────────────────────────────────────────


async def test_draft_slug_follows_the_title() -> None:
    course = _course("nouveau-cours-ai-3", "Éthique des affaires", "Business Ethics")
    db = _db(_result(scalars=[]), _result())
    await refresh_draft_slug(db, course)
    assert course.slug == "ethique-des-affaires"
    db.add.assert_not_called()


async def test_published_slug_does_not_follow_the_title() -> None:
    course = _course("ethique-des-affaires", "Éthique et RSE", "Ethics and CSR", published=True)
    db = _db()
    await refresh_draft_slug(db, course)
    assert course.slug == "ethique-des-affaires"
    db.execute.assert_not_awaited()


async def test_published_course_without_published_at_keeps_its_slug() -> None:
    # seed_e2e_users.py creates published courses without published_at.
    course = _course("e2e-published-course", "E2E", "E2E")
    course.status = "published"
    db = _db()
    await refresh_draft_slug(db, course)
    assert course.slug == "e2e-published-course"
    db.execute.assert_not_awaited()


# ── PATCH /admin/courses/{id} ────────────────────────────────────────


@pytest.fixture
def stub_response(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make update_course return the course's slug instead of a full response."""
    monkeypatch.setattr(admin_courses, "_fetch_image_count", AsyncMock(return_value=0))
    monkeypatch.setattr(admin_courses, "_course_to_response", lambda course, **_: course.slug)


async def _patch(course: Course, db: AsyncMock, **fields) -> str:
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    return await update_course(course.id, UpdateCourseRequest(**fields), MagicMock(), db)


async def test_patching_a_draft_title_renames_its_slug(stub_response: None) -> None:
    course = _course("nouveau-cours-ai-3", "Nouveau cours (AI)", "New course (AI)")
    db = _db(_result(one=course), _result(scalars=[]), _result())
    slug = await _patch(course, db, title_fr="Éthique des affaires", title_en="Business Ethics")
    assert slug == course.slug == "ethique-des-affaires"


async def test_patching_a_published_title_keeps_its_slug(stub_response: None) -> None:
    course = _course(
        "ethique-des-affaires", "Éthique des affaires", "Business Ethics", published=True
    )
    db = _db(_result(one=course))
    slug = await _patch(course, db, title_fr="Éthique et RSE")
    assert slug == "ethique-des-affaires"
    assert db.execute.await_count == 1


async def test_patching_other_fields_keeps_the_draft_slug(stub_response: None) -> None:
    course = _course("nouveau-cours-ai-3", "Nouveau cours (AI)", "New course (AI)")
    db = _db(_result(one=course))
    slug = await _patch(course, db, estimated_hours=12)
    assert slug == "nouveau-cours-ai-3"
    assert db.execute.await_count == 1


# ── find_course_by_slug ──────────────────────────────────────────────


async def test_find_by_current_slug() -> None:
    course = _course("sante", "Santé", "Health")
    db = _db(_result(one=course))
    assert await find_course_by_slug(db, "sante") is course
    assert db.execute.await_count == 1


async def test_find_by_old_slug() -> None:
    course = _course("sante", "Santé", "Health")
    db = _db(_result(one=None), _result(one=course))
    assert await find_course_by_slug(db, "new-course-ai-8") is course


async def test_find_unknown_slug() -> None:
    db = _db(_result(one=None), _result(one=None))
    assert await find_course_by_slug(db, "nope") is None


# ── scripts/rename_placeholder_course_slugs.py ───────────────────────


async def test_rename_script_renames_placeholders_and_keeps_old_slugs() -> None:
    renamed_course = _course(
        "new-course-ai-8",
        "Santé publique en Afrique de l'Ouest",
        "Public Health in West Africa",
        published=True,
    )
    untitled_course = _course("new-course-ai-9", "Nouveau cours (AI)", "New course (AI)")
    db = _db(
        _result(scalars=[renamed_course, untitled_course]),  # placeholder courses
        _result(scalars=[]),  # slugs taken
        _result(),  # drop own alias
    )
    db.flush = AsyncMock()

    renamed = await rename_script.rename(db)

    assert renamed == [("new-course-ai-8", "sante-publique-en-afrique-de-l-ouest")]
    assert renamed_course.slug == "sante-publique-en-afrique-de-l-ouest"
    assert untitled_course.slug == "new-course-ai-9"
    assert db.add.call_args.args[0].slug == "new-course-ai-8"

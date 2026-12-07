"""Course URL slugs built from the course title (#2817).

A course's slug follows its title until the course is first published; after
that it is fixed. A slug a course gives up once published is kept in
``course_slug_aliases``: old links still resolve to the course, and no other
course can take that slug.
"""

from __future__ import annotations

import re
import unicodedata
import uuid

from sqlalchemy import delete, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.course import Course, CourseSlugAlias

SLUG_MAX_LENGTH = 60
FALLBACK_SLUG = "course"

# Dropped from the end of a slug, mostly after a cut at SLUG_MAX_LENGTH, so a
# slug does not end in "-et" or "-of-the".
_TRAILING_STOPWORDS = frozenset(
    {
        # French
        "a", "au", "aux", "avec", "d", "dans", "de", "des", "du", "en", "et", "l",
        "la", "le", "les", "ou", "par", "pour", "sur", "un", "une",
        # English
        "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on",
        "or", "the", "to", "with",
    }
)  # fmt: skip

# Letters NFKD does not split into an ASCII letter plus an accent.
_LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss", "ø": "o", "đ": "d", "ł": "l"})
# A French elision keeps its letter as a word: "l'Ouest" -> "l-ouest".
_ELISION_RE = re.compile(r"\b(qu|[a-z])['’‘`]")
# Any other apostrophe just goes: "Scientist's" -> "scientists".
_APOSTROPHE_RE = re.compile(r"['’‘`]")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_title(title: str | None, max_length: int = SLUG_MAX_LENGTH) -> str:
    """An ASCII, lowercase, hyphenated slug of ``title``, at most ``max_length`` long.

    It is cut on a word boundary and never ends in a small word such as "et" or
    "of". A title with no Latin letters or digits gives ``FALLBACK_SLUG``.
    """
    text = (title or "").lower().translate(_LIGATURES)
    text = _ELISION_RE.sub(r"\1-", text)
    text = _APOSTROPHE_RE.sub("", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    words = [w for w in _NON_SLUG_RE.split(text) if w]
    if not words:
        return FALLBACK_SLUG

    kept: list[str] = []
    length = 0
    for word in words:
        added = len(word) + (1 if kept else 0)
        if length + added > max_length:
            break
        kept.append(word)
        length += added
    if not kept:
        # A single word longer than max_length.
        return words[0][:max_length]

    while len(kept) > 1 and kept[-1] in _TRAILING_STOPWORDS:
        kept.pop()
    return "-".join(kept)


def course_slug_title(title_fr: str | None, title_en: str | None, languages: str | None) -> str:
    """The title a course's slug is built from: the one in the course's first language.

    ``languages`` is the course's ``"fr,en"``-style list. When the title in that
    language is empty, the other one is used.
    """
    titles = {"fr": title_fr or "", "en": title_en or ""}
    order = [lang.strip() for lang in (languages or "").split(",") if lang.strip()]
    for lang in [*order, "fr", "en"]:
        if titles.get(lang, "").strip():
            return titles[lang]
    return ""


def course_slug_base(course_or_request) -> str:
    """The slug ``course_or_request``'s titles and languages give, before de-duplication."""
    return slugify_title(
        course_slug_title(
            course_or_request.title_fr, course_or_request.title_en, course_or_request.languages
        )
    )


async def unique_course_slug(
    db: AsyncSession, base: str, course_id: uuid.UUID | None = None
) -> str:
    """``base``, or else ``base-2``, ``base-3``…: the first slug free for the course.

    A slug is taken when another course has it, now or as an old slug kept in
    ``course_slug_aliases``. The course's own slugs (``course_id``) are free to it.
    """
    pattern = f"{base}-%"
    current = select(Course.slug.label("slug")).where(
        or_(Course.slug == base, Course.slug.like(pattern))
    )
    old = select(CourseSlugAlias.slug.label("slug")).where(
        or_(CourseSlugAlias.slug == base, CourseSlugAlias.slug.like(pattern))
    )
    if course_id is not None:
        current = current.where(Course.id != course_id)
        old = old.where(CourseSlugAlias.course_id != course_id)
    result = await db.execute(union_all(current, old))
    taken = set(result.scalars().all())

    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


async def change_course_slug(
    db: AsyncSession, course: Course, new_slug: str, *, keep_old: bool
) -> None:
    """Give ``course`` the slug ``new_slug``, free for it per ``unique_course_slug``.

    With ``keep_old``, the slug it had is kept in ``course_slug_aliases`` so links
    to it still work. A course taking back one of its old slugs drops that alias.
    """
    old_slug = course.slug
    if new_slug == old_slug:
        return
    await db.execute(
        delete(CourseSlugAlias).where(
            CourseSlugAlias.course_id == course.id, CourseSlugAlias.slug == new_slug
        )
    )
    if keep_old and old_slug:
        db.add(CourseSlugAlias(slug=old_slug, course_id=course.id))
    course.slug = new_slug


async def refresh_draft_slug(db: AsyncSession, course: Course) -> None:
    """Rebuild the slug of a never-published course from its current title.

    A course that was published once keeps its slug: learners may have its link.
    A course that is not a draft counts as published even without
    ``published_at`` (``seed_e2e_users.py`` creates such courses).
    """
    if course.published_at is not None or course.status != "draft":
        return
    slug = await unique_course_slug(db, course_slug_base(course), course.id)
    await change_course_slug(db, course, slug, keep_old=False)


async def find_course_by_slug(db: AsyncSession, slug: str) -> Course | None:
    """The course whose slug is ``slug``, or was before it was renamed."""
    result = await db.execute(select(Course).where(Course.slug == slug))
    course = result.scalar_one_or_none()
    if course is not None:
        return course
    result = await db.execute(
        select(Course)
        .join(CourseSlugAlias, CourseSlugAlias.course_id == Course.id)
        .where(CourseSlugAlias.slug == slug)
    )
    return result.scalar_one_or_none()

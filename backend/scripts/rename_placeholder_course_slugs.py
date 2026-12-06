"""Rename courses still on the AI wizard's placeholder slug (#2817).

Before #2817 a course created with the AI wizard kept the slug of its
placeholder title for good: ``new-course-ai``, ``new-course-ai-8``…. This gives
each such course the slug its real title gives (as a new course gets now) and
keeps the placeholder in ``course_slug_aliases``, so links to it still work.

Courses whose title is still the placeholder are left alone. Dry run unless
``--apply`` is given. Run inside the backend container, after migration 116:

    uv run python scripts/rename_placeholder_course_slugs.py
    uv run python scripts/rename_placeholder_course_slugs.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.domain.models.course import Course  # noqa: E402
from app.domain.services.course_slug_service import (  # noqa: E402
    change_course_slug,
    course_slug_base,
    unique_course_slug,
)

# Slugs of the wizard's placeholder titles "New course (AI)" / "Nouveau cours (AI)".
PLACEHOLDER_SLUG_SQL = r"^(new-course-ai|nouveau-cours-ai)(-[0-9]+)?$"
_PLACEHOLDER_BASE_RE = re.compile(r"^(new-course-ai|nouveau-cours-ai)$")


async def rename(session: AsyncSession) -> list[tuple[str, str]]:
    """Rename every placeholder-slug course in ``session``; return ``(old, new)`` pairs."""
    result = await session.execute(
        select(Course).where(Course.slug.op("~")(PLACEHOLDER_SLUG_SQL)).order_by(Course.created_at)
    )
    renamed: list[tuple[str, str]] = []
    for course in result.scalars().all():
        base = course_slug_base(course)
        if _PLACEHOLDER_BASE_RE.match(base):
            print(f"  skip {course.slug}: its title is still the placeholder")
            continue
        old_slug = course.slug
        new_slug = await unique_course_slug(session, base, course.id)
        await change_course_slug(session, course, new_slug, keep_old=True)
        # Flush so the next course's uniqueness check sees this one's new slug.
        await session.flush()
        renamed.append((old_slug, new_slug))
    return renamed


async def main(apply: bool) -> int:
    database_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@localhost:5432/santepublique",
    )
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)

    engine = create_async_engine(database_url)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        renamed = await rename(session)
        for old_slug, new_slug in renamed:
            print(f"  {old_slug} -> {new_slug}")
        if apply:
            await session.commit()
        else:
            await session.rollback()
    await engine.dispose()

    mode = "applied" if apply else "dry run, nothing written (pass --apply)"
    print(f"{len(renamed)} course(s) renamed — {mode}")
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the renames")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args()
    sys.exit(asyncio.run(main(args.apply)))

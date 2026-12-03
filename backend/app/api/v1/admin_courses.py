"""Admin endpoints for course management (CRUD, publish, RAG indexation)."""

import hashlib
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from structlog import get_logger

from app.api.deps import get_db as get_db_session
from app.api.deps_local_auth import AuthenticatedUser, require_role
from app.api.v1.content import get_lesson_service
from app.domain.models.course import Course, UserCourseEnrollment
from app.domain.models.course_resource import (
    EXTRACTION_STATUS_DONE,
    EXTRACTION_STATUS_PENDING,
    CourseResource,
)
from app.domain.models.document_chunk import DocumentChunk
from app.domain.models.module import Module
from app.domain.models.module_unit import ModuleUnit
from app.domain.models.preassessment import CoursePreAssessment
from app.domain.models.quiz import PlacementTestAttempt
from app.domain.models.source_image import SourceImage, SourceImageChunk
from app.domain.models.taxonomy import TaxonomyCategory
from app.domain.models.user import UserRole
from app.domain.services.lesson_service import LessonGenerationService
from app.tasks.content_generation import generate_lesson_task, pregenerate_on_publish_task
from app.tasks.image_indexation import reindex_course_images
from app.tasks.preassessment_generation import generate_course_preassessment
from app.tasks.rag_indexation import UPLOAD_DIR, index_course_resources
from app.tasks.syllabus_generation import generate_course_syllabus

logger = get_logger(__name__)
router = APIRouter(prefix="/admin/courses", tags=["Admin - Courses"])


class CreateCourseRequest(BaseModel):
    title_fr: str
    title_en: str
    description_fr: str | None = None
    description_en: str | None = None
    course_domain: list[str] = []
    course_level: list[str] = []
    audience_type: list[str] = []
    languages: str = "fr,en"
    estimated_hours: int = 20
    cover_image_url: str | None = None
    rag_collection_id: str | None = None
    preassessment_enabled: bool = False
    preassessment_mandatory: bool = False
    visibility: str = "public"
    price_credits: int = 0
    creation_mode: str = "legacy"
    objectives_json: dict | None = None
    organization_id: str | None = None


class UpdateCourseRequest(BaseModel):
    title_fr: str | None = None
    title_en: str | None = None
    description_fr: str | None = None
    description_en: str | None = None
    course_domain: list[str] | None = None
    course_level: list[str] | None = None
    audience_type: list[str] | None = None
    languages: str | None = None
    estimated_hours: int | None = None
    cover_image_url: str | None = None
    preassessment_enabled: bool | None = None
    preassessment_mandatory: bool | None = None
    visibility: str | None = None
    price_credits: int | None = None
    objectives_json: dict | None = None


class CourseResponse(BaseModel):
    id: str
    slug: str
    title_fr: str
    title_en: str
    description_fr: str | None
    description_en: str | None
    course_domain: list[str]
    course_level: list[str]
    audience_type: list[str]
    languages: str
    estimated_hours: int
    module_count: int
    image_count: int
    status: str
    cover_image_url: str | None
    created_by: str | None
    rag_collection_id: str | None
    indexation_task_id: str | None
    creation_step: str
    creation_mode: str
    preassessment_enabled: bool
    preassessment_mandatory: bool
    visibility: str
    price_credits: int
    created_at: str
    published_at: str | None


def _course_to_response(
    course: Course,
    image_count: int = 0,
    estimated_hours: int | None = None,
) -> CourseResponse:
    cats = course.taxonomy_categories or []
    if estimated_hours is None:
        # Mirrors the public API: course duration = sum of module hours, falling back
        # to the column (admin-set AI target) when modules aren't loaded yet.
        # Requires selectinload(Course.modules) on the query.
        modules = course.modules
        total = sum(m.estimated_hours or 0 for m in modules) if modules else 0
        estimated_hours = total if total > 0 else course.estimated_hours
    return CourseResponse(
        id=str(course.id),
        slug=course.slug,
        title_fr=course.title_fr,
        title_en=course.title_en,
        description_fr=course.description_fr,
        description_en=course.description_en,
        course_domain=[tc.slug for tc in cats if tc.type == "domain"],
        course_level=[tc.slug for tc in cats if tc.type == "level"],
        audience_type=[tc.slug for tc in cats if tc.type == "audience"],
        languages=course.languages,
        estimated_hours=estimated_hours,
        module_count=course.module_count,
        image_count=image_count,
        status=course.status,
        cover_image_url=course.cover_image_url,
        created_by=str(course.created_by) if course.created_by else None,
        rag_collection_id=course.rag_collection_id,
        indexation_task_id=course.indexation_task_id,
        creation_step=course.creation_step,
        creation_mode=course.creation_mode,
        preassessment_enabled=course.preassessment_enabled,
        preassessment_mandatory=course.preassessment_mandatory,
        visibility=course.visibility,
        price_credits=course.price_credits,
        created_at=course.created_at.isoformat(),
        published_at=course.published_at.isoformat() if course.published_at else None,
    )


async def _fetch_image_count(db, rag_collection_id: str | None) -> int:
    if not rag_collection_id:
        return 0
    result = await db.execute(
        select(func.count())
        .select_from(SourceImage)
        .where(SourceImage.rag_collection_id == rag_collection_id)
    )
    return result.scalar_one()


def _safe_task_meta(task_result: AsyncResult) -> tuple[str, dict]:
    """Read Celery task state + meta without 500ing on malformed payloads.

    `AsyncResult.info` is a property that calls `exception_to_python()` for
    FAILURE-state tasks; if the stored payload is missing `exc_type`, that
    raises before any caller-side guard runs. Degrade to `("FAILURE", {})`
    instead of letting the polling endpoint 500. See #2015.
    """
    state = task_result.state
    meta: dict = {}
    try:
        info = task_result.info
        if isinstance(info, dict):
            meta = info
    except (ValueError, KeyError):
        state = "FAILURE"
    return state, meta


_TERMINAL_TASK_STATES = frozenset({"SUCCESS", "FAILURE", "REVOKED"})

# Custom states published by the RAG indexation task via update_state().
# When a worker dies after publishing one of these states but before finishing,
# AsyncResult still reports the custom state (it stays in Redis until TTL).
# We detect death by: custom state + chunks_processed == 0 + eta == 0 + progress > 0
# — meaning the task published its initial meta but never completed a chunk (#2054).
_CUSTOM_INDEXATION_STATES = frozenset({"EXTRACTING", "EMBEDDING", "LINKING"})


def _is_zombie_task(state: str, meta: dict, chunks_indexed: int, images_indexed: int) -> bool:
    """Return True when a task is provably dead despite appearing active in Redis.

    Detects the signature of a worker that published its initial progress update
    (so meta is non-empty and state is a custom RAG state) but then died without
    processing any chunks — distinguishable from a truly active task by
    ``chunks_processed == 0`` AND ``estimated_seconds_remaining == 0``.

    The second guard (chunks_indexed OR images_indexed > 0) ensures we only
    self-heal when there's durable DB evidence that prior indexation already ran —
    i.e. the task that died had already committed some work.
    """
    if state not in _CUSTOM_INDEXATION_STATES:
        return False
    if not meta:
        return False
    chunks_processed = meta.get("chunks_processed", -1)
    eta = meta.get("estimated_seconds_remaining", -1)
    progress = meta.get("progress", 0)
    # Task published initial meta (progress > 0) but ETA zeroed and no chunks
    # processed — classic dead-worker signature.
    dead_signal = chunks_processed == 0 and eta == 0 and progress > 0
    has_prior_data = chunks_indexed > 0 or images_indexed > 0
    return dead_signal and has_prior_data


def _diagnose_indexation_pointer(
    course: Course,
    *,
    chunks_indexed: int = 0,
    images_indexed: int = 0,
    require_progress: bool,
) -> tuple[str, str, dict]:
    """Classify whether ``course.indexation_task_id`` points at a live task.

    Returns ``(verdict, state, meta)``:
    - ``"stale_no_pointer"``: ``indexation_task_id`` is null. Only meaningful
      when ``creation_step`` is itself stuck — the row was wedged without an
      associated task.
    - ``"stale_terminal"``: Celery reports a terminal state (SUCCESS/FAILURE/
      REVOKED) but ``finalize_indexation_state`` never ran (e.g. DB write in
      the callback failed and was logged as a warning).
    - ``"stale_evicted"``: ``state == "PENDING"`` with empty meta. Either a
      Redis-evicted task or a worker that died before publishing meta.
      ``require_progress=True`` adds the chunks/images > 0 gate used by
      ``/index-status`` (less aggressive — needs durable evidence the task
      ran). ``require_progress=False`` is the trigger-side variant: if an
      admin clicks "Démarrer l'indexation" against a wedged row, we trust
      the manual signal and clear the pointer.
    - ``"live"``: Anything else (STARTED/PROGRESS/RETRY, or PENDING with
      meta — a freshly-enqueued task that's already been picked up). Caller
      should refuse to start a new task.

    See #2100. Companion to ``_safe_task_meta``; reuses it for state lookup.
    """
    if not course.indexation_task_id:
        return "stale_no_pointer", "", {}
    state, meta = _safe_task_meta(AsyncResult(course.indexation_task_id))
    if state in _TERMINAL_TASK_STATES:
        return "stale_terminal", state, meta
    if (
        state == "PENDING"
        and not meta
        and (not require_progress or chunks_indexed > 0 or images_indexed > 0)
    ):
        return "stale_evicted", state, meta
    return "live", state, meta


async def _require_indexed_sources(course: Course, db) -> None:
    """Refuse AI generation when no indexed source content exists for the course.

    See #2017: lesson/case-study generation must be grounded in indexed RAG
    content. Falling through to a prompt-only generation produces fabricated,
    citation-less material.

    Use only on endpoints that actually consume DocumentChunk via RAG retrieval.
    For endpoints that consume CourseResource.raw_text directly (suggest-metadata,
    generate-structure, regenerate-syllabus), use _require_extracted_sources —
    those run before the dedicated Indexation step (#2079).
    """
    if not course.rag_collection_id:
        chunk_count = 0
    else:
        chunk_result = await db.execute(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.source == course.rag_collection_id)
        )
        chunk_count = chunk_result.scalar_one()
    if chunk_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "no_source_summary",
                "message_key": "course.generate.no_source_summary",
                "message": (
                    "Upload at least one source document and wait for indexation "
                    "to complete before generating course content."
                ),
            },
        )


_PART_SUFFIX_RE = re.compile(r"_part(\d+)$")


async def _donor_parts(db, donor: CourseResource) -> list[CourseResource]:
    """Every extracted part of the donor's document, in part order.

    ``extract_course_resource`` splits a PDF over ``upload-max-pdf-chars`` into
    ``<stem>_part1..N`` rows sharing ``parent_filename``. A donor without a
    parent is a single row.
    """
    if not donor.parent_filename:
        return [donor]
    result = await db.execute(
        select(CourseResource).where(
            CourseResource.course_id == donor.course_id,
            CourseResource.parent_filename == donor.parent_filename,
            CourseResource.extraction_status == EXTRACTION_STATUS_DONE,
        )
    )
    parts = list(result.scalars().all())
    if not parts:
        return [donor]

    def _part_number(res: CourseResource) -> int:
        match = _PART_SUFFIX_RE.search(res.filename or "")
        return int(match.group(1)) if match else 0

    return sorted(parts, key=_part_number)


async def _require_extracted_sources(course: Course, db) -> None:
    """Refuse AI generation when no extracted source text exists for the course.

    The AI wizard runs Indexation as step 7 (after ai_proposal / generate /
    syllabus_edit / lesson_preview), so the chunk-based _require_indexed_sources
    gate is wrong for the earlier endpoints — they consume CourseResource.raw_text
    populated by extract_course_resource at upload time, not DocumentChunk rows.
    """
    result = await db.execute(
        select(func.count())
        .select_from(CourseResource)
        .where(
            CourseResource.course_id == course.id,
            CourseResource.extraction_status == EXTRACTION_STATUS_DONE,
            func.length(CourseResource.raw_text) > 0,
        )
    )
    if result.scalar_one() == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "no_source_summary",
                "message_key": "course.generate.no_source_summary",
                "message": (
                    "Upload at least one source document and wait for text "
                    "extraction to complete before generating course content."
                ),
            },
        )


async def _chunk_attribution(
    db, rag_collection_id: str | None
) -> tuple[dict[uuid.UUID, int], bool]:
    """Per-resource chunk counts for a collection, and whether any chunk has no resource.

    Chunks carry ``course_resource_id`` since #2186. Rows ingested before that, or
    whose resource was deleted (the FK is ON DELETE SET NULL), have NULL and can't
    be attributed to a source.
    """
    if not rag_collection_id:
        return {}, False
    result = await db.execute(
        select(DocumentChunk.course_resource_id, func.count())
        .where(DocumentChunk.source == rag_collection_id)
        .group_by(DocumentChunk.course_resource_id)
    )
    by_resource: dict[uuid.UUID, int] = {}
    has_unlinked = False
    for resource_id, count in result.all():
        if resource_id is None:
            has_unlinked = count > 0
        else:
            by_resource[resource_id] = count
    return by_resource, has_unlinked


# A resource whose extracted body text is shorter than this is treated as having
# no usable text — typically a scanned PDF with no text layer (#2787).
_MIN_BODY_TEXT_CHARS = 200
# extract_course_resource prefixes the text with the PDF outline, if any.
_TOC_HEADER = "TABLE OF CONTENTS:"
_CONTENT_MARKER = "\n\nCONTENT:\n"
# Above this many characters a resource has body text whatever its outline
# (the outline header is capped at 100 lines).
_SURELY_HAS_TEXT_CHARS = 20_000


def _body_text_chars(raw_text: str | None) -> int:
    """Characters of extracted page text, outline header excluded."""
    if not raw_text:
        return 0
    if raw_text.startswith(_TOC_HEADER):
        _, marker, body = raw_text.partition(_CONTENT_MARKER)
        if marker:
            return len(body.strip())
    return len(raw_text.strip())


def _has_body_text(raw_text: str | None) -> bool:
    return _body_text_chars(raw_text) >= _MIN_BODY_TEXT_CHARS


def _has_body_text_sql():
    """SQL twin of ``_has_body_text`` that only reads raw_text for short resources."""
    from sqlalchemy import case

    body_chars = case(
        (
            CourseResource.raw_text.like(f"{_TOC_HEADER}%"),
            func.length(func.btrim(func.split_part(CourseResource.raw_text, _CONTENT_MARKER, 2))),
        ),
        else_=func.length(func.btrim(CourseResource.raw_text)),
    )
    return case(
        (func.coalesce(CourseResource.char_count, 0) > _SURELY_HAS_TEXT_CHARS, True),
        else_=func.coalesce(body_chars, 0) >= _MIN_BODY_TEXT_CHARS,
    )


def _source_index_coverage(
    resources: list[tuple[uuid.UUID, str, str | None, str | None, bool]],
    chunks_by_resource: dict[uuid.UUID, int],
    has_unlinked_chunks: bool,
) -> dict[uuid.UUID, bool | None]:
    """Whether each resource's extracted text made it into the course's RAG (#2663).

    ``resources`` rows are ``(id, filename, parent_filename, extraction_status,
    has_text)``. Returns ``True`` (indexed), ``False`` (extracted text but no
    chunks), or ``None`` (nothing to index, or can't tell).

    Split parts share one PDF on disk and the indexer credits all of its chunks to
    a single part (#2525), so a resource counts as indexed when any resource from
    the same file has chunks. Chunks with no ``course_resource_id`` can't be
    attributed, so when any exist a chunk-less source is ``None``, not a false
    "not indexed".
    """
    indexed_files = {
        parent or filename
        for rid, filename, parent, _status, _has_text in resources
        if chunks_by_resource.get(rid, 0) > 0
    }
    coverage: dict[uuid.UUID, bool | None] = {}
    for rid, filename, parent, extraction_status, has_text in resources:
        if (parent or filename) in indexed_files:
            coverage[rid] = True
        elif extraction_status == EXTRACTION_STATUS_DONE and has_text and not has_unlinked_chunks:
            coverage[rid] = False
        else:
            coverage[rid] = None
    return coverage


async def _unindexed_source_names(course: Course, db) -> list[str]:
    """Source files whose extracted text has no chunks in the course's RAG (#2663).

    Split parts are reported once, under their parent file's name.
    """
    if not course.rag_collection_id:
        return []
    result = await db.execute(
        select(
            CourseResource.id,
            CourseResource.filename,
            CourseResource.parent_filename,
            CourseResource.extraction_status,
            # Page text, not just the outline header: a scanned PDF can't be
            # indexed, so it isn't an "unindexed" source a re-run would fix (#2787).
            _has_body_text_sql(),
        )
        .where(CourseResource.course_id == course.id)
        .order_by(CourseResource.extracted_at)
    )
    resources = [tuple(row) for row in result.all()]
    if not resources:
        return []
    chunks_by_resource, has_unlinked = await _chunk_attribution(db, course.rag_collection_id)
    coverage = _source_index_coverage(resources, chunks_by_resource, has_unlinked)
    names: list[str] = []
    for rid, filename, parent, _status, _has_text in resources:
        name = f"{parent or filename}.pdf"
        if coverage[rid] is False and name not in names:
            names.append(name)
    return names


def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "-", slug)
    slug = re.sub(r"^-+|-+$", "", slug)
    return slug


@router.get("", response_model=list[CourseResponse])
async def list_courses_admin(
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> list[CourseResponse]:
    """List all courses (any status). Admin only."""
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).order_by(Course.created_at.desc())
    )
    courses = result.scalars().all()

    rag_ids = [c.rag_collection_id for c in courses if c.rag_collection_id]
    image_counts: dict[str, int] = {}
    if rag_ids:
        rows = await db.execute(
            select(SourceImage.rag_collection_id, func.count().label("cnt"))
            .where(SourceImage.rag_collection_id.in_(rag_ids))
            .group_by(SourceImage.rag_collection_id)
        )
        image_counts = {row.rag_collection_id: row.cnt for row in rows}

    return [
        _course_to_response(c, image_count=image_counts.get(c.rag_collection_id or "", 0))
        for c in courses
    ]


@router.post("", response_model=CourseResponse, status_code=status.HTTP_201_CREATED)
async def create_course(
    request: CreateCourseRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Create a new course (draft). Admin only."""
    base_slug = _slugify(request.title_en or request.title_fr)
    slug = base_slug
    suffix = 1
    while True:
        existing = await db.execute(select(Course).where(Course.slug == slug))
        if existing.scalar_one_or_none() is None:
            break
        slug = f"{base_slug}-{suffix}"
        suffix += 1

    # Look up taxonomy categories by slug
    all_slugs = (
        [(s, "domain") for s in request.course_domain]
        + [(s, "level") for s in request.course_level]
        + [(s, "audience") for s in request.audience_type]
    )
    tax_cats = []
    if all_slugs:
        result_cats = await db.execute(
            select(TaxonomyCategory).where(TaxonomyCategory.slug.in_([s for s, _ in all_slugs]))
        )
        tax_cats = list(result_cats.scalars().all())

    course = Course(
        id=uuid.uuid4(),
        slug=slug,
        title_fr=request.title_fr,
        title_en=request.title_en,
        description_fr=request.description_fr,
        description_en=request.description_en,
        languages=request.languages,
        estimated_hours=request.estimated_hours,
        cover_image_url=request.cover_image_url,
        rag_collection_id=request.rag_collection_id or str(uuid.uuid4()),
        created_by=uuid.UUID(current_user.id),
        status="draft",
        creation_step="upload",
        creation_mode=request.creation_mode,
        taxonomy_categories=tax_cats,
        preassessment_enabled=request.preassessment_enabled,
        visibility=request.visibility,
        price_credits=request.price_credits,
        organization_id=uuid.UUID(request.organization_id) if request.organization_id else None,
    )
    db.add(course)
    await db.commit()
    await db.refresh(course)

    logger.info("Course created", course_id=str(course.id), admin_id=current_user.id)
    return _course_to_response(course, estimated_hours=course.estimated_hours)


@router.get("/{course_id}", response_model=CourseResponse)
async def get_course_admin(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Get course detail. Admin only."""
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).where(Course.id == course_id)
    )
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")
    img_count = await _fetch_image_count(db, course.rag_collection_id)
    return _course_to_response(course, image_count=img_count)


@router.patch("/{course_id}", response_model=CourseResponse)
async def update_course(
    course_id: uuid.UUID,
    request: UpdateCourseRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Update course metadata. Admin only."""
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).where(Course.id == course_id)
    )
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    taxonomy_fields = {"course_domain", "course_level", "audience_type"}
    for field, value in request.model_dump(exclude_unset=True).items():
        if field not in taxonomy_fields:
            setattr(course, field, value)

    # Update taxonomy if any taxonomy fields were provided
    data = request.model_dump(exclude_unset=True)
    if taxonomy_fields & data.keys():
        all_slugs = (
            [(s, "domain") for s in data.get("course_domain", [])]
            + [(s, "level") for s in data.get("course_level", [])]
            + [(s, "audience") for s in data.get("audience_type", [])]
        )
        if all_slugs:
            result_cats = await db.execute(
                select(TaxonomyCategory).where(TaxonomyCategory.slug.in_([s for s, _ in all_slugs]))
            )
            course.taxonomy_categories = list(result_cats.scalars().all())
        else:
            course.taxonomy_categories = []

    await db.commit()
    await db.refresh(course)
    img_count = await _fetch_image_count(db, course.rag_collection_id)
    return _course_to_response(course, image_count=img_count)


@router.post("/{course_id}/publish", response_model=CourseResponse)
async def publish_course(
    course_id: uuid.UUID,
    force: bool = False,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Publish a draft course. Admin only.

    Refuses with 409 ``UNINDEXED_SOURCES`` while some extracted sources have no
    indexed text, unless ``force`` is set (the admin confirmed). #2663
    """
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).where(Course.id == course_id)
    )
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    # Check RAG indexation is complete before publishing
    chunk_count = await db.execute(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.source == course.rag_collection_id)
    )
    if chunk_count.scalar_one() == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot publish: RAG indexation not complete. "
            "Upload resources and run indexation first.",
        )

    # Lessons on an unindexed source's topics would be grounded in the other
    # sources, so publishing needs the admin's explicit go-ahead. #2663
    unindexed = await _unindexed_source_names(course, db)
    if unindexed and not force:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "UNINDEXED_SOURCES",
                "message": (
                    f"These sources have no indexed text: {', '.join(unindexed)}. "
                    "Re-run indexation, or publish anyway."
                ),
                "sources": unindexed,
            },
        )
    if unindexed:
        logger.warning(
            "Publishing course with unindexed sources (admin override)",
            course_id=str(course_id),
            sources=unindexed,
            admin_id=current_user.id,
        )

    course.status = "published"
    course.creation_step = "published"
    course.published_at = datetime.now(UTC)

    module_count_result = await db.execute(
        select(func.count()).select_from(Module).where(Module.course_id == course_id)
    )
    course.module_count = module_count_result.scalar_one()

    await db.commit()
    await db.refresh(course)
    img_count = await _fetch_image_count(db, course.rag_collection_id)
    # Build the response NOW, while `course` is freshly loaded from the refresh above.
    # The best-effort side-effects below run `await db.commit()`, which expires this
    # ORM instance; serializing it afterwards would lazy-load an expired attribute
    # (e.g. the selectin `taxonomy_categories`) synchronously on the async session and
    # raise MissingGreenlet — 500ing an already-committed publish and surfacing a
    # bogus "indexation incomplete" error in the wizard. #2543
    response = _course_to_response(course, image_count=img_count)
    logger.info("Course published", course_id=str(course_id), admin_id=current_user.id)
    try:
        pregenerate_on_publish_task.apply_async(
            kwargs={"course_id": str(course_id)},
            priority=5,
        )
        logger.info("pregenerate_on_publish dispatched", course_id=str(course_id))
    except Exception as exc:
        logger.warning(
            "pregenerate_on_publish dispatch failed (non-blocking)",
            course_id=str(course_id),
            error=str(exc),
        )
    # Schedule a quality sweep as a backstop (countdown=180 lets pregenerate
    # finish first). The day-bucketed idempotency key in assess_course() collapses
    # this and the pregenerate task's own quality trigger into a single run (#2358).
    try:
        from app.ai.claude_service import ClaudeService
        from app.domain.services.quality_agent_service import CourseQualityService
        from app.tasks.quality_assessment import assess_course_task as _qa_task

        qa_svc = CourseQualityService(ClaudeService(), semantic_retriever=None)
        qa_run = await qa_svc.assess_course(
            course_id=course_id,
            triggered_by_user_id=None,
            session=db,
            run_kind="full",
        )
        await db.commit()
        if qa_run.status == "queued":
            _qa_task.apply_async(
                kwargs={"run_id": str(qa_run.id)},
                priority=4,
                countdown=180,
            )
            logger.info(
                "publish_course: quality sweep scheduled",
                course_id=str(course_id),
                run_id=str(qa_run.id),
            )
    except Exception as _exc:
        # Roll back so a partially-applied sweep can't leave the session in an
        # aborted state for the dependency teardown. The publish itself already
        # committed above, so this only discards the sweep's uncommitted work.
        await db.rollback()
        logger.warning(
            "publish_course: quality sweep scheduling failed (non-blocking)",
            course_id=str(course_id),
            error=str(_exc),
        )
    return response


@router.post("/{course_id}/archive", response_model=CourseResponse)
async def archive_course(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Archive a course. Admin only."""
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).where(Course.id == course_id)
    )
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    course.status = "archived"
    await db.commit()
    await db.refresh(course)
    img_count = await _fetch_image_count(db, course.rag_collection_id)
    logger.info("Course archived", course_id=str(course_id), admin_id=current_user.id)
    return _course_to_response(course, image_count=img_count)


class SuggestMetadataResponse(BaseModel):
    title_fr: str
    title_en: str
    description_fr: str
    description_en: str


_METADATA_CONTEXT_BUDGET_CHARS = 40_000


def _build_metadata_source_context(
    resources: list[tuple[str, str | None, str | None]],
    budget: int = _METADATA_CONTEXT_BUDGET_CHARS,
) -> str:
    """Fair per-source context for suggest-metadata: equal budget slice per resource.

    ``resources`` rows are ``(filename, raw_text, summary_text)``. A naive
    ``"---".join(raw_texts)[:budget]`` never escapes the first resource (books
    run 450k+ chars), so the proposal reflected a single arbitrary source
    (#2648). Instead, each source gets its own ``### filename`` section within
    an equal share of the budget, preferring ``summary_text`` (condensed content
    map from syllabus generation, when it exists) over a ``raw_text`` head slice.
    """
    usable = [(name, summary or raw) for name, raw, summary in resources if (summary or raw)]
    if not usable:
        return ""
    per_source = budget // len(usable)
    sections = [f"### {name}\n{text[:per_source].strip()}" for name, text in usable]
    return "\n\n---\n\n".join(sections)


@router.post("/{course_id}/suggest-metadata", response_model=SuggestMetadataResponse)
async def suggest_course_metadata(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> SuggestMetadataResponse:
    """Use Claude to propose a title and description based on uploaded PDFs + objectives.

    Synchronous single-turn call — returns within ~10s. Not a Celery task.
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    await _require_extracted_sources(course, db)

    # Gather context from uploaded resources
    res_result = await db.execute(
        select(CourseResource.filename, CourseResource.raw_text, CourseResource.summary_text)
        .where(CourseResource.course_id == course_id)
        .order_by(CourseResource.extracted_at)
        .limit(5)
    )
    context_text = _build_metadata_source_context(list(res_result))

    # Determine target languages
    langs = [lang.strip() for lang in (course.languages or "fr,en").split(",") if lang.strip()]
    has_fr = "fr" in langs
    has_en = "en" in langs

    # Build objectives context
    objectives_lines: list[str] = []
    if course.objectives_json:
        obj = course.objectives_json
        for lang_key, label in [("fr", "French"), ("en", "English")]:
            if obj.get(lang_key):
                objectives_lines.append(f"Learning objectives ({label}):")
                for o in obj[lang_key]:
                    objectives_lines.append(f"  - {o}")
    objectives_text = "\n".join(objectives_lines)

    # Build taxonomy / criteria context
    cats = course.taxonomy_categories or []
    criteria_lines: list[str] = []
    domains = [tc.slug.replace("_", " ") for tc in cats if tc.type == "domain"]
    levels = [tc.slug.replace("_", " ") for tc in cats if tc.type == "level"]
    audiences = [tc.slug.replace("_", " ") for tc in cats if tc.type == "audience"]
    if domains:
        criteria_lines.append(f"- Domain(s): {', '.join(domains)}")
    if levels:
        criteria_lines.append(f"- Level(s): {', '.join(levels)}")
    if audiences:
        criteria_lines.append(f"- Target audience: {', '.join(audiences)}")
    criteria_lines.append(f"- Estimated duration: {course.estimated_hours} hours")
    criteria_text = "\n".join(criteria_lines)

    # Determine which language fields to request
    if has_fr and has_en:
        lang_instruction = (
            "Provide the title and description in BOTH French and English.\n"
            "A single title is acceptable if it works in both languages (e.g. a proper noun), "
            "but you should still provide distinct titles when the natural phrasing differs."
        )
        json_fields = (
            '  "title_fr": "Concise, compelling course title in French (max 15 words)",\n'
            '  "title_en": "Concise, compelling course title in English (max 15 words)",\n'
            '  "description_fr": "2-3 sentence course description in French",\n'
            '  "description_en": "2-3 sentence course description in English"'
        )
    elif has_fr:
        lang_instruction = "Provide the title and description in French only."
        json_fields = (
            '  "title_fr": "Concise, compelling course title in French (max 15 words)",\n'
            '  "title_en": "",\n'
            '  "description_fr": "2-3 sentence course description in French",\n'
            '  "description_en": ""'
        )
    else:
        lang_instruction = "Provide the title and description in English only."
        json_fields = (
            '  "title_fr": "",\n'
            '  "title_en": "Concise, compelling course title in English (max 15 words)",\n'
            '  "description_fr": "",\n'
            '  "description_en": "2-3 sentence course description in English"'
        )

    prompt = f"""You are helping an instructor create an online course.

The instructor has uploaded reference materials (books, reports, guides) and wants to \
build a structured course based on them. Your task is to propose a clear, compelling \
title and a concise description for this course.

## Course criteria
{criteria_text}

{objectives_text if objectives_text else ""}

## Reference materials (excerpts)
Each "###" section below is an excerpt from a DIFFERENT uploaded source document. \
The course will be built from ALL of these sources together — the title and \
description must reflect the combined scope of every source, not just the first one.

{context_text if context_text else "(No materials uploaded yet — base the title on the objectives and criteria above.)"}

## Instructions
- The title should be specific to the actual content, not generic. \
Mention the subject matter, not just "Introduction to..." unless truly appropriate.
- The description should explain what the learner will gain, the scope of the course, \
and who it is for. Keep it to 2-3 sentences.
- {lang_instruction}

Respond with ONLY this JSON object, no other text:
{{
{json_fields}
}}"""

    import json as json_module

    from app.ai.providers import ProviderErrorKind, classify_provider_error, resolve_provider
    from app.domain.services.platform_settings_service import SettingsCache

    # Was hardcoded to the deprecated claude-sonnet-4-20250514 (retires
    # 2026-06-15). Use the config-driven content model (default Sonnet 4.6),
    # routed through the pluggable provider so non-Anthropic models (e.g.
    # Moonshot) work too instead of 404ing against the Anthropic SDK.
    model = SettingsCache.instance().get("ai-model-content", "claude-sonnet-4-6")
    system_prompt = (
        "You are a curriculum design expert. You propose clear, accurate, "
        "and compelling course titles and descriptions based on source materials "
        "and learning objectives. Always respond with valid JSON only."
    )
    try:
        result = await resolve_provider(model).complete(
            system=system_prompt,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
            temperature=0.7,
            model=model,
            json_object=True,
        )
    except ValueError as exc:
        # Registry raises when the configured model's API key is unset.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service not configured",
        ) from exc
    except Exception as exc:
        logger.error("suggest_metadata generation failed", model=model, error=str(exc))
        kind = classify_provider_error(exc)
        if kind is ProviderErrorKind.QUOTA:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "ai_provider_quota",
                    "message": (
                        f"The AI provider account for model '{model}' has insufficient "
                        "balance or exhausted its quota. Recharge the provider account "
                        "or switch the model in Admin → Settings."
                    ),
                },
            ) from exc
        if kind is ProviderErrorKind.AUTH:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "ai_provider_auth",
                    "message": (
                        f"The API key for model '{model}' was rejected by the AI "
                        "provider. Check the provider credentials or switch the model "
                        "in Admin → Settings."
                    ),
                },
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI generation failed",
        ) from exc

    response_text = (result.text or "").strip()

    # Parse JSON from response
    try:
        if "```" in response_text:
            json_start = response_text.find("{")
            json_end = response_text.rfind("}") + 1
            response_text = response_text[json_start:json_end]
        parsed = json_module.loads(response_text)
    except (json_module.JSONDecodeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to parse AI response",
        )

    return SuggestMetadataResponse(
        title_fr=parsed.get("title_fr", ""),
        title_en=parsed.get("title_en", ""),
        description_fr=parsed.get("description_fr", ""),
        description_en=parsed.get("description_en", ""),
    )


class SyllabusModuleUnit(BaseModel):
    model_config = {"extra": "ignore"}
    title_fr: str
    title_en: str
    unit_type: str = "lesson"
    description_fr: str = ""
    description_en: str = ""


class SyllabusModule(BaseModel):
    model_config = {"extra": "ignore"}
    module_number: int
    title_fr: str
    title_en: str
    description_fr: str = ""
    description_en: str = ""
    estimated_hours: int = 20
    bloom_level: str = "understand"
    units: list[SyllabusModuleUnit] = []


class SaveSyllabusRequest(BaseModel):
    modules: list[SyllabusModule]


@router.patch("/{course_id}/syllabus")
async def save_syllabus(
    course_id: uuid.UUID,
    request: SaveSyllabusRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Save edited syllabus structure (modules + units). Replaces existing."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if not request.modules:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one module is required",
        )

    # Delete existing modules and units (cascade)
    await db.execute(sa_delete(Module).where(Module.course_id == course_id))

    # Create new modules and units
    for m in request.modules:
        if not m.units:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Module {m.module_number} must have at least one unit",
            )
        module = Module(
            id=uuid.uuid4(),
            course_id=course_id,
            module_number=m.module_number,
            level=1,
            title_fr=m.title_fr,
            title_en=m.title_en,
            description_fr=m.description_fr,
            description_en=m.description_en,
            estimated_hours=m.estimated_hours,
            bloom_level=m.bloom_level,
        )
        db.add(module)

        for idx, u in enumerate(m.units):
            unit = ModuleUnit(
                id=uuid.uuid4(),
                module_id=module.id,
                unit_number=f"{m.module_number}.{idx + 1}",
                unit_type=u.unit_type,
                title_fr=u.title_fr,
                title_en=u.title_en,
                description_fr=u.description_fr,
                description_en=u.description_en,
                order_index=idx,
            )
            db.add(unit)

    # Update syllabus_json
    course.syllabus_json = [m.model_dump() for m in request.modules]
    course.creation_step = "generated"

    await db.commit()

    logger.info(
        "Syllabus saved",
        course_id=str(course_id),
        modules=len(request.modules),
        admin_id=current_user.id,
    )
    return {
        "status": "saved",
        "modules_count": len(request.modules),
    }


@router.get("/{course_id}/syllabus")
async def get_course_syllabus(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Get full syllabus structure (modules + units) for a course."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    modules_result = await db.execute(
        select(Module).where(Module.course_id == course_id).order_by(Module.module_number)
    )
    modules = modules_result.scalars().all()

    syllabus = []
    for mod in modules:
        units_result = await db.execute(
            select(ModuleUnit)
            .where(ModuleUnit.module_id == mod.id)
            .order_by(ModuleUnit.order_index)
        )
        units = units_result.scalars().all()

        syllabus.append(
            {
                "id": str(mod.id),
                "module_number": mod.module_number,
                "title_fr": mod.title_fr,
                "title_en": mod.title_en,
                "description_fr": mod.description_fr or "",
                "description_en": mod.description_en or "",
                "estimated_hours": mod.estimated_hours,
                "bloom_level": mod.bloom_level or "understand",
                "units": [
                    {
                        "title_fr": u.title_fr,
                        "title_en": u.title_en,
                        "unit_type": u.unit_type or "lesson",
                        "description_fr": u.description_fr or "",
                        "description_en": u.description_en or "",
                    }
                    for u in units
                ],
            }
        )

    return {"modules": syllabus}


class PreviewLessonRequest(BaseModel):
    language: str = "fr"
    country: str = "CI"
    level: int = 1


@router.post("/{course_id}/modules/{module_id}/units/{unit_id}/preview-lesson")
async def preview_lesson(
    course_id: uuid.UUID,
    module_id: uuid.UUID,
    unit_id: str,
    request: PreviewLessonRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
    service: LessonGenerationService = Depends(get_lesson_service),
) -> dict:
    """Generate a lesson preview for admin review before publishing.

    The service comes from the same dependency as the learner lesson endpoints;
    building it here without its Claude service and retriever made every
    preview fail with a TypeError (#2794).
    """
    from app.domain.services.citation_formatter import rewrite_response_citations

    lesson = await service.get_or_generate_lesson(
        module_id=module_id,
        unit_id=unit_id,
        language=request.language,
        country=request.country,
        level=request.level,
        session=db,
        user_id=uuid.UUID(current_user.id),
    )
    await rewrite_response_citations(lesson, db)
    return lesson.model_dump()


class EditContentRequest(BaseModel):
    content: dict


def _invalid_content(message: str, issues: list[dict]) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"error": "invalid_content", "message": message, "issues": issues},
    )


def _schema_issues(exc: Exception) -> list[dict]:
    """Pydantic errors as ValidationIssue-shaped dicts (JSON-safe: loc + msg only)."""
    errors = exc.errors() if hasattr(exc, "errors") else []
    return [
        {
            "severity": "error",
            "code": "schema_invalid",
            "path": ".".join(str(part) for part in err.get("loc", ())),
            "message": str(err.get("msg", "")),
        }
        for err in errors
    ]


def _carry_forward_misconceptions(posted_questions: list, existing: dict | None) -> list:
    """Keep stored option_misconceptions an editor did not send back.

    The field is server-side only, so an editor built from a learner-shaped
    payload would drop it. When a posted question omits the key entirely and
    the stored question with the same id has the same options and answer, the
    stored metadata still describes it and is kept; any change to the options
    or answer means it no longer does, and it is not carried over.
    """
    stored = {
        q.get("id"): q
        for q in ((existing or {}).get("questions") or [])
        if isinstance(q, dict) and q.get("id")
    }
    carried = []
    for question in posted_questions:
        if isinstance(question, dict) and "option_misconceptions" not in question:
            previous = stored.get(question.get("id"))
            if (
                previous is not None
                and previous.get("options") == question.get("options")
                and previous.get("correct_answer") == question.get("correct_answer")
                and previous.get("option_misconceptions") is not None
            ):
                question = {**question, "option_misconceptions": previous["option_misconceptions"]}
        carried.append(question)
    return carried


def _validated_edit(content_type: str, posted: dict, existing: dict | None) -> dict:
    """Validate an admin edit against the schema its read path uses; return what to store.

    The read paths rebuild these models from the stored dict (``QuizContent``,
    ``LessonContent``, ``CaseStudyContent``, ``FlashcardContent``), so an edit
    they cannot parse would break every later read of the row. Quizzes must
    also pass the hard shared MCQ checks (answer leaked into the stem,
    duplicate or empty options, a distractor without a misconception when
    misconceptions are present, duplicate question ids).

    Raises a 422 ``invalid_content`` HTTPException listing ValidationIssue-shaped
    findings.
    """
    from pydantic import ValidationError

    from app.api.v1.schemas.content import CaseStudyContent, FlashcardContent, LessonContent
    from app.api.v1.schemas.quiz import QuizContent
    from app.domain.services import mcq_checks

    # ``unit_id`` is a cache-key sentinel (the summative quiz key, the legacy
    # unit match), not editable content: the stored value always wins.
    unit_id = (existing or {}).get("unit_id", posted.get("unit_id"))
    body = {k: v for k, v in posted.items() if k != "unit_id"}

    try:
        if content_type == "quiz":
            if isinstance(body.get("questions"), list):
                body["questions"] = _carry_forward_misconceptions(body["questions"], existing)
            quiz = QuizContent.model_validate(body)
            for question in quiz.questions:
                question.option_misconceptions = mcq_checks.normalise_option_misconceptions(
                    question.option_misconceptions, len(question.options), question.correct_answer
                )
            defects = mcq_checks.hard_errors(mcq_checks.check_quiz_content(quiz))
            if defects:
                raise _invalid_content(
                    "Quiz content fails the multiple-choice checks",
                    [issue.model_dump() for issue in defects],
                )
            # Stored in the same shape generation writes.
            stored = quiz.model_dump()
        elif content_type == "lesson":
            LessonContent.model_validate(body)
            stored = body
        elif content_type in ("case", "case_study"):
            CaseStudyContent.model_validate(body)
            stored = body
        elif content_type == "flashcard":
            cards = body.get("flashcards")
            if not isinstance(cards, list):
                raise _invalid_content(
                    "Flashcard content needs a 'flashcards' list",
                    [
                        {
                            "severity": "error",
                            "code": "schema_invalid",
                            "path": "flashcards",
                            "message": "expected a list of flashcards",
                        }
                    ],
                )
            for card in cards:
                FlashcardContent.model_validate(card)
            stored = body
        else:
            logger.warning("edit_content: no schema for content type", content_type=content_type)
            stored = body
    except ValidationError as exc:
        raise _invalid_content(
            f"Content does not match the {content_type} schema", _schema_issues(exc)
        ) from exc

    if unit_id is not None:
        stored = {**stored, "unit_id": unit_id}
    return stored


def _user_uuid(user: AuthenticatedUser) -> uuid.UUID | None:
    """The user's id as a UUID, or ``None`` when it is not one."""
    try:
        return uuid.UUID(str(user.id))
    except (TypeError, ValueError):
        return None


@router.put("/{course_id}/content/{content_id}")
async def edit_content(
    course_id: uuid.UUID,
    content_id: uuid.UUID,
    request: EditContentRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Edit generated content and mark as manually edited (locked).

    The posted content is validated against its content type's schema (and,
    for quizzes, the hard multiple-choice checks) before it is saved: a locked
    row is excluded from the quality agent, so a malformed edit would otherwise
    break every later read with no automatic repair. 422 on failure.

    A quiz edit is a new revision of the quiz, like a regeneration: learners
    may hold the current one (mid-attempt, or answers queued offline), so its
    content is saved as a pre-image and ``content_revision`` is bumped. Their
    answers are then graded against the questions they saw, not the edited
    ones. 409 ``revision_conflict`` if that pre-image cannot be written safely.
    """
    from app.domain.models.content import GeneratedContent
    from app.domain.services import content_revisions

    # Locked and re-read: a regeneration committing meanwhile must not be
    # overwritten under its own revision number.
    result = await db.execute(
        content_revisions.locked_for_overwrite(
            select(GeneratedContent).where(GeneratedContent.id == content_id)
        )
    )
    content = result.scalar_one_or_none()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Content not found",
        )

    existing = content.content if isinstance(content.content, dict) else None
    stored = _validated_edit(content.content_type, request.content, existing)
    if content.content_type == "quiz" and stored != existing:
        try:
            await content_revisions.ensure_pre_image(
                db,
                content,
                trigger=content_revisions.ADMIN_EDIT_TRIGGER,
                triggered_by_user_id=_user_uuid(current_user),
            )
        except content_revisions.RevisionConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "revision_conflict", "message": str(exc)},
            ) from exc
        content.content_revision = content_revisions.current_revision(content) + 1
    content.content = stored
    content.is_manually_edited = True
    content.validated = True
    await db.commit()

    logger.info(
        "Content edited and locked",
        content_id=str(content_id),
        admin_id=current_user.id,
    )
    return {
        "id": str(content.id),
        "is_manually_edited": True,
        "validated": True,
    }


class GenerateStructureRequest(BaseModel):
    estimated_hours: int = 20


@router.post("/{course_id}/generate-structure")
async def generate_course_structure(
    course_id: uuid.UUID,
    request: GenerateStructureRequest,
    force: bool = False,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """
    Dispatch a Celery task to generate module outline for a course via Claude API.
    Returns immediately with task_id for polling. Admin only.
    Use force=true to override a stuck 'generating' state (e.g. after worker crash).
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if course.creation_step == "generating" and not force:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A task is already in progress (step: {course.creation_step})",
        )

    await _require_extracted_sources(course, db)

    from app.domain.services.platform_settings_service import SettingsCache

    cache = SettingsCache.instance()
    hard = int(cache.get("ai-syllabus-hard-time-limit-seconds") or 3600)
    soft = int(cache.get("ai-syllabus-soft-time-limit-seconds") or 2700)

    task = generate_course_syllabus.apply_async(
        args=[str(course_id), request.estimated_hours or course.estimated_hours],
        time_limit=hard,
        soft_time_limit=soft,
    )

    course.creation_step = "generating"
    course.syllabus_task_id = task.id
    await db.commit()

    logger.info(
        "Syllabus generation triggered",
        course_id=str(course_id),
        task_id=task.id,
        admin_id=current_user.id,
    )
    return {"task_id": task.id, "status": "started"}


@router.post("/{course_id}/regenerate-syllabus")
async def regenerate_course_syllabus(
    course_id: uuid.UUID,
    mode: str = "reuse",
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Regenerate syllabus for an unpublished course with 0 enrollments.

    mode=reuse (default): reuses cached syllabus_context — skips PDF extraction.
    mode=fresh: clears syllabus_context and re-extracts + re-summarizes from PDFs.
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if course.status == "published":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot regenerate syllabus for a published course",
        )

    enroll_count = await db.execute(
        select(func.count())
        .select_from(UserCourseEnrollment)
        .where(UserCourseEnrollment.course_id == course_id)
    )
    if enroll_count.scalar_one() > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot regenerate syllabus: course has enrolled learners",
        )

    if course.creation_step == "generating":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A generation task is already in progress",
        )

    await _require_extracted_sources(course, db)

    from app.domain.services.platform_settings_service import SettingsCache

    cache = SettingsCache.instance()
    hard = int(cache.get("ai-syllabus-hard-time-limit-seconds") or 3600)
    soft = int(cache.get("ai-syllabus-soft-time-limit-seconds") or 2700)

    cached_resource_text: str | None = None

    if mode == "reuse":
        if not course.syllabus_context:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No cached syllabus context found. Use mode=fresh to re-extract from PDFs.",
            )
        cached_resource_text = course.syllabus_context
    else:
        course.syllabus_context = None

    task = generate_course_syllabus.apply_async(
        args=[str(course_id), course.estimated_hours],
        kwargs={"cached_resource_text": cached_resource_text},
        time_limit=hard,
        soft_time_limit=soft,
    )

    course.creation_step = "generating"
    course.syllabus_task_id = task.id
    await db.commit()

    logger.info(
        "Syllabus regeneration triggered",
        course_id=str(course_id),
        mode=mode,
        task_id=task.id,
        admin_id=current_user.id,
    )
    return {"task_id": task.id, "status": "started", "mode": mode}


@router.get("/{course_id}/generate-status")
async def get_generate_status(
    course_id: uuid.UUID,
    task_id: str | None = None,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Get syllabus generation status for a course."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    modules_result = await db.execute(
        select(Module.id, Module.module_number, Module.title_fr, Module.title_en)
        .where(Module.course_id == course_id)
        .order_by(Module.module_number)
    )
    modules_rows = modules_result.all()
    modules_count = len(modules_rows)

    resolved_task_id = task_id or course.syllabus_task_id

    response: dict = {
        "course_id": str(course_id),
        "modules_count": modules_count,
        "has_modules": modules_count > 0,
        "creation_step": course.creation_step,
        "modules": [
            {
                "id": str(row.id),
                "module_number": row.module_number,
                "title_fr": row.title_fr,
                "title_en": row.title_en,
            }
            for row in modules_rows
        ],
    }

    if resolved_task_id:
        task_result = AsyncResult(resolved_task_id)
        state, meta = _safe_task_meta(task_result)
        response["task"] = {
            "id": resolved_task_id,
            "state": state,
            "meta": meta,
        }

    return response


class DeleteCourseConfirmation(BaseModel):
    confirmation_text: str


@router.delete("/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_course(
    course_id: uuid.UUID,
    body: DeleteCourseConfirmation,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> None:
    """Permanently delete a course and all its related data. Admin only."""
    if body.confirmation_text != "DELETE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation text must be 'DELETE'",
        )

    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    rag_collection_id = course.rag_collection_id
    indexation_task_id = course.indexation_task_id
    syllabus_task_id = course.syllabus_task_id

    if indexation_task_id:
        try:
            AsyncResult(indexation_task_id).revoke(terminate=True)
        except Exception as revoke_exc:
            logger.warning(
                "Could not revoke indexation task during course delete",
                task_id=indexation_task_id,
                course_id=str(course_id),
                error=str(revoke_exc),
            )

    if syllabus_task_id:
        try:
            AsyncResult(syllabus_task_id).revoke(terminate=True)
        except Exception as revoke_exc:
            logger.warning(
                "Could not revoke syllabus task during course delete",
                task_id=syllabus_task_id,
                course_id=str(course_id),
                error=str(revoke_exc),
            )

    if rag_collection_id:
        await db.execute(sa_delete(DocumentChunk).where(DocumentChunk.source == rag_collection_id))

    await db.execute(
        sa_delete(PlacementTestAttempt).where(PlacementTestAttempt.course_id == course_id)
    )

    try:
        await db.delete(course)
        await db.commit()
        logger.info(
            "Admin deleted course",
            admin_id=current_user.id,
            admin_email=current_user.email,
            course_id=str(course_id),
            title_fr=course.title_fr,
            title_en=course.title_en,
        )
    except Exception as exc:
        await db.rollback()
        logger.error("Course delete failed", course_id=str(course_id), error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete course — database error",
        ) from exc

    course_upload_dir = UPLOAD_DIR / str(course_id)
    if course_upload_dir.exists():
        try:
            shutil.rmtree(course_upload_dir)
        except Exception:
            logger.warning(
                "Failed to delete course upload directory",
                course_id=str(course_id),
                path=str(course_upload_dir),
            )

    logger.info("Course deleted", course_id=str(course_id), admin_id=current_user.id)


# ---------------------------------------------------------------------------
# RAG Indexation
# ---------------------------------------------------------------------------


@router.post("/{course_id}/index-resources")
async def trigger_rag_indexation(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Trigger RAG indexation for course resources. Returns Celery task ID.

    Self-heals stuck pointers (#2100): when ``creation_step`` is already
    ``"generating"`` or ``"indexing"`` but the recorded task is dead
    (terminal/evicted/null), the row is reset inline and a fresh task
    enqueued. Only refuses with 409 when a *live* task is genuinely running.
    The SELECT takes a row lock so two simultaneous admin clicks serialize.
    """
    result = await db.execute(select(Course).where(Course.id == course_id).with_for_update())
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if not course.rag_collection_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Course has no rag_collection_id",
        )

    if course.creation_step == "generating":
        # Syllabus generation uses course.syllabus_task_id (separate pointer)
        # — out of scope for this endpoint's self-heal. The syllabus endpoint
        # exposes a `force=true` escape hatch (#2079) for stuck rows.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "SYLLABUS_GENERATION_ACTIVE",
                "message": (
                    "Syllabus generation is still in progress for this course. "
                    "Wait for it to finish, or recover via "
                    "POST /generate-syllabus?force=true."
                ),
                "creation_step": course.creation_step,
            },
        )

    if course.creation_step == "indexing":
        verdict, task_state, _ = _diagnose_indexation_pointer(course, require_progress=False)
        if verdict == "live":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "INDEX_TASK_ACTIVE",
                    "message": (f"Indexation task {course.indexation_task_id} is {task_state}"),
                    "task_id": course.indexation_task_id,
                    "task_state": task_state,
                    "creation_step": course.creation_step,
                },
            )
        logger.info(
            "Self-healing stuck indexation pointer before re-trigger",
            course_id=str(course_id),
            verdict=verdict,
            prior_step=course.creation_step,
            prior_task_id=course.indexation_task_id,
            admin_id=current_user.id,
        )
        course.creation_step = "generated"
        course.indexation_task_id = None

    task = index_course_resources.delay(str(course_id), course.rag_collection_id)

    course.indexation_task_id = task.id
    course.creation_step = "indexing"
    await db.commit()

    logger.info(
        "RAG indexation triggered",
        course_id=str(course_id),
        task_id=task.id,
        admin_id=current_user.id,
    )
    return {"task_id": task.id, "status": "started"}


@router.get("/{course_id}/index-status")
async def get_rag_index_status(
    course_id: uuid.UUID,
    task_id: str | None = None,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Get RAG indexation status for a course."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    # Count existing chunks for this course
    chunk_count = await db.execute(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.source == course.rag_collection_id)
    )
    chunks_indexed = chunk_count.scalar_one()

    # Count source images for this course
    image_count = await db.execute(
        select(func.count())
        .select_from(SourceImage)
        .where(SourceImage.rag_collection_id == course.rag_collection_id)
    )
    images_indexed = image_count.scalar_one()

    # Count chunk↔image join rows. The wizard's recap (#2035) surfaces this
    # as a third row so admins can see when the linker silently failed —
    # cached lessons without source_image_refs were the user-visible symptom.
    link_count = await db.execute(
        select(func.count())
        .select_from(SourceImageChunk)
        .join(SourceImage, SourceImageChunk.source_image_id == SourceImage.id)
        .where(SourceImage.rag_collection_id == course.rag_collection_id)
    )
    links_indexed = link_count.scalar_one()

    response: dict = {
        "course_id": str(course_id),
        "rag_collection_id": course.rag_collection_id,
        "chunks_indexed": chunks_indexed,
        "images_indexed": images_indexed,
        "links_indexed": links_indexed,
        "indexed": chunks_indexed > 0,
        # What the publish gate will refuse on (#2663), so screens can warn first.
        "unindexed_sources": await _unindexed_source_names(course, db),
    }

    # Prefer the course's live run over the id the wizard started with: a
    # finished run may have handed the course to a follow-up run for files that
    # arrived meanwhile (#2787), and the wizard must not stop polling too early.
    effective_task_id = course.indexation_task_id or task_id
    if effective_task_id:
        task_result = AsyncResult(effective_task_id)
        state, meta = _safe_task_meta(task_result)

        # Self-heal Redis-evicted task pointers (#2085). When a worker dies
        # via SIGKILL (deploy, OOM, container restart) Celery callbacks
        # don't run, so courses.indexation_task_id can outlive its task.
        # AsyncResult on an evicted/unknown task returns state=PENDING with
        # an empty meta — indistinguishable from a freshly-enqueued task
        # *unless* the course already has indexed data (chunks/images
        # committed mid-run). When both conditions hold, the pointer is
        # provably dead; null it on read so the wizard returns to a clean
        # state without admin intervention.
        is_evicted_pointer = (
            state == "PENDING"
            and not meta
            and effective_task_id == course.indexation_task_id
            and (chunks_indexed > 0 or images_indexed > 0)
        )
        is_zombie = effective_task_id == course.indexation_task_id and _is_zombie_task(
            state, meta, chunks_indexed, images_indexed
        )
        if is_evicted_pointer or is_zombie:
            course.indexation_task_id = None
            await db.commit()
            logger.info(
                "Cleared stale indexation_task_id pointer",
                course_id=str(course_id),
                task_id=effective_task_id,
                reason="zombie" if is_zombie else "evicted",
                task_state=state,
            )
        else:
            response["task"] = {
                "id": effective_task_id,
                "state": state,
                "step": meta.get("step"),
                "step_label": meta.get("step_label"),
                "progress": meta.get("progress", 0),
                "files_total": meta.get("files_total", 0),
                "files_processed": meta.get("files_processed", 0),
                "current_file": meta.get("current_file"),
                "chunks_processed": meta.get("chunks_processed", 0),
                "estimated_seconds_remaining": meta.get("estimated_seconds_remaining"),
                # Set when the task stopped at its time budget (#2659): the run
                # still succeeds, but these sources need a re-index.
                "partial": bool(meta.get("partial")),
                "text_incomplete": meta.get("text_incomplete") or [],
                "images_incomplete": meta.get("images_incomplete") or [],
            }

    return response


@router.post("/{course_id}/cancel-indexation", response_model=CourseResponse)
async def cancel_indexation(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> CourseResponse:
    """Revoke a running RAG indexation task and reset the course back to 'generated'.

    Safe to call even when the task has already failed or is stale — idempotent.
    After this call the admin can re-trigger indexation via POST /index-resources.
    """
    result = await db.execute(
        select(Course).options(selectinload(Course.modules)).where(Course.id == course_id)
    )
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if course.creation_step not in ("indexing", "generated"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel: course is at step '{course.creation_step}', not in an indexing state.",
        )

    if course.indexation_task_id:
        try:
            task_result = AsyncResult(course.indexation_task_id)
            task_result.revoke(terminate=True, signal="SIGTERM")
            logger.info(
                "Celery task revoked",
                task_id=course.indexation_task_id,
                course_id=str(course_id),
                admin_id=current_user.id,
            )
        except Exception as revoke_exc:
            logger.warning(
                "Could not revoke Celery task (may have already finished)",
                task_id=course.indexation_task_id,
                error=str(revoke_exc),
            )

    course.creation_step = "generated"
    course.indexation_task_id = None
    await db.commit()
    await db.refresh(course)
    img_count = await _fetch_image_count(db, course.rag_collection_id)

    logger.info(
        "Indexation cancelled, creation_step reset to 'generated'",
        course_id=str(course_id),
        admin_id=current_user.id,
    )
    return _course_to_response(course, image_count=img_count)


@router.post("/{course_id}/reindex-images")
async def trigger_image_reindexation(
    course_id: uuid.UUID,
    clear_old: bool = True,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Trigger image-only re-indexation for course resources.

    Allowed at any creation_step (indexed, published, etc.) since it only touches images.
    Does not re-embed text — no OpenAI cost. Only needs MinIO credentials.
    Returns task_id for polling via the existing index-status endpoint.

    Args:
        clear_old: If True (default), deletes existing images before re-extracting.
            Set to False to append without clearing.
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if not course.rag_collection_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Course has no rag_collection_id",
        )

    task = reindex_course_images.delay(str(course_id), course.rag_collection_id, clear_old)

    course.indexation_task_id = task.id
    await db.commit()

    logger.info(
        "Image re-indexation triggered",
        course_id=str(course_id),
        task_id=task.id,
        admin_id=current_user.id,
    )
    return {"task_id": task.id, "status": "started"}


@router.post("/{course_id}/relink-images")
async def relink_images(
    course_id: uuid.UUID,
    clear_old: bool = False,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Re-run the chunk↔image linker without re-embedding or re-extracting.

    The linker is fast (single SELECT + simple Python pairing logic, ~1s for
    several hundred images) and does not call any external APIs. Useful when:

    - The linker was deployed in an updated form (regex change, new heuristic)
      and existing courses need their join table refreshed.
    - A previous indexation run had a transient linker failure and the recap
      shows red on the Liens row.

    `clear_old=True` purges existing junction rows for this course's
    rag_collection before re-running, so the looser regex from #2038 can
    fully re-evaluate. Default `False` keeps existing rows (linker is
    idempotent and only adds new pairs).

    Powers the wizard's "Relancer le linker" button on the Linker step
    (#2044).
    """
    from app.ai.rag.image_linker import ImageLinker

    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")
    if not course.rag_collection_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Course has no rag_collection_id",
        )

    linker = ImageLinker()
    cleared = 0
    if clear_old:
        cleared = await linker.clear_links_for_source(source=course.rag_collection_id, session=db)

    links_added = await linker.link_images_to_chunks(source=course.rag_collection_id, session=db)
    await db.commit()

    logger.info(
        "Linker re-run",
        course_id=str(course_id),
        rag_collection_id=course.rag_collection_id,
        cleared=cleared,
        links_added=links_added,
        admin_id=current_user.id,
    )
    return {
        "links_added": links_added,
        "cleared": cleared,
    }


# ---------------------------------------------------------------------------
# Resource Upload
# ---------------------------------------------------------------------------

ALLOWED_RESOURCE_TYPES = {"application/pdf"}
MAX_RESOURCE_SIZE = 100 * 1024 * 1024  # 100 MB


@router.get("/{course_id}/resources")
async def list_course_resources(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """List a course's uploaded resources with their real extraction + indexation status.

    DB-driven (CourseResource is the source of truth), not disk-driven: a resource
    whose file is missing/failed (#2424), deduped (no file on disk), or saved with an
    uppercase ``.PDF`` would otherwise be invisible. Each entry carries
    ``chunks_indexed`` — the count of DocumentChunk rows tied to this resource via
    ``course_resource_id`` — which is the definitive "this source is actually used in
    RAG" signal admins need (>0 = used, 0 = not used).
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    from app.domain.models.course_resource import CourseResource

    db_resources_result = await db.execute(
        select(CourseResource)
        .where(CourseResource.course_id == course_id)
        .order_by(CourseResource.extracted_at)
    )
    db_resources = list(db_resources_result.scalars().all())
    has_text = {r.id: _has_body_text(r.raw_text) for r in db_resources}

    # Per-resource indexed-chunk counts in one grouped query (mirrors the
    # aggregate count in /index-status). Legacy chunks with NULL
    # course_resource_id are uncounted, but they make `indexed` unknown.
    chunks_by_resource, has_unlinked = await _chunk_attribution(db, course.rag_collection_id)
    coverage = _source_index_coverage(
        [
            (r.id, r.filename, r.parent_filename, r.extraction_status, has_text[r.id])
            for r in db_resources
        ],
        chunks_by_resource,
        has_unlinked,
    )

    course_dir = UPLOAD_DIR / str(course_id)

    def _disk_file(stem: str):
        # Case-insensitive: files uploaded as ".PDF" were written verbatim (#2424).
        if not course_dir.exists():
            return None
        for candidate in course_dir.glob("*"):
            if candidate.suffix.lower() == ".pdf" and candidate.stem == stem:
                return candidate
        return None

    files = []
    for r in db_resources:
        disk = _disk_file(r.filename)
        stat = disk.stat() if disk else None
        files.append(
            {
                "resource_id": str(r.id),
                "name": disk.name if disk else f"{r.filename}.pdf",
                "size_bytes": stat.st_size if stat else None,
                "uploaded_at": (
                    datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat()
                    if stat
                    else r.extracted_at.isoformat()
                ),
                "extraction_status": r.extraction_status,
                "char_count": r.char_count,
                # False once extraction is done but found no page text — a
                # scanned PDF the course can't use (#2787).
                "has_text": has_text[r.id],
                "chunks_indexed": chunks_by_resource.get(r.id, 0),
                # Accounts for split parts sharing one file's chunks (#2663).
                "indexed": coverage[r.id],
                "on_disk": disk is not None,
            }
        )

    return {"course_id": str(course_id), "files": files}


@router.post("/{course_id}/resources", status_code=status.HTTP_201_CREATED)
async def upload_course_resource(
    course_id: uuid.UUID,
    file: UploadFile = File(...),
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Upload a PDF resource for a course.

    Validates the file, saves bytes to disk, creates a CourseResource row in
    "pending" state, and enqueues extract_course_resource to run extraction +
    optional chapter split in the background. Returns 201 immediately.
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    content_type = file.content_type or ""
    if content_type not in ALLOWED_RESOURCE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only PDF files are accepted. Got: {content_type}",
        )

    data = await file.read()
    if len(data) > MAX_RESOURCE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds maximum size of 100MB",
        )

    if not data.startswith(b"%PDF"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File does not appear to be a valid PDF",
        )

    file_hash = hashlib.sha256(data).hexdigest()

    safe_name = re.sub(r"[^\w.\-]", "_", Path(file.filename or "resource.pdf").name)
    # Normalise the extension to a lowercase ".pdf". Files uploaded with an
    # uppercase ".PDF" were written verbatim, but extract_course_resource looks
    # for "<stem>.pdf" and globs "*.pdf" — both case-sensitive on Linux — so the
    # source was silently dropped ("PDF file not found on disk").
    if safe_name.lower().endswith(".pdf"):
        safe_name = safe_name[: -len(".pdf")] + ".pdf"
    else:
        safe_name += ".pdf"

    # File-hash dedup: if an identical PDF was already extracted for any course,
    # create a thin CourseResource reference that inherits the donor's text and
    # skips the (expensive) extraction task.
    donor_result = await db.execute(
        select(CourseResource)
        .where(
            CourseResource.file_hash == file_hash,
            CourseResource.extraction_status == EXTRACTION_STATUS_DONE,
        )
        .limit(1)
    )
    donor = donor_result.scalar_one_or_none()

    if donor is not None:
        # Still write the PDF to disk. Image indexation globs course_dir for
        # *.pdf and process_pdf_images requires the file, so without the bytes a
        # deduped course gets text but ZERO images. Writing here keeps the
        # skip-extraction-task optimization (text is inherited from the donor)
        # while letting the image pipeline run — its image_hash donor-clone then
        # reuses the donor's MinIO/Claude output at near-zero cost. #2548
        course_dir = UPLOAD_DIR / str(course_id)
        course_dir.mkdir(parents=True, exist_ok=True)
        (course_dir / safe_name).write_bytes(data)

        new_stem = Path(safe_name).stem
        donor_parts = await _donor_parts(db, donor)
        if len(donor_parts) > 1:
            # A large PDF is stored as one row per part, and only part 1 carries
            # file_hash. Copy every part, renamed after this upload the way
            # extract_course_resource names them, or the course only gets part
            # 1's text (#2780).
            copies = [
                (f"{new_stem}_part{n}", new_stem, part)
                for n, part in enumerate(donor_parts, start=1)
            ]
        else:
            copies = [(new_stem, donor.parent_filename, donor)]

        created: list[CourseResource] = []
        for idx, (filename, parent_filename, source) in enumerate(copies):
            created.append(
                CourseResource(
                    course_id=course_id,
                    filename=filename,
                    parent_filename=parent_filename,
                    raw_text=source.raw_text,
                    toc_json=source.toc_json,
                    char_count=source.char_count,
                    content_hash=source.content_hash,
                    file_hash=file_hash if idx == 0 else None,
                    summary_text=source.summary_text,
                    summary_model=source.summary_model,
                    summary_status=source.summary_status,
                    extraction_status=EXTRACTION_STATUS_DONE,
                )
            )
        db.add_all(created)
        resource = created[0]
        if course.creation_step == "upload":
            course.creation_step = "info"
        await db.commit()
        await db.refresh(resource)
        logger.info(
            "Course resource deduped from existing file_hash — skipped extraction",
            course_id=str(course_id),
            filename=safe_name,
            file_hash=file_hash,
            donor_id=str(donor.id),
            resource_id=str(resource.id),
        )
        return {
            "course_id": str(course_id),
            "name": safe_name,
            "size_bytes": len(data),
            "resource_id": str(resource.id),
            "extraction_status": EXTRACTION_STATUS_DONE,
        }

    course_dir = UPLOAD_DIR / str(course_id)
    course_dir.mkdir(parents=True, exist_ok=True)
    dest = course_dir / safe_name
    dest.write_bytes(data)

    from app.tasks.resource_extraction import extract_course_resource

    resource = CourseResource(
        course_id=course_id,
        filename=Path(safe_name).stem,
        parent_filename=None,
        raw_text="",
        char_count=0,
        file_hash=file_hash,
        extraction_status=EXTRACTION_STATUS_PENDING,
    )
    db.add(resource)

    if course.creation_step == "upload":
        course.creation_step = "info"

    await db.commit()
    await db.refresh(resource)

    extract_course_resource.delay(str(resource.id))

    logger.info(
        "Course resource uploaded — extraction enqueued",
        course_id=str(course_id),
        filename=safe_name,
        size_bytes=len(data),
        resource_id=str(resource.id),
        admin_id=current_user.id,
    )

    return {
        "course_id": str(course_id),
        "name": safe_name,
        "size_bytes": len(data),
        "resource_id": str(resource.id),
        "extraction_status": EXTRACTION_STATUS_PENDING,
    }


@router.delete("/{course_id}/resources/{filename}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_course_resource(
    course_id: uuid.UUID,
    filename: str,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> None:
    """Delete an uploaded resource file from a course."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    safe_name = re.sub(r"[^\w.\-]", "_", Path(filename).name)
    file_path = UPLOAD_DIR / str(course_id) / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")

    file_path.unlink()
    logger.info(
        "Course resource deleted",
        course_id=str(course_id),
        filename=safe_name,
        admin_id=current_user.id,
    )


# ---------------------------------------------------------------------------
# Content Pre-generation
# ---------------------------------------------------------------------------


class GenerateContentRequest(BaseModel):
    language: str = "fr"
    country: str = "CI"
    level: int = 1


@router.post("/{course_id}/modules/{module_id}/generate-content")
async def admin_generate_module_content(
    course_id: uuid.UUID,
    module_id: uuid.UUID,
    request: GenerateContentRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Trigger lesson content generation for all units in a module. Admin only.

    Allows admins to pre-generate and verify lesson quality before learners access it.
    Returns task IDs that can be polled for status.
    """
    course_result = await db.execute(select(Course).where(Course.id == course_id))
    course = course_result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    await _require_indexed_sources(course, db)

    module_result = await db.execute(
        select(Module).where(Module.id == module_id, Module.course_id == course_id)
    )
    module = module_result.scalar_one_or_none()
    if not module:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Module not found in this course"
        )

    units_result = await db.execute(
        select(ModuleUnit).where(ModuleUnit.module_id == module_id).order_by(ModuleUnit.order_index)
    )
    units = units_result.scalars().all()

    if not units:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Module has no units. Generate the syllabus first.",
        )

    dispatched = []
    for unit in units:
        unit_id = unit.unit_number
        task = generate_lesson_task.delay(
            str(module_id),
            unit_id,
            request.language,
            request.country,
            request.level,
        )
        dispatched.append({"unit_id": unit_id, "task_id": task.id})

    logger.info(
        "Admin triggered content generation for module",
        course_id=str(course_id),
        module_id=str(module_id),
        units_count=len(dispatched),
        admin_id=current_user.id,
    )

    return {
        "course_id": str(course_id),
        "module_id": str(module_id),
        "module_number": module.module_number,
        "units_dispatched": len(dispatched),
        "tasks": dispatched,
    }


# ---------------------------------------------------------------------------
# Pre-Assessment Generation
# ---------------------------------------------------------------------------


class GeneratePreAssessmentRequest(BaseModel):
    language: str = "fr"


@router.post("/{course_id}/generate-preassessment")
async def trigger_preassessment_generation(
    course_id: uuid.UUID,
    request: GeneratePreAssessmentRequest,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Dispatch a Celery task to generate a 20-question pre-assessment via Claude + RAG.

    Requires:
    - Course must exist
    - preassessment_enabled=true on the course
    - RAG indexation must be complete (chunks > 0)

    Returns task_id for status polling. Admin only.
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    if not course.preassessment_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pre-assessment is not enabled for this course. "
            "Set preassessment_enabled=true first.",
        )

    if not course.rag_collection_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Course has no rag_collection_id. Upload and index resources first.",
        )

    chunk_count_result = await db.execute(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.source == course.rag_collection_id)
    )
    if chunk_count_result.scalar_one() == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No RAG content indexed for this course. "
            "Upload resources and run indexation first.",
        )

    language = request.language if request.language in ("fr", "en") else "fr"

    in_progress_result = await db.execute(
        select(CoursePreAssessment.generation_task_id)
        .where(
            CoursePreAssessment.course_id == course_id,
            CoursePreAssessment.language == language,
            CoursePreAssessment.generation_task_id.is_not(None),
        )
        .order_by(CoursePreAssessment.created_at.desc())
        .limit(1)
    )
    existing_task_id = in_progress_result.scalar_one_or_none()
    if existing_task_id:
        existing_result = AsyncResult(existing_task_id)
        if existing_result.state in ("STARTED", "GENERATING"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A pre-assessment generation is already in progress (task {existing_task_id}). "
                "Wait for it to complete before dispatching a new one.",
            )

    task = generate_course_preassessment.delay(str(course_id), language)

    logger.info(
        "Pre-assessment generation triggered",
        course_id=str(course_id),
        language=language,
        task_id=task.id,
        admin_id=current_user.id,
    )

    return {"task_id": task.id, "status": "started"}


@router.post("/{course_id}/validate-preassessment")
async def validate_preassessment(
    course_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Mark all pre-assessments for a course as validated. Admin only."""
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    preassessment_result = await db.execute(
        select(CoursePreAssessment).where(CoursePreAssessment.course_id == course_id)
    )
    preassessments = preassessment_result.scalars().all()
    if not preassessments:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No pre-assessment found for this course",
        )

    for pa in preassessments:
        pa.validated = True

    await db.commit()
    logger.info(
        "Pre-assessment validated",
        course_id=str(course_id),
        admin_id=current_user.id,
        count=len(preassessments),
    )
    return {"course_id": str(course_id), "validated": True, "count": len(preassessments)}


@router.get("/{course_id}/preassessment-status")
async def get_preassessment_status(
    course_id: uuid.UUID,
    task_id: str | None = None,
    current_user: AuthenticatedUser = Depends(require_role(UserRole.admin, UserRole.sub_admin)),
    db=Depends(get_db_session),
) -> dict:
    """Get pre-assessment generation status and existing pre-assessment metadata.

    Returns:
    - task status if task_id provided
    - existing pre-assessment metadata if already generated
    """
    result = await db.execute(select(Course).where(Course.id == course_id))
    course = result.scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")

    preassessment_result = await db.execute(
        select(CoursePreAssessment)
        .where(CoursePreAssessment.course_id == course_id)
        .order_by(CoursePreAssessment.created_at.desc())
    )
    preassessments = preassessment_result.scalars().all()

    response: dict = {
        "course_id": str(course_id),
        "preassessment_enabled": course.preassessment_enabled,
        "preassessments": [
            {
                "id": str(pa.id),
                "language": pa.language,
                "question_count": pa.question_count,
                "generated_by": pa.generated_by,
                "created_at": pa.created_at.isoformat(),
            }
            for pa in preassessments
        ],
    }

    if task_id:
        task_result = AsyncResult(task_id)
        state, meta = _safe_task_meta(task_result)
        response["task"] = {
            "id": task_id,
            "state": state,
            "step": meta.get("step"),
            "progress": meta.get("progress", 0),
            "question_count": meta.get("question_count", 0),
            "preassessment_id": meta.get("preassessment_id"),
        }

    return response

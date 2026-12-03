"""RAG pipeline for processing documents into searchable chunks with embeddings."""

import asyncio
import hashlib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.rag.chunker import (
    TextChunker,
    detect_language,
    extract_pages_from_pdf,
)
from app.ai.rag.embeddings import EmbeddingService
from app.ai.rag.image_extractor import PDFImageExtractor
from app.ai.rag.image_linker import ImageLinker
from app.ai.translation import (
    classify_figure,
    extract_flowchart_structure,
    extract_label_positions,
    read_figure_caption,
    render_overlay_svg,
    render_svg,
    translate_figure_caption,
    translate_labels,
    translate_structure,
)
from app.domain.models.document_chunk import DocumentChunk
from app.domain.models.source_image import SourceImage
from app.infrastructure.persistence.database import async_session_factory
from app.infrastructure.storage.s3 import S3StorageService

logger = structlog.get_logger()

# Images of one PDF processed at the same time when no setting overrides it
# (#2781). Bounded because every image makes several provider calls and some
# tiers rate-limit hard (staging logged 429s on Moonshot).
_DEFAULT_IMAGE_CONCURRENCY = 4


def _image_concurrency() -> int:
    """The ``rag-image-concurrency`` platform setting, at least 1."""
    from app.domain.services.platform_settings_service import SettingsCache

    try:
        value = int(
            SettingsCache.instance().get("rag-image-concurrency", _DEFAULT_IMAGE_CONCURRENCY)
            or _DEFAULT_IMAGE_CONCURRENCY
        )
    except (TypeError, ValueError):
        value = _DEFAULT_IMAGE_CONCURRENCY
    return max(1, value)


async def _run_all_or_raise(coros: list) -> None:
    """Run ``coros`` as tasks; on the first failure cancel the rest and re-raise it.

    Unlike ``asyncio.gather``, no task keeps running (and using the shared
    session) after one fails, and unlike ``TaskGroup`` the original exception
    is raised as is — callers match ``SoftTimeLimitExceeded`` by type.
    """
    tasks = [asyncio.ensure_future(c) for c in coros]
    if not tasks:
        return
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
            raise result


# Keys per lookup query in storage_keys_in_use — keeps the IN lists well under
# asyncpg's bind-parameter limit when a whole course is cleared.
_KEY_LOOKUP_BATCH = 500


async def storage_keys_in_use(
    session: AsyncSession,
    keys: set[str],
    deleting_ids: set[Any],
) -> set[str]:
    """Return the subset of ``keys`` still referenced by a row outside ``deleting_ids``.

    Cross-course dedup (#2542/#2580) clones ``source_images`` rows with the
    donor's ``storage_key``/``storage_key_fr``, so one MinIO object can back
    rows in many courses. Deleting rows must only delete an object when no
    surviving row points at it — otherwise the other courses' figures break
    (#2779). Rows in ``deleting_ids`` are excluded in Python rather than with a
    ``NOT IN`` list, so the query size depends only on the number of keys.
    """
    if not keys:
        return set()
    in_use: set[str] = set()
    key_list = sorted(keys)
    for start in range(0, len(key_list), _KEY_LOOKUP_BATCH):
        batch = key_list[start : start + _KEY_LOOKUP_BATCH]
        result = await session.execute(
            select(SourceImage.id, SourceImage.storage_key, SourceImage.storage_key_fr).where(
                or_(
                    SourceImage.storage_key.in_(batch),
                    SourceImage.storage_key_fr.in_(batch),
                )
            )
        )
        for row_id, key, key_fr in result.all():
            if row_id in deleting_ids:
                continue
            if key in keys:
                in_use.add(key)
            if key_fr in keys:
                in_use.add(key_fr)
    return in_use


class RAGPipeline:
    """Main pipeline for processing documents and populating the vector database."""

    def __init__(
        self, embedding_service: EmbeddingService, chunk_size: int = 512, overlap_size: int = 50
    ):
        self.embedding_service = embedding_service
        self.chunker = TextChunker(chunk_size=chunk_size, overlap_size=overlap_size)

    async def process_pdf_document(
        self,
        pdf_path: str | Path,
        source: str,
        level: int | None = None,
        session: AsyncSession | None = None,
        course_resource_id: UUID | None = None,
        content_hash: str | None = None,
    ) -> int:
        """
        Process a single PDF document through the complete RAG pipeline.

        Args:
            pdf_path: Path to the PDF file
            source: Source identifier (e.g., "donaldson", "triola")
            level: Optional difficulty level (1-4)
            session: Database session (will create one if not provided)
            course_resource_id: FK back to ``course_resources.id`` (#2186) so
                stored chunks know their originating PDF.
            content_hash: SHA-256 of the resource's extracted text. When set,
                the pipeline checks if another course already has chunks for
                this content and clones them instead of re-embedding.

        Returns:
            Number of chunks processed
        """
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")

        # Idempotent re-index: drop this resource's existing chunks first so a
        # re-run replaces rather than appends. _store_chunks' (source, chunk_index,
        # content) guard isn't stable across runs (chunk_index resets per page) and
        # the clone path has no guard at all, so without this a re-index doubles the
        # chunk count. Scoped strictly by course_resource_id — siblings untouched. #2534
        if course_resource_id:
            async with async_session_factory() as _clear_session:
                await self.clear_resource_chunks(source, course_resource_id, _clear_session)

        # Content-hash dedup: clone from a donor course instead of re-embedding.
        if content_hash and course_resource_id:
            async with async_session_factory() as _dedup_session:
                donors = await self._find_donor_chunks(
                    content_hash, course_resource_id, _dedup_session
                )
                if donors:
                    cloned = await self._clone_chunks(
                        donors, source, course_resource_id, _dedup_session
                    )
                    logger.info(
                        "Cloned chunks from donor — skipped embedding API",
                        cloned=cloned,
                        source=source,
                        content_hash=content_hash,
                    )
                    return cloned

        logger.info("Starting PDF processing", pdf_path=str(pdf_path), source=source)

        # Extract text per page so each chunk can record its page number.
        # The image linker's contextual matching joins on chunk.page == image.page_number;
        # before #2038 this was always None and that match path was dead.
        try:
            pages = extract_pages_from_pdf(str(pdf_path))
        except Exception as e:
            logger.error("Failed to extract text from PDF", pdf_path=str(pdf_path), error=str(e))
            raise

        if not pages:
            logger.warning("No text extracted from PDF", pdf_path=str(pdf_path))
            return 0

        # Sample first 5 pages for language detection — full document join would
        # waste memory on a 600-page textbook for the same answer.
        sample = " ".join(t for _, t in pages[:5])
        language = detect_language(sample)
        total_chars = sum(len(t) for _, t in pages)
        logger.info(
            "Detected language",
            language=language,
            text_length=total_chars,
            page_count=len(pages),
        )

        # Chunk page-by-page so each emitted DocumentChunk inherits its page.
        chunks = []
        for page_num, page_text in pages:
            if not page_text.strip():
                continue
            chunks.extend(
                self.chunker.chunk_document(
                    text=page_text,
                    source=source,
                    level=level,
                    language=language,
                    page=page_num,
                    course_resource_id=course_resource_id,
                )
            )

        if not chunks:
            logger.warning("No chunks created from document", pdf_path=str(pdf_path))
            return 0

        logger.info("Created chunks", chunk_count=len(chunks))

        # Generate embeddings
        chunk_texts = [chunk.content for chunk in chunks]
        embeddings = await self.embedding_service.generate_embeddings_batch(chunk_texts)

        # Store in database
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._store_chunks(chunks, embeddings, session)
        else:
            return await self._store_chunks(chunks, embeddings, session)

    async def _store_chunks(
        self,
        chunks: list[Any],  # DocumentChunk from chunker
        embeddings: list[list[float]],
        session: AsyncSession,
    ) -> int:
        """Store chunks and embeddings in the database."""
        if len(chunks) != len(embeddings):
            raise ValueError("Mismatch between chunks and embeddings count")

        stored_count = 0

        # Skip a chunk whose (source, chunk_index, content) is already stored or
        # already queued in this batch — the same rule as before, but with one
        # lookup per source instead of one SELECT per chunk (#2781).
        seen: set[tuple[str, int, str]] = set()
        for src in {c.source for c in chunks}:
            rows = await session.execute(
                select(DocumentChunk.chunk_index, func.md5(DocumentChunk.content)).where(
                    DocumentChunk.source == src
                )
            )
            seen.update((src, chunk_index, digest) for chunk_index, digest in rows.all())

        for chunk_data, embedding in zip(chunks, embeddings, strict=False):
            key = (
                chunk_data.source,
                chunk_data.chunk_index,
                hashlib.md5(chunk_data.content.encode("utf-8")).hexdigest(),
            )
            if key in seen:
                logger.debug(
                    "Chunk already exists, skipping",
                    source=chunk_data.source,
                    chunk_index=chunk_data.chunk_index,
                )
                continue
            seen.add(key)

            # Create database model
            db_chunk = DocumentChunk(
                id=uuid4(),
                content=chunk_data.content,
                embedding=embedding,
                source=chunk_data.source,
                chapter=chunk_data.chapter,
                page=chunk_data.page,
                level=chunk_data.level,
                language=chunk_data.language,
                token_count=chunk_data.token_count,
                chunk_index=chunk_data.chunk_index,
                course_resource_id=getattr(chunk_data, "course_resource_id", None),
            )

            session.add(db_chunk)
            stored_count += 1

        await session.commit()
        logger.info("Stored chunks in database", stored_count=stored_count)

        return stored_count

    async def _find_donor_chunks(
        self,
        content_hash: str,
        new_resource_id: UUID,
        session: AsyncSession,
    ) -> list[DocumentChunk]:
        """Return existing chunks from exactly ONE other course resource sharing content_hash.

        A source PDF may have been indexed in several prior courses — each keeps its own
        `document_chunks` rows. Matching donors across *all* of them and cloning the union
        multiplies the new collection by the number of prior courses (e.g. a file indexed
        in 2 courses yields 2× the chunks). So pick a single donor resource and clone only
        its chunks. #2542

        Uses ix_course_resources_content_hash + ix_document_chunks_course_resource_id.
        """
        from app.domain.models.course_resource import CourseResource

        # Choose one donor resource deterministically (lowest id) so a re-run clones from
        # the same donor. Restricting to a single resource_id — not just content_hash — is
        # what prevents the cross-course multiplication.
        donor_resource_id = (
            await session.execute(
                select(DocumentChunk.course_resource_id)
                .join(CourseResource, CourseResource.id == DocumentChunk.course_resource_id)
                .where(
                    CourseResource.content_hash == content_hash,
                    DocumentChunk.course_resource_id != new_resource_id,
                    DocumentChunk.course_resource_id.is_not(None),
                )
                .order_by(DocumentChunk.course_resource_id)
                .limit(1)
            )
        ).scalar_one_or_none()

        if donor_resource_id is None:
            return []

        result = await session.execute(
            select(DocumentChunk)
            .where(DocumentChunk.course_resource_id == donor_resource_id)
            .order_by(DocumentChunk.chunk_index)
            .limit(5000)
        )
        return list(result.scalars().all())

    async def _clone_chunks(
        self,
        donor_chunks: list[DocumentChunk],
        new_source: str,
        new_resource_id: UUID,
        session: AsyncSession,
    ) -> int:
        """Insert copies of donor_chunks under new_source/new_resource_id without re-embedding.

        Deduplicates on ``(content, page, chunk_index)`` while cloning: a donor collection
        may itself hold duplicate rows (historical over-cloning compounded the count across
        course generations), and we must not carry that into the new collection. The key
        uniquely identifies a logical chunk within one document, so collapsing it is safe.
        #2542
        """
        cloned = 0
        seen: set[tuple[str, int | None, int]] = set()
        for donor in donor_chunks:
            key = (donor.content, donor.page, donor.chunk_index)
            if key in seen:
                continue
            seen.add(key)
            db_chunk = DocumentChunk(
                id=uuid.uuid4(),
                content=donor.content,
                embedding=donor.embedding,
                source=new_source,
                chapter=donor.chapter,
                page=donor.page,
                level=donor.level,
                language=donor.language,
                token_count=donor.token_count,
                chunk_index=donor.chunk_index,
                course_resource_id=new_resource_id,
            )
            session.add(db_chunk)
            cloned += 1
        await session.commit()
        return cloned

    async def _find_donor_images(
        self,
        file_hash: str | None,
        content_hash: str | None,
        new_resource_id: UUID,
        session: AsyncSession,
    ) -> list[SourceImage]:
        """Return source images from exactly ONE other course resource that shares
        this PDF's identity, so they can be cloned instead of re-extracted (#2580).

        Prefers an exact ``file_hash`` match (identical bytes ⇒ identical images) and
        falls back to ``content_hash`` (same extracted text). Restricts to a single
        donor resource — mirroring _find_donor_chunks (#2542) — so a PDF indexed in
        several prior courses doesn't multiply the cloned image count.

        Uses ix_source_images_course_resource_id + the course_resources hash indexes.
        """
        from app.domain.models.course_resource import CourseResource

        async def _pick_donor(column: Any, value: str | None) -> UUID | None:
            if not value:
                return None
            # Only resources that actually produced images are candidates (the join
            # drops donors with zero source_images), and we pick one deterministically
            # (lowest id) so a re-run clones from the same donor.
            return (
                await session.execute(
                    select(SourceImage.course_resource_id)
                    .join(
                        CourseResource,
                        CourseResource.id == SourceImage.course_resource_id,
                    )
                    .where(
                        column == value,
                        SourceImage.course_resource_id != new_resource_id,
                        SourceImage.course_resource_id.is_not(None),
                    )
                    .order_by(SourceImage.course_resource_id)
                    .limit(1)
                )
            ).scalar_one_or_none()

        donor_resource_id = await _pick_donor(CourseResource.file_hash, file_hash)
        if donor_resource_id is None:
            donor_resource_id = await _pick_donor(CourseResource.content_hash, content_hash)
        if donor_resource_id is None:
            return []

        result = await session.execute(
            select(SourceImage)
            .where(SourceImage.course_resource_id == donor_resource_id)
            .order_by(SourceImage.page_number, SourceImage.figure_number)
        )
        return list(result.scalars().all())

    async def _clone_source_images(
        self,
        donor_images: list[SourceImage],
        new_source: str,
        new_rag_collection_id: str | None,
        new_resource_id: UUID,
        session: AsyncSession,
    ) -> int:
        """Insert copies of donor_images under the new source/resource without
        re-extracting the PDF or re-running MinIO/OpenAI/Claude (#2580).

        Reuses exactly the fields the per-image image_hash donor path reuses. Since
        the donor images come from the same PDF (matched by file/content hash), their
        positional metadata is identical to what re-extraction would produce, so it is
        copied verbatim.
        """
        cloned = 0
        for donor in donor_images:
            session.add(
                SourceImage(
                    id=uuid4(),
                    source=new_source,
                    rag_collection_id=new_rag_collection_id,
                    course_resource_id=new_resource_id,
                    image_hash=donor.image_hash,
                    # Expensive computed fields reused from donor:
                    storage_key=donor.storage_key,
                    storage_url=donor.storage_url,
                    storage_key_fr=donor.storage_key_fr,
                    storage_url_fr=donor.storage_url_fr,
                    embedding=donor.embedding,
                    caption_fr=donor.caption_fr,
                    caption_en=donor.caption_en,
                    alt_text_fr=donor.alt_text_fr,
                    alt_text_en=donor.alt_text_en,
                    figure_kind=donor.figure_kind,
                    image_type=donor.image_type,
                    width=donor.width,
                    height=donor.height,
                    file_size_bytes=donor.file_size_bytes,
                    original_format=donor.original_format,
                    format=donor.format,
                    semantic_tags=donor.semantic_tags,
                    # Positional metadata (same PDF ⇒ same positions):
                    page_number=donor.page_number,
                    chapter=donor.chapter,
                    section=donor.section,
                    surrounding_text=donor.surrounding_text,
                    figure_number=donor.figure_number,
                    caption=donor.caption,
                    attribution=donor.attribution,
                )
            )
            cloned += 1
        await session.commit()
        return cloned

    async def clone_images_from_donor(
        self,
        new_source: str,
        new_rag_collection_id: str | None,
        new_resource_id: UUID,
        file_hash: str | None,
        content_hash: str | None,
        session: AsyncSession,
        clear_existing: bool = False,
    ) -> int | None:
        """Clone source images from a donor course sharing this PDF's identity,
        skipping PDF extraction entirely (#2580).

        Returns the number of images cloned, or ``None`` when no donor exists — the
        caller should then run the full extraction pipeline. The image linker is
        idempotent (it dedupes against existing pairs, #2106) so it is safe to call
        this once per resource even when several share the same source.

        ``clear_existing``: delete this resource's own rows just before cloning, so
        the clone replaces them. Only when a live donor is found — otherwise the
        rows stay for the extraction path to resume from (#2781).
        """
        donor_images = await self._find_donor_images(
            file_hash, content_hash, new_resource_id, session
        )
        if not donor_images:
            return None

        # Don't clone from a donor whose binaries are missing (a dead reference,
        # #2605) — unlike the per-image path this shortcut skips extraction, so
        # there are no fresh bytes to heal with. Probe the donor set's liveness
        # (a dead donor resource is dead wholesale, sharing one collection
        # prefix); if it's gone, fall back to full extraction, which re-uploads.
        probe = donor_images[0]
        if not await S3StorageService().object_exists(probe.storage_key):
            logger.warning(
                "Donor images point at missing storage — falling back to extraction",
                new_source=new_source,
                donor_storage_key=probe.storage_key,
                file_hash=file_hash,
                content_hash=content_hash,
            )
            return None

        if clear_existing:
            await self.clear_resource_images(new_source, new_resource_id, session)
        cloned = await self._clone_source_images(
            donor_images, new_source, new_rag_collection_id, new_resource_id, session
        )
        links = await ImageLinker().link_images_to_chunks(new_source, session)
        await session.commit()
        logger.info(
            "Cloned source images from donor — skipped PDF image extraction",
            source=new_source,
            cloned=cloned,
            links=links,
            file_hash=file_hash,
            content_hash=content_hash,
        )
        return cloned

    async def process_pdf_images(
        self,
        pdf_path: str | Path,
        source: str,
        rag_collection_id: str | None = None,
        session: AsyncSession | None = None,
        progress_callback: "Callable[[int, int, str | None], None] | None" = None,
        course_resource_id: UUID | None = None,
        file_hash: str | None = None,
        content_hash: str | None = None,
        should_stop: "Callable[[], bool] | None" = None,
    ) -> int:
        """Extract images from a PDF, upload to MinIO, store metadata, and link to chunks.

        Args:
            pdf_path: Path to the PDF file.
            source: Source identifier (e.g., "donaldson").
            rag_collection_id: Optional RAG collection identifier.
            session: Database session (will create one if not provided).
            progress_callback: Optional `(images_done, images_total, current_figure_label)`
                callback invoked after each image is committed. Used by the celery
                task wrapper to update task.meta so the UI can show live progress
                instead of freezing at the start of the image-extraction phase
                (#2029).
            course_resource_id: FK back to ``course_resources.id``. When set (with a
                file_hash / content_hash) the pipeline clones a donor course's images
                and skips PDF extraction entirely (#2580).
            file_hash: SHA-256 of the raw PDF bytes — the exact image-cache key.
            content_hash: SHA-256 of the extracted text — fallback image-cache key.
            should_stop: Optional zero-arg predicate checked before each image. When
                it returns True the remaining images are skipped, the ones already
                stored are still linked, and the call returns normally. Lets the
                celery task stop inside its time budget instead of relying on the
                soft-time-limit signal, which ``except Exception`` blocks can swallow
                (#2659).

        Returns:
            Number of images processed and stored.
        """
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")

        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._process_images(
                    pdf_path,
                    source,
                    rag_collection_id,
                    session,
                    progress_callback,
                    course_resource_id,
                    file_hash,
                    content_hash,
                    should_stop,
                )
        else:
            return await self._process_images(
                pdf_path,
                source,
                rag_collection_id,
                session,
                progress_callback,
                course_resource_id,
                file_hash,
                content_hash,
                should_stop,
            )

    async def _translate_figure_locales(
        self,
        *,
        caption: str | None,
        surrounding_text: str | None,
        figure_number: str | None,
        image_type: str,
        source: str,
    ) -> tuple[str | None, str | None, str | None, str | None]:
        """Translate a figure caption into FR/EN captions + alt text.

        Mirrors the #2272 fallback chain (caption → surrounding_text →
        figure_number) so caption-less figures still get usable locale text.
        Returns ``(None, None, None, None)`` when there is nothing to translate
        or translation fails after a bounded retry.
        """
        # Broader gate than "caption is non-empty" (#2272): figures whose
        # caption block didn't survive extraction still have a figure number +
        # surrounding text, and that's enough for Claude to write a usable
        # FR/EN caption + alt text. Without this fallback the locale columns
        # stayed NULL and the frontend dropped to the English caption.
        translator_input = (caption or "").strip()
        if not translator_input and surrounding_text:
            translator_input = surrounding_text.strip()[:200]
        if not translator_input and figure_number:
            translator_input = figure_number
        if not translator_input:
            return None, None, None, None

        last_exc: Exception | None = None
        for _ in range(2):
            try:
                translation = await translate_figure_caption(
                    caption=translator_input,
                    image_type=image_type,
                    figure_number=figure_number,
                )
                return (
                    translation.caption_fr,
                    translation.caption_en,
                    translation.alt_text_fr,
                    translation.alt_text_en,
                )
            except Exception as exc:
                last_exc = exc
        logger.warning(
            "Failed to translate figure caption after retry; storing NULL locales",
            source=source,
            figure_number=figure_number,
            error=str(last_exc),
        )
        return None, None, None, None

    async def _process_images(
        self,
        pdf_path: Path,
        source: str,
        rag_collection_id: str | None,
        session: AsyncSession,
        progress_callback: "Callable[[int, int, str | None], None] | None" = None,
        course_resource_id: UUID | None = None,
        file_hash: str | None = None,
        content_hash: str | None = None,
        should_stop: "Callable[[], bool] | None" = None,
    ) -> int:
        """Internal: extract, upload, store, and link images.

        Images are processed ``rag-image-concurrency`` at a time (#2781): their AI
        calls run in parallel while every database operation goes through one
        lock, since an ``AsyncSession`` can't be used concurrently. A re-run
        resumes: rows this resource already holds for an image (same hash and
        page) are kept, only the missing images are processed, and rows whose
        image is no longer in the PDF are removed.
        """
        # Pre-extraction cache (#2580): if another course already indexed this same
        # PDF (by file_hash, else content_hash), replace this resource's rows with a
        # clone of its images and skip PyMuPDF extraction + WebP re-encode entirely.
        if course_resource_id is not None and (file_hash or content_hash):
            cached = await self.clone_images_from_donor(
                new_source=source,
                new_rag_collection_id=rag_collection_id,
                new_resource_id=course_resource_id,
                file_hash=file_hash,
                content_hash=content_hash,
                session=session,
                clear_existing=True,
            )
            if cached is not None:
                if progress_callback is not None:
                    try:
                        progress_callback(cached, cached, None)
                    except Exception as cb_exc:
                        logger.debug("image progress_callback raised, ignoring", error=str(cb_exc))
                return cached

        extractor = PDFImageExtractor(pdf_path.parent)
        images = extractor.extract_images_from_pdf(pdf_path, source)

        # Resume (#2781): keep what an earlier run of this resource already stored.
        # Clearing everything first meant a run that ran out of time redid every
        # image on retry and timed out again at the same point.
        to_process: list[tuple[int, Any]] = list(enumerate(images))
        resumed = 0
        if course_resource_id is not None:
            existing = (
                (
                    await session.execute(
                        select(SourceImage).where(
                            SourceImage.source == source,
                            SourceImage.course_resource_id == course_resource_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            kept: dict[tuple[str | None, int | None], list[SourceImage]] = {}
            for row in existing:
                kept.setdefault((row.image_hash, row.page_number), []).append(row)
            to_process = []
            for idx, img in enumerate(images):
                rows = kept.get((img.image_hash, img.page_number)) if img.image_hash else None
                if rows:
                    rows.pop()
                    resumed += 1
                else:
                    to_process.append((idx, img))
            stale = [row.id for rows in kept.values() for row in rows]
            if stale:
                await session.execute(delete(SourceImage).where(SourceImage.id.in_(stale)))
                await session.commit()
                logger.info(
                    "Removed image rows no longer in the PDF",
                    source=source,
                    course_resource_id=str(course_resource_id),
                    count=len(stale),
                )
            if resumed:
                logger.info(
                    "Resuming image indexation — keeping images already stored",
                    source=source,
                    course_resource_id=str(course_resource_id),
                    kept=resumed,
                    remaining=len(to_process),
                )

        if not images:
            logger.info("No images extracted from PDF", pdf_path=str(pdf_path), source=source)
            return 0

        storage = S3StorageService()
        linker = ImageLinker()
        stored_count = resumed
        db_lock = asyncio.Lock()

        def _report(figure_label: str | None) -> None:
            if progress_callback is None:
                return
            try:
                progress_callback(stored_count, len(images), figure_label)
            except Exception as cb_exc:  # never let callbacks break extraction
                logger.debug("image progress_callback raised, ignoring", error=str(cb_exc))

        if resumed:
            _report(None)

        async def _store(row: SourceImage, figure_label: str) -> None:
            nonlocal stored_count
            async with db_lock:
                session.add(row)
                # Commit per image so /index-status reflects progress live and so a
                # hang on a later image doesn't lose earlier work (#2029).
                await session.commit()
                stored_count += 1
                _report(figure_label)

        async def _process_one(idx: int, img: Any) -> None:
            figure_label = img.figure_number or str(idx)
            safe_label = figure_label.replace(" ", "_").replace(".", "_")
            readable_name = pdf_path.stem.replace("_", " ")
            prefix = rag_collection_id or source
            key = f"source-images/{prefix}/{readable_name}/{img.page_number}_{safe_label}.webp"

            # Cross-course image dedup: reuse existing storage + computed fields.
            if img.image_hash:
                async with db_lock:
                    donor_result = await session.execute(
                        select(SourceImage)
                        .where(SourceImage.image_hash == img.image_hash)
                        # Prefer a donor that already carries a French caption so we
                        # don't clone NULL locales (which silently fall back to the
                        # English caption on the frontend). NULLs sort last. (#2428)
                        .order_by(SourceImage.caption_fr.is_(None))
                        .limit(1)
                    )
                    donor_img = donor_result.scalar_one_or_none()
                if donor_img is not None:
                    # A donor row can point at a binary that was never persisted
                    # (a dead reference — #2605). Cloning its storage_key would
                    # inherit the dead path and silently drop the bytes we just
                    # extracted. Verify the donor object exists first; if it is
                    # missing, upload our freshly-extracted bytes to our own key
                    # and heal the reference — while still reusing the donor's
                    # expensive computed fields (embedding, captions) so no
                    # OpenAI/vision call is made.
                    if await storage.object_exists(donor_img.storage_key):
                        healed_key = donor_img.storage_key
                        healed_url = donor_img.storage_url
                        healed_key_fr = donor_img.storage_key_fr
                        healed_url_fr = donor_img.storage_url_fr
                    else:
                        try:
                            healed_url = await storage.upload_bytes(
                                key=key,
                                data=img.image_bytes,
                                content_type="image/webp",
                            )
                        except Exception as exc:
                            logger.warning(
                                "Failed to re-upload bytes while healing dead donor, skipping",
                                key=key,
                                source=source,
                                error=str(exc),
                            )
                            return
                        healed_key = key
                        # The donor's FR variant is almost certainly dead too;
                        # keep it only if its object actually exists, else drop
                        # to default (the data endpoint falls back to it).
                        if donor_img.storage_key_fr and await storage.object_exists(
                            donor_img.storage_key_fr
                        ):
                            healed_key_fr = donor_img.storage_key_fr
                            healed_url_fr = donor_img.storage_url_fr
                        else:
                            healed_key_fr = None
                            healed_url_fr = None
                        logger.info(
                            "Healed dead donor image by re-uploading extracted bytes",
                            source=source,
                            image_hash=img.image_hash,
                            figure=img.figure_number,
                            key=key,
                        )
                    cloned_img = SourceImage(
                        id=uuid4(),
                        source=source,
                        rag_collection_id=rag_collection_id,
                        course_resource_id=course_resource_id,
                        image_hash=img.image_hash,
                        # Reuse all expensive computed fields from donor (storage
                        # key/url is the donor's when alive, or our fresh upload
                        # when the donor was dead — see #2605 heal above):
                        storage_key=healed_key,
                        storage_url=healed_url,
                        storage_key_fr=healed_key_fr,
                        storage_url_fr=healed_url_fr,
                        embedding=donor_img.embedding,
                        caption_fr=donor_img.caption_fr,
                        caption_en=donor_img.caption_en,
                        alt_text_fr=donor_img.alt_text_fr,
                        alt_text_en=donor_img.alt_text_en,
                        # A text-dominant crop must stay body_text even when its
                        # hash matches a legacy donor row that predates the
                        # geometric guard — cloning would bypass it (#2502).
                        figure_kind="body_text" if img.is_text_dominant else donor_img.figure_kind,
                        image_type=donor_img.image_type,
                        width=donor_img.width,
                        height=donor_img.height,
                        file_size_bytes=donor_img.file_size_bytes,
                        original_format=donor_img.original_format,
                        format=donor_img.format,
                        # Keep per-document positional metadata:
                        page_number=img.page_number,
                        chapter=img.chapter,
                        section=img.section,
                        surrounding_text=img.surrounding_text,
                        figure_number=img.figure_number,
                        caption=img.caption,
                        attribution=img.attribution,
                    )
                    # If even the best donor lacked FR/EN captions, translate
                    # now rather than persisting NULL locales — otherwise the
                    # frontend shows the English caption to FR learners (#2428).
                    if cloned_img.caption_fr is None or cloned_img.caption_en is None:
                        (
                            cloned_img.caption_fr,
                            cloned_img.caption_en,
                            cloned_img.alt_text_fr,
                            cloned_img.alt_text_en,
                        ) = await self._translate_figure_locales(
                            caption=cloned_img.caption,
                            surrounding_text=cloned_img.surrounding_text,
                            figure_number=cloned_img.figure_number,
                            image_type=cloned_img.image_type,
                            source=source,
                        )
                    await _store(cloned_img, figure_label)
                    logger.debug(
                        "Reused image from donor — skipped MinIO upload and Claude API",
                        source=source,
                        image_hash=img.image_hash,
                        figure=img.figure_number,
                    )
                    return

            try:
                storage_url = await storage.upload_bytes(
                    key=key,
                    data=img.image_bytes,
                    content_type="image/webp",
                )
            except Exception as exc:
                logger.warning(
                    "Failed to upload image to MinIO, skipping",
                    key=key,
                    source=source,
                    error=str(exc),
                )
                return

            # Read the real caption from the image + detect body-text crops
            # (#2435). The PyMuPDF extractor often leaves caption empty (the
            # translator then echoes the bare figure number, e.g. "Figure 4.2")
            # or rasterizes a page of body text as a figure. A cheap vision call
            # recovers the printed caption and flags non-figures.
            vision_body_text = False
            try:
                cap_read = await read_figure_caption(image_bytes=img.image_bytes)
                if cap_read.is_body_text:
                    vision_body_text = True
                elif cap_read.caption:
                    img.caption = cap_read.caption
            except RuntimeError:
                pass  # vision disabled (kill-switch) — keep the heuristic caption
            except Exception as exc:
                logger.warning(
                    "Failed to read figure caption via vision, keeping heuristic",
                    source=source,
                    figure_number=img.figure_number,
                    error=str(exc),
                )

            # The caption embedding, the FR/EN caption translation and the
            # classification (+ FR re-derivation) only depend on the caption read
            # above, not on each other: run them together (#2781).
            async def _embed() -> list[float] | None:
                caption_text = " ".join(filter(None, [img.caption, img.surrounding_text]))
                if not caption_text.strip():
                    return None
                try:
                    return await self.embedding_service.generate_embedding(caption_text)
                except Exception as exc:
                    logger.warning(
                        "Failed to generate caption embedding, storing without embedding",
                        source=source,
                        error=str(exc),
                    )
                    return None

            async def _classify_and_localize() -> tuple[str | None, str | None, str | None]:
                if vision_body_text or img.is_text_dominant:
                    # This crop is page text, not a figure — either the vision
                    # caption reader said so (#2435) or the geometric extractor
                    # heuristic flagged it (#2502, the vision-free path that works
                    # when ENABLE_FIGURE_VISION is off). Tag it so the retriever
                    # excludes it and purge_body_text_figures (#2431) can remove it;
                    # skip the extra classification call.
                    return "body_text", None, None
                figure_kind: str | None = None
                try:
                    classification = await classify_figure(image_bytes=img.image_bytes)
                    figure_kind = classification.kind
                except Exception as exc:
                    logger.warning(
                        "Failed to classify figure, storing without figure_kind",
                        source=source,
                        figure_number=img.figure_number,
                        error=str(exc),
                    )
                svg_key = (
                    f"source-images/{prefix}/{readable_name}/{img.page_number}_{safe_label}.fr.svg"
                )
                if figure_kind == "clean_flowchart":
                    try:
                        structure = await extract_flowchart_structure(image_bytes=img.image_bytes)
                        translated = await translate_structure(structure, target_lang="fr")
                        svg_bytes = render_svg(translated)
                        url_fr = await storage.upload_bytes(
                            key=svg_key,
                            data=svg_bytes,
                            content_type="image/svg+xml",
                        )
                        return figure_kind, svg_key, url_fr
                    except Exception as exc:
                        logger.warning(
                            "Failed to re-derive flowchart as FR SVG, leaving fr variant NULL",
                            source=source,
                            figure_number=img.figure_number,
                            error=str(exc),
                        )
                elif figure_kind == "complex_diagram":
                    try:
                        positions = await extract_label_positions(image_bytes=img.image_bytes)
                        if not positions.labels:
                            # Vision found no text labels — treat as a photo so
                            # Phase 1 caption translation covers it and the
                            # overlay backfill doesn't re-process this row.
                            return "photo", None, None
                        translated_positions = await translate_labels(positions, target_lang="fr")
                        svg_bytes = render_overlay_svg(
                            image_bytes=img.image_bytes,
                            width_px=img.width or 1024,
                            height_px=img.height or 768,
                            labels=translated_positions,
                        )
                        url_fr = await storage.upload_bytes(
                            key=svg_key,
                            data=svg_bytes,
                            content_type="image/svg+xml",
                        )
                        return figure_kind, svg_key, url_fr
                    except Exception as exc:
                        logger.warning(
                            "Failed to build FR overlay for complex_diagram, "
                            "leaving fr variant NULL",
                            source=source,
                            figure_number=img.figure_number,
                            error=str(exc),
                        )
                return figure_kind, None, None

            (
                embedding,
                (caption_fr, caption_en, alt_text_fr, alt_text_en),
                (figure_kind, storage_key_fr, storage_url_fr),
            ) = await asyncio.gather(
                _embed(),
                self._translate_figure_locales(
                    caption=img.caption,
                    surrounding_text=img.surrounding_text,
                    figure_number=img.figure_number,
                    image_type=img.image_type,
                    source=source,
                ),
                _classify_and_localize(),
            )

            db_image = SourceImage(
                id=uuid4(),
                source=source,
                rag_collection_id=rag_collection_id,
                course_resource_id=course_resource_id,
                image_hash=img.image_hash,
                figure_number=img.figure_number,
                caption=img.caption,
                caption_fr=caption_fr,
                caption_en=caption_en,
                attribution=img.attribution,
                image_type=img.image_type,
                page_number=img.page_number,
                chapter=img.chapter,
                section=img.section,
                surrounding_text=img.surrounding_text,
                storage_key=key,
                storage_url=storage_url,
                storage_key_fr=storage_key_fr,
                storage_url_fr=storage_url_fr,
                format="webp",
                width=img.width,
                height=img.height,
                file_size_bytes=img.file_size_bytes,
                original_format=img.original_format,
                embedding=embedding,
                alt_text_fr=alt_text_fr,
                alt_text_en=alt_text_en,
                figure_kind=figure_kind,
            )
            await _store(db_image, figure_label)

        concurrency = _image_concurrency()
        semaphore = asyncio.Semaphore(concurrency)
        stopped = False

        async def _guarded(idx: int, img: Any) -> None:
            nonlocal stopped
            async with semaphore:
                # Out of time budget: stop between images (never mid-image) and fall
                # through to the linker so what was stored is still usable (#2659).
                if stopped:
                    return
                if should_stop is not None and should_stop():
                    stopped = True
                    logger.warning(
                        "Stopping image processing early — time budget exhausted",
                        source=source,
                        pdf_path=str(pdf_path),
                        stored=stored_count,
                    )
                    return
                await _process_one(idx, img)

        await _run_all_or_raise([_guarded(idx, img) for idx, img in to_process])

        logger.info(
            "Stored source images",
            source=source,
            count=stored_count,
            kept=resumed,
            concurrency=concurrency,
        )

        async with db_lock:
            links = await linker.link_images_to_chunks(source, session)
            await session.commit()
        logger.info("Linked images to chunks", source=source, links=links)

        return stored_count

    async def clear_source_images(self, source: str, session: AsyncSession | None = None) -> int:
        """Delete all source images for a given source from DB and MinIO.

        Args:
            source: Source identifier to clear.
            session: Database session.

        Returns:
            Number of images removed.
        """
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._delete_source_images(source, session)
        else:
            return await self._delete_source_images(source, session)

    async def _delete_source_images(self, source: str, session: AsyncSession) -> int:
        """Delete source images from DB, and from MinIO when no other row uses the object.

        Rows cloned across courses share the donor's object (#2580), so an
        object still referenced by another course's row is kept (#2779).
        """
        result = await session.execute(select(SourceImage).where(SourceImage.source == source))
        images = result.scalars().all()

        if not images:
            logger.info("No source images to delete", source=source)
            return 0

        storage = S3StorageService()

        keys = {image.storage_key for image in images if image.storage_key}
        shared = await storage_keys_in_use(session, keys, {image.id for image in images})
        if shared:
            logger.info(
                "Keeping MinIO objects still used by other courses",
                source=source,
                kept=len(shared),
            )

        for key in sorted(keys - shared):
            try:
                await storage.delete_object(key)
            except Exception as exc:
                logger.warning(
                    "Failed to delete MinIO object",
                    key=key,
                    source=source,
                    error=str(exc),
                )

        await session.execute(delete(SourceImage).where(SourceImage.source == source))
        await session.commit()
        deleted_count = len(images)

        logger.info("Cleared source images", source=source, count=deleted_count)
        return deleted_count

    async def clear_resource_images(
        self,
        source: str,
        course_resource_id: UUID,
        session: AsyncSession | None = None,
    ) -> int:
        """Delete one resource's source_images rows, scoped by (source, course_resource_id).

        Makes DB-path image cloning idempotent (#2580): callers clear a resource's
        existing images before cloning fresh ones, so a re-run replaces rather than
        appends. Deletes only DB rows — never the MinIO objects — because cloned rows
        reference the *donor's* storage object, which must survive. Scoped strictly by
        ``course_resource_id`` so sibling resources in the same collection are untouched.
        """
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._clear_resource_images(source, course_resource_id, session)
        return await self._clear_resource_images(source, course_resource_id, session)

    async def _clear_resource_images(
        self, source: str, course_resource_id: UUID, session: AsyncSession
    ) -> int:
        result = await session.execute(
            delete(SourceImage).where(
                SourceImage.source == source,
                SourceImage.course_resource_id == course_resource_id,
            )
        )
        await session.commit()
        deleted = result.rowcount or 0
        if deleted:
            logger.info(
                "Cleared resource images before re-index (DB rows only)",
                source=source,
                course_resource_id=str(course_resource_id),
                count=deleted,
            )
        return deleted

    async def process_resources_directory(
        self, resources_dir: str | Path, source_mappings: dict[str, str] | None = None
    ) -> dict[str, int]:
        """
        Process all PDF files in the resources directory.

        Args:
            resources_dir: Path to directory containing PDF files
            source_mappings: Optional mapping of filename patterns to source names

        Returns:
            Dictionary mapping source names to chunk counts
        """
        resources_dir = Path(resources_dir)

        if not resources_dir.exists():
            raise FileNotFoundError(f"Resources directory not found: {resources_dir}")

        # Default source mappings based on filename patterns
        if source_mappings is None:
            source_mappings = {
                "donaldson": "donaldson",
                "triola": "triola",
                "scutchfield": "scutchfield",
                "biostatistics": "triola",  # Alternative pattern
                "essential": "donaldson",  # Alternative pattern
                "principles": "scutchfield",  # Alternative pattern
            }

        results = {}
        pdf_files = list(resources_dir.glob("*.pdf"))

        if not pdf_files:
            logger.warning(
                "No PDF files found in resources directory", directory=str(resources_dir)
            )
            return results

        logger.info("Found PDF files", count=len(pdf_files), directory=str(resources_dir))

        for pdf_file in pdf_files:
            # Determine source name from filename
            source = self._determine_source_name(pdf_file.name, source_mappings)

            try:
                chunk_count = await self.process_pdf_document(pdf_path=pdf_file, source=source)
                results[source] = chunk_count
                logger.info(
                    "Processed PDF successfully",
                    file=pdf_file.name,
                    source=source,
                    chunks=chunk_count,
                )
            except Exception as e:
                logger.error(
                    "Failed to process PDF", file=pdf_file.name, source=source, error=str(e)
                )
                results[source] = 0

        return results

    def _determine_source_name(self, filename: str, source_mappings: dict[str, str]) -> str:
        """Determine source name from filename using pattern matching."""
        filename_lower = filename.lower()

        for pattern, source in source_mappings.items():
            if pattern.lower() in filename_lower:
                return source

        # Fallback: use filename without extension
        return filename.rsplit(".", 1)[0].lower().replace(" ", "_")

    async def clear_source_chunks(self, source: str, session: AsyncSession | None = None) -> int:
        """
        Remove all chunks for a specific source (useful for reprocessing).

        Args:
            source: Source identifier to clear
            session: Database session

        Returns:
            Number of chunks removed
        """
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._clear_chunks(source, session)
        else:
            return await self._clear_chunks(source, session)

    async def _clear_chunks(self, source: str, session: AsyncSession) -> int:
        """Clear chunks from database."""
        # Count existing chunks
        count_result = await session.execute(
            select(DocumentChunk).where(DocumentChunk.source == source)
        )
        existing_count = len(count_result.scalars().all())

        if existing_count == 0:
            logger.info("No existing chunks found for source", source=source)
            return 0

        # Delete chunks
        await session.execute(delete(DocumentChunk).where(DocumentChunk.source == source))
        await session.commit()

        logger.info("Cleared existing chunks", source=source, count=existing_count)
        return existing_count

    async def clear_resource_chunks(
        self,
        source: str,
        course_resource_id: UUID,
        session: AsyncSession | None = None,
    ) -> int:
        """Delete one resource's chunks, scoped by (source, course_resource_id).

        Makes (re)indexing idempotent: callers clear a resource's existing chunks
        before storing/cloning fresh ones, so a re-run replaces rather than
        appends. Scoped strictly by ``course_resource_id`` so sibling resources in
        the same RAG collection are untouched. See #2534.
        """
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._clear_resource_chunks(source, course_resource_id, session)
        return await self._clear_resource_chunks(source, course_resource_id, session)

    async def _clear_resource_chunks(
        self, source: str, course_resource_id: UUID, session: AsyncSession
    ) -> int:
        result = await session.execute(
            delete(DocumentChunk).where(
                DocumentChunk.source == source,
                DocumentChunk.course_resource_id == course_resource_id,
            )
        )
        await session.commit()
        deleted = result.rowcount or 0
        if deleted:
            logger.info(
                "Cleared resource chunks before re-index",
                source=source,
                course_resource_id=str(course_resource_id),
                count=deleted,
            )
        return deleted

    async def get_pipeline_stats(self, session: AsyncSession | None = None) -> dict[str, Any]:
        """Get statistics about the current state of the pipeline."""
        session_provided = session is not None
        if not session_provided:
            async with async_session_factory() as session:
                return await self._get_stats(session)
        else:
            return await self._get_stats(session)

    async def _get_stats(self, session: AsyncSession) -> dict[str, Any]:
        """Get pipeline statistics."""
        # Get all chunks
        result = await session.execute(select(DocumentChunk))
        chunks = result.scalars().all()

        if not chunks:
            return {"total_chunks": 0, "sources": {}, "languages": {}, "total_tokens": 0}

        # Calculate stats
        sources = {}
        languages = {}
        total_tokens = 0

        for chunk in chunks:
            # Source stats
            if chunk.source not in sources:
                sources[chunk.source] = {"count": 0, "tokens": 0}
            sources[chunk.source]["count"] += 1
            sources[chunk.source]["tokens"] += chunk.token_count

            # Language stats
            if chunk.language not in languages:
                languages[chunk.language] = 0
            languages[chunk.language] += 1

            total_tokens += chunk.token_count

        return {
            "total_chunks": len(chunks),
            "sources": sources,
            "languages": languages,
            "total_tokens": total_tokens,
            "avg_tokens_per_chunk": total_tokens / len(chunks) if chunks else 0,
        }

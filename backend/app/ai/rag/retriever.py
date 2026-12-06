"""Semantic retrieval service for the RAG pipeline."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import and_, not_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.rag.embeddings import EmbeddingService
from app.domain.models.document_chunk import DocumentChunk
from app.domain.models.source_image import SourceImage, SourceImageChunk
from app.domain.services.citation_formatter import humanize_filename
from app.domain.services.platform_settings_service import SettingsCache

logger = structlog.get_logger()

# Stock-photo / chapter-opener thumbnails extracted from PDFs come back as
# tiny webp/jpeg crops (~100–200px wide, ~3KB). They have correct caption
# metadata but the binary itself is unrelated to the figure they claim to
# represent (issue #2071). Until the extractor is fixed (#2073), drop them
# at retrieval time so the lesson generator never sees them as candidates.
_STOCK_THUMB_MAX_WIDTH = 200
_STOCK_THUMB_KINDS = ("photo", "decorative")
# Kinds that are never figures and must never surface in a lesson/tutor, even
# at full size — mis-extracted page text. (#2431)
_EXCLUDED_KINDS = ("body_text",)

# High-precision SourceImageChunk reference types. PR #2066 added
# `semantic` (caption-vs-chunk cosine similarity) which expanded the
# candidate pool 3.7× on the Triola collection (109 explicit → 400
# semantic). Lower precision than the others, so semantic links should
# only fill the slate for a chunk when it has no higher-precision link
# (issue #2072).
_HIGH_PRECISION_REF_TYPES = ("explicit", "contextual")

# Share of a module-scoped search kept for each document of a course (#2819).
# A plain top-k lets the best-matching document fill every slot, so a course
# built from several documents never mixes them within one unit. Each
# document whose best chunks reach the similarity floor keeps up to this many
# slots; the rest still go by score.
MIN_CHUNKS_PER_SOURCE_SETTING = "ai-rag-min-chunks-per-source"
SOURCE_MIN_SIMILARITY_SETTING = "ai-rag-source-min-similarity"
DEFAULT_MIN_CHUNKS_PER_SOURCE = 2
DEFAULT_SOURCE_MIN_SIMILARITY = 0.45


def _distinct_queries(query: str | Sequence[str]) -> list[str]:
    """Non-empty query strings, stripped, duplicates removed, order kept."""
    items = [query] if isinstance(query, str) else list(query)
    return list(dict.fromkeys(q.strip() for q in items if q and q.strip()))


def _source_balance_settings() -> tuple[int, float]:
    """(chunks kept per document, similarity a document's chunk needs to keep one)."""
    cache = SettingsCache.instance()
    per_source = int(cache.get(MIN_CHUNKS_PER_SOURCE_SETTING, DEFAULT_MIN_CHUNKS_PER_SOURCE) or 0)
    min_similarity = float(cache.get(SOURCE_MIN_SIMILARITY_SETTING, DEFAULT_SOURCE_MIN_SIMILARITY))
    return max(per_source, 0), min_similarity


@dataclass
class SearchResult:
    """Result from semantic search."""

    chunk: DocumentChunk
    similarity_score: float
    # Readable name of the chunk's document (from course_resources), when the
    # chunk is tied to one. Used in prompts and citations instead of
    # ``chunk.source``, which is a collection UUID for AI-created courses (#2782).
    source_label: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for API responses."""
        return {"chunk": self.chunk.to_dict(), "similarity_score": self.similarity_score}


def _document_key(result: SearchResult) -> tuple[Any, str] | None:
    """The document a result comes from, or None when it is not tied to one."""
    if not result.source_label:
        return None
    return (getattr(result.chunk, "source", None), result.source_label)


def balance_by_source(
    results: Sequence[SearchResult],
    top_k: int,
    per_source: int,
    min_similarity: float,
) -> list[SearchResult]:
    """The best ``top_k`` results, keeping a share for every relevant document (#2819).

    Each document keeps up to ``per_source`` of its best chunks scoring at
    least ``min_similarity``: every document's best first, then every
    document's second, and so on, so that as many documents as possible are
    represented when slots run short. Remaining slots go by score. With fewer
    than two such documents this is the plain top-k, so single-document
    courses are unchanged.
    """
    ranked = sorted(results, key=lambda r: r.similarity_score, reverse=True)
    if per_source <= 0 or top_k <= 0:
        return ranked[:top_k]

    kept_per_document: dict[tuple[Any, str], int] = {}
    reserved: list[tuple[int, SearchResult]] = []
    for result in ranked:
        key = _document_key(result)
        if key is None or result.similarity_score < min_similarity:
            continue
        rank = kept_per_document.get(key, 0)
        if rank >= per_source:
            continue
        reserved.append((rank, result))
        kept_per_document[key] = rank + 1
    if len(kept_per_document) < 2:
        return ranked[:top_k]

    # Stable sort: by rank within its document, then by score.
    reserved.sort(key=lambda item: item[0])
    chosen = [result for _, result in reserved[:top_k]]
    chosen_ids = {result.chunk.id for result in chosen}
    for result in ranked:
        if len(chosen) >= top_k:
            break
        if result.chunk.id not in chosen_ids:
            chosen.append(result)
            chosen_ids.add(result.chunk.id)
    return sorted(chosen, key=lambda r: r.similarity_score, reverse=True)


class SemanticRetriever:
    """Service for performing semantic search on document chunks."""

    def __init__(self, embedding_service: EmbeddingService):
        self.embedding_service = embedding_service

    async def search(
        self,
        query: str | Sequence[str],
        top_k: int | None = None,
        min_similarity: float = 0.3,
        filters: dict[str, Any] | None = None,
        session: AsyncSession | None = None,
        balance_sources: bool = False,
    ) -> list[SearchResult]:
        """
        Perform semantic search on document chunks.

        Args:
            query: Search query text, or several phrasings of the same query
                (e.g. the unit title in French and in English). With several,
                each is searched and every chunk keeps its best score, so a
                chunk is judged against the phrasing in its own language:
                a single-language query otherwise favours sources in that
                language over the relevant ones (#2796).
            top_k: Number of top results to return
            min_similarity: Minimum similarity threshold (0.0-1.0)
            filters: Optional filters (source, level, language, chapter)
            session: Database session
            balance_sources: Keep a share of the results for every document
                that matches well enough (see ``balance_by_source``) instead
                of letting the best-matching one take every slot (#2819).

        Returns:
            List of SearchResult objects ordered by similarity
        """
        top_k = top_k or SettingsCache.instance().get("ai-rag-default-top-k", 8)
        queries = _distinct_queries(query)
        if not queries:
            return []

        per_source, source_min_similarity = (
            _source_balance_settings() if balance_sources else (0, 0.0)
        )
        # Only passed when balancing, so the plain search keeps its signature.
        balance_kwargs: dict[str, Any] = (
            {"per_source": per_source, "source_min_similarity": source_min_similarity}
            if per_source > 0
            else {}
        )

        from app.ai.usage_context import ai_usage_context

        # Generate embeddings for the queries. Ledger fallback feature: callers
        # that set a more specific feature (tutor_chat, lesson_generation, ...) win.
        with ai_usage_context("rag_query", only_if_unset=True):
            if len(queries) == 1:
                embeddings = [await self.embedding_service.generate_embedding(queries[0])]
            else:
                embeddings = await self.embedding_service.generate_embeddings_batch(queries)

        async def _search_all(session: AsyncSession) -> list[SearchResult]:
            if len(embeddings) == 1:
                results = await self._perform_search(
                    embeddings[0], top_k, min_similarity, filters, session, **balance_kwargs
                )
                if not balance_kwargs:
                    return results
            else:
                best: dict[Any, SearchResult] = {}
                for embedding in embeddings:
                    for result in await self._perform_search(
                        embedding, top_k, min_similarity, filters, session, **balance_kwargs
                    ):
                        key = result.chunk.id
                        if key not in best or result.similarity_score > best[key].similarity_score:
                            best[key] = result
                results = list(best.values())
            if balance_kwargs:
                return balance_by_source(results, top_k, per_source, source_min_similarity)
            return sorted(results, key=lambda r: r.similarity_score, reverse=True)[:top_k]

        if session is None:
            from app.infrastructure.persistence.database import async_session_factory

            async with async_session_factory() as session:
                return await _search_all(session)
        return await _search_all(session)

    async def _perform_search(
        self,
        query_embedding: list[float],
        top_k: int,
        min_similarity: float,
        filters: dict[str, Any] | None,
        session: AsyncSession,
        per_source: int = 0,
        source_min_similarity: float = 0.0,
    ) -> list[SearchResult]:
        """Perform the actual search using pgvector.

        With ``per_source`` > 0 the result is the top ``top_k`` plus, for each
        document, its best ``per_source`` chunks scoring at least
        ``source_min_similarity`` — the candidates ``balance_by_source`` picks
        from (#2819). Similarity is computed once, in the same scan.
        """
        # Build the base query with cosine similarity
        # Convert embedding to PostgreSQL vector literal to avoid asyncpg binding issues
        embedding_literal = "[" + ",".join(str(x) for x in query_embedding) + "]"
        vec_expr = f"embedding::vector <=> '{embedding_literal}'::vector"

        where_clauses = ["embedding IS NOT NULL"]
        params: dict[str, Any] = {}

        if filters:
            if "source" in filters:
                if isinstance(filters["source"], list):
                    where_clauses.append("source = ANY(:source_list)")
                    params["source_list"] = filters["source"]
                else:
                    where_clauses.append("source = :source")
                    params["source"] = filters["source"]

            if "level" in filters:
                if isinstance(filters["level"], dict):
                    if "$lte" in filters["level"]:
                        where_clauses.append("(level IS NULL OR level <= :max_level)")
                        params["max_level"] = filters["level"]["$lte"]
                    if "$gte" in filters["level"]:
                        where_clauses.append("(level IS NULL OR level >= :min_level)")
                        params["min_level"] = filters["level"]["$gte"]
                else:
                    where_clauses.append("level = :level")
                    params["level"] = filters["level"]

            if "language" in filters:
                where_clauses.append("language = :language")
                params["language"] = filters["language"]

            if "chapter" in filters:
                if isinstance(filters["chapter"], list):
                    where_clauses.append("chapter = ANY(:chapter_list)")
                    params["chapter_list"] = filters["chapter"]
                else:
                    where_clauses.append("chapter = :chapter")
                    params["chapter"] = filters["chapter"]

            if "rag_collection_id" in filters:
                where_clauses.append("source = :rag_collection_id")
                params["rag_collection_id"] = filters["rag_collection_id"]

        where_sql = " AND ".join(where_clauses)

        scored_sql = f"""
            SELECT
                id, content, source, chapter, page, level, language,
                token_count, chunk_index, created_at,
                (
                    SELECT coalesce(cr.parent_filename, cr.filename)
                    FROM course_resources cr
                    WHERE cr.id = document_chunks.course_resource_id
                ) AS document_name,
                1 - ({vec_expr}) as similarity
            FROM document_chunks
            WHERE {where_sql}
        """

        if per_source > 0:
            query_str = f"""
            SELECT * FROM (
                SELECT
                    scored.*,
                    row_number() OVER (ORDER BY similarity DESC) AS overall_rank,
                    row_number() OVER (
                        PARTITION BY source, document_name ORDER BY similarity DESC
                    ) AS source_rank
                FROM ({scored_sql}) scored
                WHERE similarity >= :min_similarity
            ) ranked
            WHERE overall_rank <= :limit
               OR (
                   document_name IS NOT NULL
                   AND source_rank <= :per_source
                   AND similarity >= :source_min_similarity
               )
            ORDER BY similarity DESC
            """
            params["per_source"] = per_source
            params["source_min_similarity"] = source_min_similarity
        else:
            query_str = f"""
            SELECT * FROM ({scored_sql}) sub
            WHERE similarity >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :limit
            """

        params["min_similarity"] = min_similarity
        params["limit"] = top_k

        # Execute query
        try:
            query_obj = text(query_str).bindparams(**params)
            result = await session.execute(query_obj)
            rows = result.fetchall()
        except Exception as e:
            logger.error("Semantic search query failed", error=str(e))
            raise

        # Convert results to SearchResult objects
        search_results = []
        for row in rows:
            # Create DocumentChunk object from row data
            chunk = DocumentChunk(
                id=row.id,
                content=row.content,
                source=row.source,
                chapter=row.chapter,
                page=row.page,
                level=row.level,
                language=row.language,
                token_count=row.token_count,
                chunk_index=row.chunk_index,
                created_at=row.created_at,
                embedding=None,  # Don't load embeddings for results
            )

            search_results.append(
                SearchResult(
                    chunk=chunk,
                    similarity_score=float(row.similarity),
                    source_label=humanize_filename(row.document_name) or None,
                )
            )

        logger.info(
            "Semantic search completed",
            query_length=len(query_embedding),
            results=len(search_results),
            top_similarity=search_results[0].similarity_score if search_results else 0,
        )

        return search_results

    async def search_by_source(
        self,
        query: str,
        sources: list[str],
        top_k: int | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, list[SearchResult]]:
        """
        Search within specific sources and return results grouped by source.

        Args:
            query: Search query text
            sources: List of source names to search within
            top_k: Number of results per source
            session: Database session

        Returns:
            Dictionary mapping source names to search results
        """
        top_k = top_k or SettingsCache.instance().get("ai-rag-default-top-k", 8)
        results = {}

        for source in sources:
            source_results = await self.search(
                query=query, top_k=top_k, filters={"source": source}, session=session
            )
            results[source] = source_results

        return results

    async def search_for_module(
        self,
        query: str | Sequence[str],
        user_level: int,
        user_language: str,
        books_sources: dict[str, list[str]] | None = None,
        top_k: int | None = None,
        session: AsyncSession | None = None,
    ) -> list[SearchResult]:
        """
        Search for chunks relevant to a specific module and user context.

        Args:
            query: Search query text
            user_level: User's current level (1-4)
            user_language: User's preferred language ("fr" or "en")
            books_sources: Module's source books mapping (from module.books_sources)
            top_k: Number of results to return
            session: Database session

        Returns:
            List of SearchResult objects filtered by user context. Every
            document of the course that matches well enough keeps a share
            of them (#2819).
        """
        top_k = top_k or SettingsCache.instance().get("ai-rag-default-top-k", 8)
        filters = self._build_module_filters(user_level, books_sources)
        return await self.search(
            query=query, top_k=top_k, filters=filters, session=session, balance_sources=True
        )

    @staticmethod
    def _build_module_filters(
        user_level: int, books_sources: dict[str, list[str]] | None
    ) -> dict[str, Any]:
        """Build the level + source filter dict for a module-scoped search.

        Don't filter by language — source books are all English; Claude
        generates content in the user's target language.
        """
        filters: dict[str, Any] = {
            "level": {"$lte": user_level},
        }

        # Filter by module's source books if provided
        if books_sources:
            source_list = list(books_sources.keys())
            if source_list:
                # Detect whether keys are rag_collection_id UUIDs (new-style courses)
                # or named textbook sources like "donaldson" (legacy public health course).
                # UUID pattern: 8-4-4-4-12 hex chars separated by hyphens.
                _uuid_pattern = re.compile(
                    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    re.IGNORECASE,
                )
                uuid_keys = [k for k in source_list if _uuid_pattern.match(k)]
                named_keys = [k for k in source_list if not _uuid_pattern.match(k)]

                if uuid_keys and not named_keys:
                    # New-style course: every key is a rag_collection_id; search only
                    # within those collections by matching the source column.
                    filters["source"] = uuid_keys
                elif named_keys:
                    # Legacy public-health course (donaldson / triola / scutchfield)
                    # or a mix — use the named keys as source filters.
                    filters["source"] = named_keys

        return filters

    async def count_source_chunks(self, source_keys: list[str], session: AsyncSession) -> int:
        """Count embedded chunks indexed under the given source keys.

        Used to distinguish a course that is genuinely un-indexed (zero chunks)
        from one that is indexed but whose chunks didn't match a unit's query.
        Returns 0 without querying when ``source_keys`` is empty.
        """
        if not source_keys:
            return 0
        result = await session.execute(
            text(
                "SELECT count(*) FROM document_chunks "
                "WHERE source = ANY(:keys) AND embedding IS NOT NULL"
            ).bindparams(keys=source_keys),
        )
        return int(result.scalar() or 0)

    async def get_linked_images(
        self,
        chunk_ids: list[UUID],
        session: AsyncSession,
        max_per_chunk: int = 3,
        max_total: int = 5,
    ) -> dict[UUID, list[dict]]:
        """
        Fetch source images linked to given document chunk IDs.

        Args:
            chunk_ids: List of document chunk UUIDs
            session: Database session
            max_per_chunk: Maximum images returned per chunk
            max_total: Maximum total images across all chunks

        Returns:
            Mapping {chunk_id: [image_meta_dict, ...]}
        """
        if not chunk_ids:
            return {}

        result: dict[UUID, list[dict]] = {cid: [] for cid in chunk_ids}
        total_collected = 0

        rows = await session.execute(
            select(SourceImageChunk, SourceImage)
            .join(SourceImage, SourceImageChunk.source_image_id == SourceImage.id)
            .where(
                SourceImageChunk.document_chunk_id.in_(chunk_ids),
                not_(
                    and_(
                        SourceImage.figure_kind.in_(_STOCK_THUMB_KINDS),
                        or_(
                            SourceImage.width.is_(None),
                            SourceImage.width <= _STOCK_THUMB_MAX_WIDTH,
                        ),
                    )
                ),
                # Never surface mis-extracted body-text crops, regardless of
                # size (they're large, so the stock-thumb filter misses them).
                # NULL kinds are kept — they're not yet classified. (#2431)
                or_(
                    SourceImage.figure_kind.is_(None),
                    SourceImage.figure_kind.notin_(_EXCLUDED_KINDS),
                ),
            )
            .order_by(
                SourceImageChunk.document_chunk_id,
                (SourceImageChunk.reference_type != "explicit"),
            )
        )
        pairs = rows.all()

        # Demote semantic-only links: when a chunk has any explicit or
        # contextual link, drop semantic rows for that chunk.
        per_chunk: dict[UUID, list] = {}
        for sic, img in pairs:
            per_chunk.setdefault(sic.document_chunk_id, []).append((sic, img))
        filtered_pairs = []
        for group in per_chunk.values():
            has_high_precision = any(
                sic.reference_type in _HIGH_PRECISION_REF_TYPES for sic, _ in group
            )
            if has_high_precision:
                filtered_pairs.extend(
                    (sic, img)
                    for sic, img in group
                    if sic.reference_type in _HIGH_PRECISION_REF_TYPES
                )
            else:
                filtered_pairs.extend(group)

        for sic, img in filtered_pairs:
            if total_collected >= max_total:
                break
            cid = sic.document_chunk_id
            if len(result[cid]) >= max_per_chunk:
                continue
            result[cid].append(img.to_meta_dict())
            total_collected += 1

        logger.info(
            "Linked images fetched",
            chunk_count=len(chunk_ids),
            total_images=total_collected,
        )
        return result

    async def search_source_images(
        self,
        query: str,
        top_k: int = 5,
        source: str | None = None,
        rag_collection_id: str | None = None,
        min_similarity: float = 0.3,
        session: AsyncSession | None = None,
        exclude_noise: bool = False,
    ) -> list[dict]:
        """
        Semantic search directly on source_images.embedding.

        Args:
            query: Search query text
            top_k: Number of results to return
            source: Optional filter by source book name
            rag_collection_id: Optional filter by RAG collection ID
            min_similarity: Minimum cosine similarity threshold
            session: Database session
            exclude_noise: Apply the same ``figure_kind`` exclusions as
                ``get_linked_images`` (body text, decoration, stock
                thumbnails), and return ``image_hash`` and ``figure_kind``

        Returns:
            List of image metadata dicts (no binary data)
        """
        if not query.strip():
            return []

        from app.ai.usage_context import ai_usage_context

        with ai_usage_context("rag_query", only_if_unset=True):
            query_embedding = await self.embedding_service.generate_embedding(query)

        session_provided = session is not None
        if not session_provided:
            from app.infrastructure.persistence.database import async_session_factory

            async with async_session_factory() as session:
                return await self._search_source_images(
                    query_embedding,
                    top_k,
                    source,
                    rag_collection_id,
                    min_similarity,
                    session,
                    exclude_noise,
                )
        return await self._search_source_images(
            query_embedding,
            top_k,
            source,
            rag_collection_id,
            min_similarity,
            session,
            exclude_noise,
        )

    async def _search_source_images(
        self,
        query_embedding: list[float],
        top_k: int,
        source: str | None,
        rag_collection_id: str | None,
        min_similarity: float,
        session: AsyncSession,
        exclude_noise: bool = False,
    ) -> list[dict]:
        """Execute cosine similarity search on source_images table."""
        embedding_literal = "[" + ",".join(str(x) for x in query_embedding) + "]"
        vec_expr = f"embedding::vector <=> '{embedding_literal}'::vector"

        where_clauses = ["embedding IS NOT NULL"]
        params: dict[str, Any] = {}

        if source is not None:
            where_clauses.append("source = :source")
            params["source"] = source

        if rag_collection_id is not None:
            where_clauses.append("rag_collection_id = :rag_collection_id")
            params["rag_collection_id"] = rag_collection_id

        if exclude_noise:
            # The exclusions of get_linked_images: body text and decoration are
            # never figures, a small photo is a stock thumbnail. NULL kinds stay.
            excluded = ", ".join(f"'{kind}'" for kind in _EXCLUDED_KINDS)
            thumbs = ", ".join(f"'{kind}'" for kind in _STOCK_THUMB_KINDS)
            where_clauses.append(f"(figure_kind IS NULL OR figure_kind NOT IN ({excluded}))")
            where_clauses.append(
                f"NOT (figure_kind IN ({thumbs}) AND (width IS NULL OR width <= "
                f"{_STOCK_THUMB_MAX_WIDTH}))"
            )

        where_sql = " AND ".join(where_clauses)

        query_str = f"""
        SELECT * FROM (
            SELECT
                id, source, rag_collection_id, figure_number, caption, attribution,
                image_type, page_number, chapter, section, surrounding_text,
                storage_key, storage_url, format, width, height, file_size_bytes,
                original_format, alt_text_fr, alt_text_en, semantic_tags, created_at,
                figure_kind, image_hash, caption_fr, caption_en,
                1 - ({vec_expr}) as similarity
            FROM source_images
            WHERE {where_sql}
        ) sub
        WHERE similarity >= :min_similarity
        ORDER BY similarity DESC
        LIMIT :limit
        """

        params["min_similarity"] = min_similarity
        params["limit"] = top_k

        try:
            query_obj = text(query_str).bindparams(**params)
            result = await session.execute(query_obj)
            rows = result.fetchall()
        except Exception as e:
            logger.error("Source image semantic search failed", error=str(e))
            raise

        image_dicts = []
        for row in rows:
            img = SourceImage(
                id=row.id,
                source=row.source,
                rag_collection_id=row.rag_collection_id,
                figure_number=row.figure_number,
                caption=row.caption,
                attribution=row.attribution,
                image_type=row.image_type,
                page_number=row.page_number,
                chapter=row.chapter,
                section=row.section,
                surrounding_text=row.surrounding_text,
                storage_key=row.storage_key,
                storage_url=row.storage_url,
                format=row.format,
                width=row.width,
                height=row.height,
                file_size_bytes=row.file_size_bytes,
                original_format=row.original_format,
                alt_text_fr=row.alt_text_fr,
                alt_text_en=row.alt_text_en,
                semantic_tags=row.semantic_tags,
                created_at=row.created_at,
                figure_kind=row.figure_kind,
                image_hash=row.image_hash,
                caption_fr=row.caption_fr,
                caption_en=row.caption_en,
            )
            meta = img.to_meta_dict()
            meta["image_hash"] = row.image_hash
            meta["similarity"] = float(row.similarity)
            image_dicts.append(meta)

        logger.info(
            "Source image semantic search completed",
            results=len(image_dicts),
            top_similarity=image_dicts[0]["similarity"] if image_dicts else 0,
        )
        return image_dicts

    async def verify_search_functionality(
        self, session: AsyncSession | None = None
    ) -> dict[str, Any]:
        """
        Verify that semantic search is working correctly.

        Returns:
            Verification results including sample searches
        """
        session_provided = session is not None
        if not session_provided:
            from app.infrastructure.persistence.database import async_session_factory

            async with async_session_factory() as session:
                return await self._verify_search(session)
        else:
            return await self._verify_search(session)

    async def _verify_search(self, session: AsyncSession) -> dict[str, Any]:
        """Perform verification tests."""
        verification_results = {
            "status": "unknown",
            "total_chunks": 0,
            "chunks_with_embeddings": 0,
            "sample_searches": [],
        }

        try:
            # Count total chunks
            total_result = await session.execute(select(DocumentChunk))
            total_chunks = len(total_result.scalars().all())
            verification_results["total_chunks"] = total_chunks

            if total_chunks == 0:
                verification_results["status"] = "no_data"
                return verification_results

            # Count chunks with embeddings
            embedded_result = await session.execute(
                select(DocumentChunk).where(DocumentChunk.embedding.isnot(None))
            )
            embedded_chunks = len(embedded_result.scalars().all())
            verification_results["chunks_with_embeddings"] = embedded_chunks

            if embedded_chunks == 0:
                verification_results["status"] = "no_embeddings"
                return verification_results

            # Test sample searches
            test_queries = [
                "public health surveillance",
                "épidémiologie santé publique",
                "biostatistics data analysis",
                "health systems strengthening",
            ]

            for query in test_queries:
                try:
                    results = await self.search(query, top_k=3, min_similarity=0.0, session=session)

                    verification_results["sample_searches"].append(
                        {
                            "query": query,
                            "results_count": len(results),
                            "top_similarity": results[0].similarity_score if results else 0.0,
                            "sources": list(set(r.chunk.source for r in results))
                            if results
                            else [],
                        }
                    )
                except Exception as e:
                    verification_results["sample_searches"].append(
                        {"query": query, "error": str(e)}
                    )

            # Determine overall status
            successful_searches = sum(
                1
                for search in verification_results["sample_searches"]
                if "error" not in search and search["results_count"] > 0
            )

            if successful_searches >= len(test_queries) // 2:
                verification_results["status"] = "healthy"
            else:
                verification_results["status"] = "degraded"

        except Exception as e:
            verification_results["status"] = "error"
            verification_results["error"] = str(e)

        return verification_results

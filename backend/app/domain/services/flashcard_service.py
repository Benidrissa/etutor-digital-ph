"""Service for flashcard generation and management."""

import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ai.claude_service import ClaudeService
from app.ai.prompts.flashcard import format_rag_context_for_flashcards, get_flashcard_system_prompt
from app.ai.rag.retriever import SemanticRetriever
from app.api.v1.schemas.content import FlashcardContent, FlashcardSetResponse
from app.domain.models.content import GeneratedContent
from app.domain.models.course import Course
from app.domain.models.module import Module
from app.domain.services.lesson_service import other_language, retrieve_with_fallback
from app.domain.services.platform_settings_service import SettingsCache

logger = structlog.get_logger()


class FlashcardGenerationService:
    """Service for generating and managing flashcard content."""

    def __init__(self, claude_service: ClaudeService, semantic_retriever: SemanticRetriever):
        """Initialize the flashcard generation service.

        Args:
            claude_service: Claude AI service for content generation
            semantic_retriever: RAG retriever for getting relevant content chunks
        """
        self.claude_service = claude_service
        self.semantic_retriever = semantic_retriever

    async def get_or_generate_flashcard_set(
        self,
        module_id: uuid.UUID,
        language: str,
        country: str,
        level: int,
        session: AsyncSession,
        force_regenerate: bool = False,
        quality_constraints: list[str] | None = None,
    ) -> FlashcardSetResponse:
        """Get existing flashcard set or generate new one.

        Args:
            module_id: Module UUID to generate flashcards for
            language: Target language (fr/en)
            country: User's country code for contextualization
            level: User's competency level (1-4)
            session: Database session

        Returns:
            FlashcardSetResponse with generated or cached flashcard set

        Raises:
            ValueError: If module not found or invalid parameters
            Exception: If generation fails
        """
        logger.info(
            "Starting flashcard generation request",
            module_id=str(module_id),
            language=language,
            country=country,
            level=level,
        )

        # Check cache first (unless quality loop forced regen with constraints).
        existing_content = await self._get_cached_flashcard_set(
            module_id=module_id,
            language=language,
            country_context=country,
            level=level,
            session=session,
        )

        if existing_content and not force_regenerate:
            logger.info("Returning cached flashcard set", content_id=str(existing_content.id))
            return self._build_response_from_content(existing_content, cached=True)

        # Honour the manual-edit lock even when force_regenerate is set (#2215).
        if (
            existing_content
            and force_regenerate
            and getattr(existing_content, "is_manually_edited", False)
        ):
            logger.info(
                "Returning manually-edited flashcard set (locked, ignoring force_regenerate)",
                content_id=str(existing_content.id),
            )
            return self._build_response_from_content(existing_content, cached=True)

        # Generate new flashcard set
        logger.info("Generating new flashcard set")
        generated_content = await self._generate_flashcard_set(
            module_id=module_id,
            language=language,
            country=country,
            level=level,
            session=session,
            existing_content=existing_content if force_regenerate else None,
            quality_constraints=quality_constraints,
        )

        return self._build_response_from_content(generated_content, cached=False)

    async def _get_cached_flashcard_set(
        self,
        module_id: uuid.UUID,
        language: str,
        country_context: str,
        level: int,
        session: AsyncSession,
    ) -> GeneratedContent | None:
        """Look for existing flashcard set in cache.

        Args:
            module_id: Module UUID
            language: Content language
            country_context: User's country
            level: Competency level
            session: Database session

        Returns:
            Existing GeneratedContent or None if not found
        """
        query = select(GeneratedContent).where(
            GeneratedContent.module_id == module_id,
            GeneratedContent.content_type == "flashcard",
            GeneratedContent.language == language,
            GeneratedContent.country_context == country_context,
            GeneratedContent.level == level,
        )

        result = await session.execute(query)
        return result.scalar_one_or_none()

    @staticmethod
    def _resolve_books_sources(module: Module) -> dict | None:
        """Return books_sources for the semantic retriever.

        Admin-created courses index chunks with source=rag_collection_id,
        so always prefer that over books_sources (which may contain PDF
        filenames that don't match the stored chunk source).
        Legacy courses (no rag_collection_id) use books_sources as-is.

        Mirrors the staticmethod on the lesson/case-study generators; the
        services share no base class, so the resolver is duplicated (#2491).
        """
        course = module.course
        if course and course.rag_collection_id:
            return {course.rag_collection_id: []}
        if module.books_sources:
            return module.books_sources
        return None

    async def _generate_flashcard_set(
        self,
        module_id: uuid.UUID,
        language: str,
        country: str,
        level: int,
        session: AsyncSession,
        existing_content: GeneratedContent | None = None,
        quality_constraints: list[str] | None = None,
    ) -> GeneratedContent:
        """Generate new flashcard set using Claude AI and RAG.

        Args:
            module_id: Module UUID
            language: Target language
            country: User's country code
            level: Competency level
            session: Database session

        Returns:
            Generated content stored in database

        Raises:
            ValueError: If module not found or generation fails
        """
        module_query = (
            select(Module).where(Module.id == module_id).options(selectinload(Module.course))
        )
        module_result = await session.execute(module_query)
        module = module_result.scalar_one_or_none()

        if module is None:
            raise ValueError(f"Module {module_id} not found")

        module_title = module.title_fr if language == "fr" else module.title_en

        # Search in both languages so sources are picked for their content, not
        # their language (#2796). No domain words: courses aren't all public
        # health, and "level N" only added noise to the embedding.
        queries = {
            "fr": f"concepts clés vocabulaire définitions {module.title_fr}",
            "en": f"key concepts vocabulary definitions {module.title_en}",
        }
        query = queries.get(language, queries["en"])

        logger.info("Retrieving relevant content chunks", query=query)

        # Retrieve relevant chunks using RAG, scoped to this module's course
        # (#2491). Reuses the lesson/case-study fallback helper so an un-indexed
        # course raises CourseNotIndexedError instead of silently borrowing
        # off-topic chunks from other courses. Flashcards are module-level
        # (no unit), so "flashcards" is passed as the unit_id log label.
        search_results = await retrieve_with_fallback(
            self.semantic_retriever,
            module,
            self._resolve_books_sources(module),
            [query, queries[other_language(language)]],
            "flashcards",
            level,
            language,
            session,
            top_k=SettingsCache.instance().get("ai-rag-flashcard-top-k", 12),
        )

        logger.info(f"Retrieved {len(search_results)} content chunks")

        # Format context for Claude
        rag_context = format_rag_context_for_flashcards(
            chunks=search_results,
            module_title=module_title,
            language=language,
        )

        # Generate system prompt
        course: Course | None = module.course
        system_prompt = get_flashcard_system_prompt(
            language=language,
            country=country,
            level=level,
            course_title=(
                (course.title_fr if language == "fr" else course.title_en) if course else None
            ),
            course_description=(
                (course.description_fr if language == "fr" else course.description_en)
                if course
                else None
            ),
            module_title=module_title,
            course=course,
        )

        logger.info("Calling Claude API for flashcard generation")

        # Append quality-loop constraints if provided (#2215).
        if quality_constraints:
            from app.ai.prompts.quality import constraints_block_from_report

            rag_context = rag_context + constraints_block_from_report(quality_constraints)

        # Call Claude API
        try:
            response = await self.claude_service.generate_structured_content(
                system_prompt, rag_context, "flashcard"
            )

            # response is already a parsed dict from generate_structured_content
            if isinstance(response, list):
                logger.warning("Flashcard response is bare array — missing __complete sentinel")
                flashcard_data = response
            elif isinstance(response, dict):
                if not response.get("__complete"):
                    logger.warning("Flashcard response missing __complete sentinel")
                flashcard_data = response.get("flashcards", response.get("cards", [response]))
                if not isinstance(flashcard_data, list):
                    flashcard_data = [response]
            else:
                raise ValueError("Unexpected response type from Claude API")

            _min_count = SettingsCache.instance().get(
                "flashcards-min-generated-count",
                15,
            )
            if len(flashcard_data) < _min_count:
                logger.warning(f"Generated only {len(flashcard_data)} flashcards, expected 15-30")

            logger.info(f"Successfully generated {len(flashcard_data)} flashcards")

        except Exception as e:
            logger.error("Claude API call failed", error=str(e))
            raise ValueError(f"Content generation failed: {str(e)}")

        # Store in database. When called via the quality regen loop the
        # caller passes ``existing_content``; we overwrite that row in
        # place (and bump revision implicitly via the caller's pre-image
        # snapshot in ``generated_content_revisions``) instead of
        # inserting a new row that would race the unique index.
        new_content_payload = {"flashcards": flashcard_data}
        new_sources = self._extract_sources_from_flashcards(flashcard_data)
        if existing_content is not None:
            existing_content.content = new_content_payload
            existing_content.sources_cited = new_sources
            existing_content.country_context = country
            existing_content.validated = False
            await session.commit()
            await session.refresh(existing_content)
            logger.info(
                "Flashcard set regenerated in place",
                content_id=str(existing_content.id),
            )
            return existing_content

        content_id = uuid.uuid4()
        generated_content = GeneratedContent(
            id=content_id,
            module_id=module_id,
            content_type="flashcard",
            language=language,
            level=level,
            content=new_content_payload,
            sources_cited=new_sources,
            country_context=country,
            validated=False,
        )

        session.add(generated_content)
        try:
            await session.commit()
            await session.refresh(generated_content)
        except IntegrityError:
            await session.rollback()
            logger.warning(
                "Flashcard cache INSERT conflict (race condition), fetching existing row",
                module_id=str(module_id),
                language=language,
                country=country,
                level=level,
            )
            conflict_result = await session.execute(
                select(GeneratedContent).where(
                    GeneratedContent.module_id == module_id,
                    GeneratedContent.content_type == "flashcard",
                    GeneratedContent.language == language,
                    GeneratedContent.country_context == country,
                    GeneratedContent.level == level,
                )
            )
            return conflict_result.scalar_one()

        logger.info("Flashcard set saved to database", content_id=str(content_id))
        return generated_content

    def _extract_sources_from_flashcards(self, flashcard_data: list) -> list[str]:
        """Extract unique sources cited across all flashcards.

        Args:
            flashcard_data: List of flashcard dictionaries

        Returns:
            List of unique source citations
        """
        sources = set()
        for card in flashcard_data:
            if "sources_cited" in card and isinstance(card["sources_cited"], list):
                sources.update(card["sources_cited"])
        return list(sources)

    def _build_response_from_content(
        self, content: GeneratedContent, cached: bool
    ) -> FlashcardSetResponse:
        """Build FlashcardSetResponse from GeneratedContent.

        Args:
            content: Database content object
            cached: Whether this was retrieved from cache

        Returns:
            Properly formatted response object
        """
        # Parse flashcard content
        flashcard_data = content.content.get("flashcards", [])

        # Convert to Pydantic models for validation
        flashcards = []
        for card_data in flashcard_data:
            try:
                flashcard = FlashcardContent(**card_data)
                flashcards.append(flashcard)
            except Exception as e:
                logger.warning("Invalid flashcard data, skipping", error=str(e), card=card_data)
                continue

        return FlashcardSetResponse(
            id=content.id,
            module_id=content.module_id,
            content_type="flashcard",
            language=content.language,
            level=content.level,
            country_context=content.country_context or "",
            flashcards=flashcards,
            generated_at=content.generated_at.isoformat(),
            cached=cached,
        )

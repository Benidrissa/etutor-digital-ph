"""System prompts for flashcard generation."""

from typing import TYPE_CHECKING, Literal

from app.ai.prompts.lesson import _apply_settings_template
from app.ai.rag.citations import chunk_source_ref

if TYPE_CHECKING:
    from app.domain.models.course import Course

# Mapping of country codes to French names for contextualization
COUNTRY_NAMES_FR = {
    "SN": "Sénégal",
    "ML": "Mali",
    "BF": "Burkina Faso",
    "NE": "Niger",
    "GH": "Ghana",
    "CI": "Côte d'Ivoire",
    "GN": "Guinée",
    "LR": "Libéria",
    "SL": "Sierra Leone",
    "GM": "Gambie",
    "GW": "Guinée-Bissau",
    "CV": "Cap-Vert",
    "NG": "Nigéria",
    "BJ": "Bénin",
    "TG": "Togo",
    # Catch-all options ("Other West African" / "Other") have no single country;
    # fall back to the regional name so prompts stay grammatical and on-domain.
    "OWA": "Afrique de l'Ouest",
    "OTH": "Afrique de l'Ouest",
}

COUNTRY_NAMES_EN = {
    "SN": "Senegal",
    "ML": "Mali",
    "BF": "Burkina Faso",
    "NE": "Niger",
    "GH": "Ghana",
    "CI": "Côte d'Ivoire",
    "GN": "Guinea",
    "LR": "Liberia",
    "SL": "Sierra Leone",
    "GM": "Gambia",
    "GW": "Guinea-Bissau",
    "CV": "Cape Verde",
    "NG": "Nigeria",
    "BJ": "Benin",
    "TG": "Togo",
    # Catch-all options ("Other West African" / "Other") have no single country;
    # fall back to the regional name so prompts stay grammatical and on-domain.
    "OWA": "West Africa",
    "OTH": "West Africa",
}


def get_flashcard_system_prompt(
    language: Literal["fr", "en"],
    country: str,
    level: int,
    course_title: str | None = None,
    course_description: str | None = None,
    module_title: str = "",
    syllabus_context: str = "",
    course_domain: str = "",
    course: "Course | None" = None,
) -> str:
    """Generate system prompt for flashcard content generation."""
    from app.ai.prompts.audience import detect_audience, get_audience_guidance

    audience = detect_audience(course)
    key = "ai-prompt-flashcard-kids-system" if audience.is_kids else "ai-prompt-flashcard-system"
    extra: dict = {}
    if audience.is_kids:
        extra["age_range"] = f"{audience.age_min}-{audience.age_max}"
        extra["audience_guidance"] = get_audience_guidance(audience, language)
    return _apply_settings_template(
        key,
        language,
        country,
        level,
        "",
        course_title,
        course_description,
        module_title,
        "",
        syllabus_context,
        course_domain,
        **extra,
    )


def format_rag_context_for_flashcards(
    chunks: list, module_title: str, language: Literal["fr", "en"]
) -> str:
    """Format RAG chunks into context for flashcard generation."""

    if language == "fr":
        context_intro = f"""DEMANDE : Génère des flashcards pour le module "{module_title}"

DOCUMENTS DE RÉFÉRENCE pour extraction des concepts :
"""

        sources_section = "\nSOURCES DISPONIBLES :\n"

    else:  # English
        context_intro = f"""REQUEST: Generate flashcards for module "{module_title}"

REFERENCE DOCUMENTS for concept extraction:
"""

        sources_section = "\nAVAILABLE SOURCES:\n"

    # Format chunks
    formatted_chunks = []
    sources = set()

    for i, chunk in enumerate(chunks, 1):
        # SearchResult or a bare chunk
        content = chunk.chunk.content if hasattr(chunk, "chunk") else chunk.content
        # Document name, not the collection UUID (#2782).
        source_ref = chunk_source_ref(chunk)

        formatted_chunks.append(f"[Extrait {i} - {source_ref}]\n{content}\n")
        sources.add(source_ref)

    # Build full context
    full_context = context_intro
    full_context += "\n".join(formatted_chunks)
    full_context += sources_section
    full_context += "\n".join(f"- {source}" for source in sorted(sources))

    return full_context

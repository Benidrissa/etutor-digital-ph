"""How a retrieved chunk is named in prompts and in stored citations."""

from typing import Any


def chunk_source_ref(chunk: Any) -> str:
    """``"<document>[ Ch.<chapter>][, p.<page>]"`` for a retrieved chunk.

    ``chunk`` is a ``SearchResult`` or a bare ``DocumentChunk``. For AI-created
    courses ``DocumentChunk.source`` is the course's collection UUID, so the
    document name resolved by the retriever (``SearchResult.source_label``) is
    used when there is one; otherwise the source key (e.g. ``"donaldson"``), as
    before (#2782).
    """
    inner = getattr(chunk, "chunk", chunk)
    label = getattr(chunk, "source_label", None)
    if not isinstance(label, str) or not label:
        label = None
    ref = label or (getattr(inner, "source", None) or "").title()
    chapter = getattr(inner, "chapter", None)
    page = getattr(inner, "page", None)
    if chapter:
        ref += f" Ch.{chapter}"
    if page:
        ref += f", p.{page}"
    return ref

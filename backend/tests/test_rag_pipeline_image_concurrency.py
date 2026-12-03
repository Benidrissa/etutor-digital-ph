"""Image indexation runs images concurrently and resumes a partial run (#2781)."""

import asyncio
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from app.ai.rag.image_extractor import ExtractedImage
from app.ai.rag.pipeline import RAGPipeline, _run_all_or_raise


def _image(n: int, image_hash: str | None = None) -> ExtractedImage:
    return ExtractedImage(
        image_bytes=b"webp",
        width=300,
        height=200,
        original_format="png",
        file_size_bytes=4,
        page_number=n,
        figure_number=f"Figure {n}",
        caption=f"Caption {n}",
        attribution=None,
        image_type="diagram",
        surrounding_text="text",
        chapter="Chapter 1",
        section=None,
        image_hash=image_hash,
    )


def _session(existing_rows: list | None = None) -> AsyncMock:
    """A session whose first query returns the resource's existing rows."""
    session = AsyncMock()
    session.add = MagicMock()
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = existing_rows or []
    other = MagicMock()
    other.scalar_one_or_none.return_value = None  # no cross-course donor
    session.execute = AsyncMock(side_effect=[rows_result] + [other] * 50)
    return session


@pytest.fixture
def pdf_path():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Book.pdf"
        path.touch()
        yield path


def _vision_patches(caption_delay: float = 0.0, tracker: dict | None = None):
    async def read_caption(image_bytes):
        if tracker is not None:
            tracker["running"] += 1
            tracker["peak"] = max(tracker["peak"], tracker["running"])
        await asyncio.sleep(caption_delay)
        if tracker is not None:
            tracker["running"] -= 1
        return SimpleNamespace(is_body_text=False, caption=None)

    return (
        patch("app.ai.rag.pipeline.read_figure_caption", side_effect=read_caption),
        patch(
            "app.ai.rag.pipeline.classify_figure",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(kind="photo"),
        ),
        patch(
            "app.ai.rag.pipeline.translate_figure_caption",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(
                caption_fr="fr", caption_en="en", alt_text_fr="afr", alt_text_en="aen"
            ),
        ),
        patch(
            "app.ai.rag.pipeline.S3StorageService.upload_bytes",
            new_callable=AsyncMock,
            return_value="http://minio/x.webp",
        ),
        patch(
            "app.ai.rag.pipeline.ImageLinker",
            return_value=MagicMock(link_images_to_chunks=AsyncMock(return_value=0)),
        ),
    )


def _pipeline() -> RAGPipeline:
    embeddings = AsyncMock()
    embeddings.generate_embedding = AsyncMock(return_value=[0.1] * 1536)
    return RAGPipeline(embeddings)


@pytest.mark.asyncio
async def test_images_are_processed_concurrently_up_to_the_setting(pdf_path):
    tracker = {"running": 0, "peak": 0}
    images = [_image(n) for n in range(1, 9)]
    session = _session()
    linker = MagicMock()
    linker.link_images_to_chunks = AsyncMock(return_value=0)

    p = _vision_patches(caption_delay=0.02, tracker=tracker)
    with (
        patch(
            "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
            return_value=images,
        ),
        patch("app.ai.rag.pipeline._image_concurrency", return_value=3),
        p[0],
        p[1],
        p[2],
        p[3],
        patch("app.ai.rag.pipeline.ImageLinker", return_value=linker),
    ):
        count = await _pipeline().process_pdf_images(
            pdf_path=str(pdf_path), source="col", session=session
        )

    assert count == 8
    assert session.add.call_count == 8
    assert tracker["peak"] == 3
    stored = [c.args[0] for c in session.add.call_args_list]
    assert all(row.caption_fr == "fr" and row.figure_kind == "photo" for row in stored)
    assert all(row.embedding == [0.1] * 1536 for row in stored)
    linker.link_images_to_chunks.assert_awaited_once()


@pytest.mark.asyncio
async def test_rerun_keeps_stored_images_and_drops_stale_rows(pdf_path):
    resource_id = uuid.uuid4()
    kept = SimpleNamespace(id=uuid.uuid4(), image_hash="h1", page_number=1)
    stale = SimpleNamespace(id=uuid.uuid4(), image_hash="gone", page_number=9)
    images = [_image(1, "h1"), _image(2, "h2")]
    session = _session(existing_rows=[kept, stale])
    progress = []

    p = _vision_patches()
    with (
        patch(
            "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
            return_value=images,
        ),
        p[0],
        p[1],
        p[2],
        p[3] as upload,
        p[4],
    ):
        count = await _pipeline().process_pdf_images(
            pdf_path=str(pdf_path),
            source="col",
            session=session,
            course_resource_id=resource_id,
            progress_callback=lambda done, total, label: progress.append((done, total)),
        )

    assert count == 2  # one kept + one processed
    upload.assert_awaited_once()  # only the missing image was uploaded
    [stored] = [c.args[0] for c in session.add.call_args_list]
    assert stored.page_number == 2
    deletes = [
        str(c.args[0]) for c in session.execute.await_args_list if "DELETE" in str(c.args[0])
    ]
    assert len(deletes) == 1  # the stale row
    assert progress[0] == (1, 2) and progress[-1] == (2, 2)


@pytest.mark.asyncio
async def test_soft_time_limit_in_one_image_propagates_unwrapped():
    started = []

    async def worker(n: int):
        started.append(n)
        if n == 0:
            raise SoftTimeLimitExceeded()
        await asyncio.sleep(1)

    with pytest.raises(SoftTimeLimitExceeded):
        await _run_all_or_raise([worker(n) for n in range(3)])


@pytest.mark.asyncio
async def test_run_all_or_raise_cancels_the_rest_on_failure():
    finished = []

    async def slow():
        await asyncio.sleep(1)
        finished.append("slow")

    async def boom():
        raise ValueError("boom")

    with pytest.raises(ValueError):
        await _run_all_or_raise([slow(), boom()])
    assert finished == []


class TestStoreChunksBatchedDedup:
    @staticmethod
    def _chunk(index: int, content: str, source: str = "col"):
        return SimpleNamespace(
            source=source,
            chunk_index=index,
            content=content,
            chapter=None,
            page=1,
            level=None,
            language="en",
            token_count=3,
            course_resource_id=None,
        )

    @pytest.mark.asyncio
    async def test_one_lookup_per_source_and_duplicates_skipped(self):
        import hashlib

        existing = MagicMock()
        existing.all.return_value = [(0, hashlib.md5(b"already stored").hexdigest())]
        session = AsyncMock()
        session.add = MagicMock()
        session.execute = AsyncMock(return_value=existing)
        chunks = [
            self._chunk(0, "already stored"),
            self._chunk(1, "new text"),
            self._chunk(1, "new text"),  # duplicate inside the batch
            self._chunk(2, "more text"),
        ]

        stored = await _pipeline()._store_chunks(chunks, [[0.0]] * len(chunks), session)

        assert stored == 2
        assert session.execute.await_count == 1
        assert [c.args[0].content for c in session.add.call_args_list] == [
            "new text",
            "more text",
        ]

"""Unit tests for image extraction integration in RAGPipeline."""

import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai.rag.image_extractor import ExtractedImage
from app.ai.rag.image_linker import ImageLinker
from app.ai.rag.pipeline import RAGPipeline


def _make_extracted_image(**kwargs) -> ExtractedImage:
    defaults = dict(
        image_bytes=b"fake_webp_data",
        width=300,
        height=200,
        original_format="png",
        file_size_bytes=14,
        page_number=1,
        figure_number="Figure 1",
        caption="Diagram of disease spread",
        attribution=None,
        image_type="diagram",
        surrounding_text="surrounding text about disease",
        chapter="Chapter 1",
        section=None,
    )
    defaults.update(kwargs)
    return ExtractedImage(**defaults)


class TestRAGPipelineProcessPDFImages:
    def setup_method(self):
        self.embedding_service = AsyncMock()
        self.embedding_service.generate_embedding = AsyncMock(return_value=[0.1] * 1536)
        self.pipeline = RAGPipeline(self.embedding_service)
        self.temp_dir = tempfile.mkdtemp()

    def teardown_method(self):
        import shutil

        shutil.rmtree(self.temp_dir)

    @pytest.mark.asyncio
    async def test_raises_file_not_found_for_missing_pdf(self):
        with pytest.raises(FileNotFoundError):
            await self.pipeline.process_pdf_images(
                pdf_path="/nonexistent/path.pdf",
                source="donaldson",
            )

    @pytest.mark.asyncio
    async def test_returns_zero_when_no_images_extracted(self):
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        with patch(
            "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
            return_value=[],
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
            )

        assert count == 0

    @pytest.mark.asyncio
    async def test_uploads_images_and_stores_metadata(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/bucket/source-images/donaldson/1_Figure_1.webp",
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=1
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        mock_session.add.assert_called_once()
        mock_session.commit.assert_called()

    @pytest.mark.asyncio
    async def test_storage_key_contains_source_and_page(self):
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image(page_number=5, figure_number="Figure 3.2")
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        captured_key = {}

        async def capture_upload(key, data, content_type):
            captured_key["key"] = key
            return f"http://minio/{key}"

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                side_effect=capture_upload,
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert "source-images/donaldson" in captured_key["key"]
        assert "5_" in captured_key["key"]

    @pytest.mark.asyncio
    async def test_upload_failure_skips_image_gracefully(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                side_effect=ConnectionError("MinIO unreachable"),
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 0
        mock_session.add.assert_not_called()

    @pytest.mark.asyncio
    async def test_embedding_failure_stores_image_without_embedding(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        self.embedding_service.generate_embedding = AsyncMock(side_effect=Exception("OpenAI error"))
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/bucket/key.webp",
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        added_image = mock_session.add.call_args[0][0]
        assert added_image.embedding is None

    @pytest.mark.asyncio
    async def test_links_images_to_chunks_after_storing(self):
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        mock_linker = AsyncMock()
        mock_linker.link_images_to_chunks = AsyncMock(return_value=3)

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch("app.ai.rag.pipeline.ImageLinker", return_value=mock_linker),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        mock_linker.link_images_to_chunks.assert_called_once_with("donaldson", mock_session)

    @pytest.mark.asyncio
    async def test_should_stop_skips_remaining_images_but_still_links(self):
        """#2659: the task's time budget stops the loop between images; what
        was already stored must still be linked."""
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        images = [
            _make_extracted_image(page_number=n, figure_number=f"Figure {n}") for n in (1, 2, 3)
        ]
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        mock_linker = AsyncMock()
        mock_linker.link_images_to_chunks = AsyncMock(return_value=2)
        checks = iter([False, False, True])  # budget runs out before the 3rd image

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=images,
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch("app.ai.rag.pipeline.ImageLinker", return_value=mock_linker),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
                should_stop=lambda: next(checks),
            )

        assert count == 2
        assert mock_session.add.call_count == 2
        mock_linker.link_images_to_chunks.assert_called_once_with("donaldson", mock_session)

    @pytest.mark.asyncio
    async def test_multiple_images_all_stored(self):
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        images = [
            _make_extracted_image(page_number=1, figure_number="Figure 1"),
            _make_extracted_image(page_number=2, figure_number="Figure 2"),
            _make_extracted_image(page_number=3, figure_number=None),
        ]
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=images,
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=2
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 3
        assert mock_session.add.call_count == 3

    @pytest.mark.asyncio
    async def test_translation_runs_when_caption_missing_but_figure_number_set(self):
        """#2272: figure with empty caption + figure_number should still translate.

        Pre-fix the gate `if img.caption and img.caption.strip()` skipped
        translation entirely, so caption_fr/caption_en stayed NULL and the
        frontend dropped to the (also NULL) raw caption fallback. The fix
        runs translation with surrounding_text as the input.
        """
        from app.ai.translation.figure_translator import FigureTranslation

        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image(
            caption=None,
            figure_number="Figure 1.2",
            surrounding_text="A diagram showing the surveillance system architecture.",
        )
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        translation_stub = FigureTranslation(
            caption_fr="Architecture du système de surveillance",
            caption_en="Surveillance system architecture",
            alt_text_fr="Schéma d'architecture",
            alt_text_en="Architecture diagram",
        )

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch(
                "app.ai.rag.pipeline.translate_figure_caption",
                new_callable=AsyncMock,
                return_value=translation_stub,
            ) as mock_translate,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        mock_translate.assert_called_once()
        call_kwargs = mock_translate.call_args.kwargs
        assert call_kwargs["figure_number"] == "Figure 1.2"
        # surrounding_text was used as the input (truncated to 200 chars).
        assert call_kwargs["caption"].startswith("A diagram showing")

        added_image = mock_session.add.call_args[0][0]
        assert added_image.caption_fr == "Architecture du système de surveillance"
        assert added_image.caption_en == "Surveillance system architecture"
        assert added_image.alt_text_fr == "Schéma d'architecture"
        assert added_image.alt_text_en == "Architecture diagram"

    @pytest.mark.asyncio
    async def test_translation_retries_once_on_failure(self):
        """Transient translation failures retry once before giving up."""
        from app.ai.translation.figure_translator import FigureTranslation

        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        translation_stub = FigureTranslation(
            caption_fr="FR", caption_en="EN", alt_text_fr="FR alt", alt_text_en="EN alt"
        )

        translate_mock = AsyncMock(side_effect=[RuntimeError("transient"), translation_stub])

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch("app.ai.rag.pipeline.translate_figure_caption", translate_mock),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        assert translate_mock.call_count == 2
        added_image = mock_session.add.call_args[0][0]
        assert added_image.caption_fr == "FR"

    @pytest.mark.asyncio
    async def test_translation_failure_after_retry_stores_with_null_locale(self):
        """Two consecutive translation failures: row stored with NULL locale columns."""
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        translate_mock = AsyncMock(
            side_effect=[RuntimeError("first fail"), RuntimeError("second fail")]
        )

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch("app.ai.rag.pipeline.translate_figure_caption", translate_mock),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        assert translate_mock.call_count == 2
        added_image = mock_session.add.call_args[0][0]
        assert added_image.caption_fr is None
        assert added_image.caption_en is None

    @pytest.mark.asyncio
    async def test_rag_collection_id_stored_in_db_record(self):
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image()
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/key.webp",
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                rag_collection_id="rag-col-123",
                session=mock_session,
            )

        added_image = mock_session.add.call_args[0][0]
        assert added_image.rag_collection_id == "rag-col-123"


class TestRAGPipelineDedupTranslation:
    """#2428: cross-course dedup must not persist NULL FR/EN captions.

    The dedup branch clones computed fields from an ``image_hash`` donor and
    skips the normal translation block. When the donor itself lacked
    ``caption_fr``/``caption_en`` the clone inherited NULLs, and the frontend
    silently fell back to the English caption for FR learners.
    """

    def setup_method(self):
        self.embedding_service = AsyncMock()
        self.embedding_service.generate_embedding = AsyncMock(return_value=[0.1] * 1536)
        self.pipeline = RAGPipeline(self.embedding_service)
        self.temp_dir = tempfile.mkdtemp()

    def teardown_method(self):
        import shutil

        shutil.rmtree(self.temp_dir)

    @pytest.fixture(autouse=True)
    def _donor_binary_present(self):
        # These tests exercise the *clone* path, so the donor's binary must be
        # present — otherwise the #2605 heal path kicks in and re-uploads.
        with patch(
            "app.ai.rag.pipeline.S3StorageService.object_exists",
            new_callable=AsyncMock,
            return_value=True,
        ):
            yield

    def _donor(self, **overrides):
        from app.domain.models.source_image import SourceImage

        defaults = dict(
            source="scutchfield",
            page_number=1,
            image_hash="hash123",
            storage_key="source-images/scutchfield/1_Figure_1.webp",
            storage_url="http://minio/key.webp",
            embedding=[0.2] * 1536,
            caption_fr=None,
            caption_en=None,
            alt_text_fr=None,
            alt_text_en=None,
            figure_kind="photo",
            image_type="diagram",
            width=300,
            height=200,
        )
        defaults.update(overrides)
        return SourceImage(**defaults)

    @pytest.mark.asyncio
    async def test_dedup_translates_when_donor_has_null_captions(self):
        from app.ai.translation.figure_translator import FigureTranslation

        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image(image_hash="hash123")
        donor = self._donor(caption_fr=None, caption_en=None)

        donor_result = MagicMock()
        donor_result.scalar_one_or_none = MagicMock(return_value=donor)
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=donor_result)

        translation_stub = FigureTranslation(
            caption_fr="Légende française",
            caption_en="English caption",
            alt_text_fr="Texte alternatif",
            alt_text_en="Alt text",
        )

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.translate_figure_caption",
                new_callable=AsyncMock,
                return_value=translation_stub,
            ) as mock_translate,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        mock_translate.assert_called_once()
        cloned = mock_session.add.call_args[0][0]
        assert cloned.caption_fr == "Légende française"
        assert cloned.caption_en == "English caption"

    @pytest.mark.asyncio
    async def test_dedup_reuses_donor_captions_without_retranslating(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image(image_hash="hash123")
        donor = self._donor(caption_fr="Déjà traduit", caption_en="Already translated")

        donor_result = MagicMock()
        donor_result.scalar_one_or_none = MagicMock(return_value=donor)
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=donor_result)

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.translate_figure_caption",
                new_callable=AsyncMock,
            ) as mock_translate,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        mock_translate.assert_not_called()
        cloned = mock_session.add.call_args[0][0]
        assert cloned.caption_fr == "Déjà traduit"
        assert cloned.caption_en == "Already translated"

    @pytest.mark.asyncio
    async def test_dedup_text_dominant_clone_stays_body_text(self):
        """#2502: a text-dominant crop hash-matching a legacy donor (untagged
        figure_kind) must not inherit the donor's kind — the clone would bypass
        the geometric body_text guard and reach lessons via the retriever."""
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()

        fake_image = _make_extracted_image(image_hash="hash123", is_text_dominant=True)
        donor = self._donor(
            figure_kind=None,
            caption_fr="Déjà traduit",
            caption_en="Already translated",
        )

        donor_result = MagicMock()
        donor_result.scalar_one_or_none = MagicMock(return_value=donor)
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=donor_result)

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.translate_figure_caption",
                new_callable=AsyncMock,
            ),
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path),
                source="donaldson",
                session=mock_session,
            )

        assert count == 1
        cloned = mock_session.add.call_args[0][0]
        assert cloned.figure_kind == "body_text"


class TestRAGPipelineClearSourceImages:
    def setup_method(self):
        self.embedding_service = AsyncMock()
        self.pipeline = RAGPipeline(self.embedding_service)

    @pytest.mark.asyncio
    async def test_returns_zero_when_no_images(self):
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_session.execute = AsyncMock(return_value=mock_result)

        count = await self.pipeline.clear_source_images("donaldson", session=mock_session)
        assert count == 0

    @pytest.mark.asyncio
    async def test_deletes_from_db_and_minio(self):
        from app.domain.models.source_image import SourceImage

        mock_img = MagicMock(spec=SourceImage)
        mock_img.storage_key = "source-images/donaldson/1_Figure_1.webp"

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_img]
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.commit = AsyncMock()

        with patch(
            "app.ai.rag.pipeline.S3StorageService.delete_object",
            new_callable=AsyncMock,
        ) as mock_delete:
            count = await self.pipeline.clear_source_images("donaldson", session=mock_session)

        assert count == 1
        mock_delete.assert_called_once_with(mock_img.storage_key)
        mock_session.commit.assert_called()

    @pytest.mark.asyncio
    async def test_minio_failure_does_not_block_db_delete(self):
        from app.domain.models.source_image import SourceImage

        mock_img = MagicMock(spec=SourceImage)
        mock_img.storage_key = "source-images/donaldson/1_Figure_1.webp"

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_img]
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.commit = AsyncMock()

        with patch(
            "app.ai.rag.pipeline.S3StorageService.delete_object",
            new_callable=AsyncMock,
            side_effect=ConnectionError("MinIO unreachable"),
        ):
            count = await self.pipeline.clear_source_images("donaldson", session=mock_session)

        assert count == 1
        mock_session.commit.assert_called()

    @pytest.mark.asyncio
    async def test_image_without_storage_key_does_not_call_minio(self):
        from app.domain.models.source_image import SourceImage

        mock_img = MagicMock(spec=SourceImage)
        mock_img.storage_key = None

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_img]
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.commit = AsyncMock()

        with patch(
            "app.ai.rag.pipeline.S3StorageService.delete_object",
            new_callable=AsyncMock,
        ) as mock_delete:
            count = await self.pipeline.clear_source_images("donaldson", session=mock_session)

        assert count == 1
        mock_delete.assert_not_called()

    @pytest.mark.asyncio
    async def test_deletes_multiple_images_all_from_minio(self):
        from app.domain.models.source_image import SourceImage

        mock_imgs = []
        for i in range(3):
            m = MagicMock(spec=SourceImage)
            m.storage_key = f"source-images/donaldson/{i}_Figure.webp"
            mock_imgs.append(m)

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = mock_imgs
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.commit = AsyncMock()

        with patch(
            "app.ai.rag.pipeline.S3StorageService.delete_object",
            new_callable=AsyncMock,
        ) as mock_delete:
            count = await self.pipeline.clear_source_images("donaldson", session=mock_session)

        assert count == 3
        assert mock_delete.call_count == 3


class TestRAGPipelineVisionCaption:
    """#2435: vision reads the real caption + flags body-text crops at ingest."""

    def setup_method(self):
        self.embedding_service = AsyncMock()
        self.embedding_service.generate_embedding = AsyncMock(return_value=[0.1] * 1536)
        self.pipeline = RAGPipeline(self.embedding_service)
        self.temp_dir = tempfile.mkdtemp()

    def teardown_method(self):
        import shutil

        shutil.rmtree(self.temp_dir)

    @pytest.mark.asyncio
    async def test_vision_caption_feeds_translator_not_figure_number(self):
        from app.ai.translation.figure_caption_reader import FigureCaptionRead
        from app.ai.translation.figure_translator import FigureTranslation

        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()
        # Extractor left caption empty; only the figure number is known.
        fake_image = _make_extracted_image(caption=None, figure_number="Figure 4.2")
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        translation_stub = FigureTranslation(
            caption_fr="La courbe d'apprentissage",
            caption_en="The learning curve",
            alt_text_fr="courbe",
            alt_text_en="curve",
        )

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/k.webp",
            ),
            patch(
                "app.ai.rag.pipeline.read_figure_caption",
                new_callable=AsyncMock,
                return_value=FigureCaptionRead(
                    caption="The Learning Curve and the Cost of Production", is_body_text=False
                ),
            ),
            patch(
                "app.ai.rag.pipeline.translate_figure_caption",
                new_callable=AsyncMock,
                return_value=translation_stub,
            ) as mock_translate,
            patch("app.ai.rag.pipeline.classify_figure", new_callable=AsyncMock) as mock_classify,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            mock_classify.return_value = MagicMock(kind="chart")
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path), source="donaldson", session=mock_session
            )

        assert count == 1
        # The real caption (not "Figure 4.2") was fed to translation.
        assert (
            mock_translate.call_args.kwargs["caption"]
            == "The Learning Curve and the Cost of Production"
        )
        added = mock_session.add.call_args[0][0]
        assert added.caption == "The Learning Curve and the Cost of Production"

    @pytest.mark.asyncio
    async def test_body_text_crop_tagged_and_classification_skipped(self):
        from app.ai.translation.figure_caption_reader import FigureCaptionRead

        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()
        fake_image = _make_extracted_image(figure_number="Figure 4.1")
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/k.webp",
            ),
            patch(
                "app.ai.rag.pipeline.read_figure_caption",
                new_callable=AsyncMock,
                return_value=FigureCaptionRead(caption=None, is_body_text=True),
            ),
            patch("app.ai.rag.pipeline.translate_figure_caption", new_callable=AsyncMock),
            patch("app.ai.rag.pipeline.classify_figure", new_callable=AsyncMock) as mock_classify,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path), source="donaldson", session=mock_session
            )

        assert count == 1
        added = mock_session.add.call_args[0][0]
        assert added.figure_kind == "body_text"
        mock_classify.assert_not_called()

    async def test_geometric_text_dominant_tagged_body_text_with_vision_off(self):
        """Vision-free path (#2502): the extractor's is_text_dominant flag tags
        the row body_text even when the caption reader is disabled."""
        pdf_path = Path(self.temp_dir) / "test.pdf"
        pdf_path.touch()
        fake_image = _make_extracted_image(figure_number="Figure 4.1", is_text_dominant=True)
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=MagicMock())

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[fake_image],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value="http://minio/k.webp",
            ),
            # Vision disabled — read_figure_caption raises the kill-switch error.
            patch(
                "app.ai.rag.pipeline.read_figure_caption",
                new_callable=AsyncMock,
                side_effect=RuntimeError("vision disabled"),
            ),
            patch("app.ai.rag.pipeline.translate_figure_caption", new_callable=AsyncMock),
            patch("app.ai.rag.pipeline.classify_figure", new_callable=AsyncMock) as mock_classify,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path), source="donaldson", session=mock_session
            )

        assert count == 1
        added = mock_session.add.call_args[0][0]
        assert added.figure_kind == "body_text"
        mock_classify.assert_not_called()


class TestClearResourceChunks:
    """Idempotent re-index: clear_resource_chunks must scope deletion by both
    source and course_resource_id so a re-run replaces (not appends) and sibling
    resources in the same collection are untouched. See #2534.
    """

    def setup_method(self):
        self.pipeline = RAGPipeline(AsyncMock())

    @pytest.mark.asyncio
    async def test_delete_is_scoped_by_source_and_resource_and_returns_rowcount(self):
        import uuid

        rid = uuid.uuid4()
        captured = {}

        async def _execute(stmt):
            captured["stmt"] = stmt
            return MagicMock(rowcount=7)

        session = MagicMock()
        session.execute = AsyncMock(side_effect=_execute)
        session.commit = AsyncMock()

        deleted = await self.pipeline._clear_resource_chunks("collection-x", rid, session)

        assert deleted == 7
        session.commit.assert_awaited_once()
        sql = str(captured["stmt"].compile(compile_kwargs={"literal_binds": False}))
        assert "DELETE FROM document_chunks" in sql
        # Both predicates present — not a collection-wide wipe.
        assert "source" in sql and "course_resource_id" in sql

    @pytest.mark.asyncio
    async def test_returns_zero_when_nothing_deleted(self):
        import uuid

        session = MagicMock()
        session.execute = AsyncMock(return_value=MagicMock(rowcount=0))
        session.commit = AsyncMock()

        deleted = await self.pipeline._clear_resource_chunks("c", uuid.uuid4(), session)
        assert deleted == 0


def _donor_source_image(**overrides):
    """A donor SourceImage stand-in for the per-image donor-clone path (#2605)."""
    donor = MagicMock()
    defaults = {
        "image_hash": "hash-xyz",
        "storage_key": "source-images/deadcoll/book/9_Fig.webp",
        "storage_url": "http://minio/bucket/source-images/deadcoll/book/9_Fig.webp",
        "storage_key_fr": "source-images/deadcoll/book/9_Fig.fr.svg",
        "storage_url_fr": "http://minio/bucket/source-images/deadcoll/book/9_Fig.fr.svg",
        "embedding": [0.5] * 1536,
        "caption": "Figure 1",
        "caption_fr": "Figure 1 fr",
        "caption_en": "Figure 1 en",
        "alt_text_fr": "alt fr",
        "alt_text_en": "alt en",
        "figure_kind": "photo",
        "image_type": "diagram",
        "width": 640,
        "height": 480,
        "file_size_bytes": 999,
        "original_format": "png",
        "format": "webp",
    }
    defaults.update(overrides)
    for k, v in defaults.items():
        setattr(donor, k, v)
    return donor


class TestPerImageDonorCloneHealsDeadReference:
    """The per-image donor clone must verify the donor object exists (#2605)."""

    def setup_method(self):
        self.embedding_service = AsyncMock()
        self.embedding_service.generate_embedding = AsyncMock(return_value=[0.1] * 1536)
        self.pipeline = RAGPipeline(self.embedding_service)
        self.temp_dir = tempfile.mkdtemp()

    def teardown_method(self):
        import shutil

        shutil.rmtree(self.temp_dir)

    def _session_returning(self, donor):
        session = AsyncMock()
        session.add = MagicMock()
        session.commit = AsyncMock()
        exec_result = MagicMock()
        exec_result.scalar_one_or_none = MagicMock(return_value=donor)
        session.execute = AsyncMock(return_value=exec_result)
        return session

    @pytest.mark.asyncio
    async def test_live_donor_is_cloned_without_reupload(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()
        img = _make_extracted_image(image_hash="hash-xyz")
        donor = _donor_source_image()
        session = self._session_returning(donor)

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[img],
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.object_exists",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
            ) as m_upload,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path), source="donaldson", session=session
            )

        assert count == 1
        m_upload.assert_not_called()  # live donor → reuse its storage, no upload
        stored = session.add.call_args[0][0]
        assert stored.storage_key == donor.storage_key
        assert stored.storage_url == donor.storage_url
        self.embedding_service.generate_embedding.assert_not_called()

    @pytest.mark.asyncio
    async def test_dead_donor_is_healed_by_reuploading_bytes(self):
        pdf_path = Path(self.temp_dir) / "Donaldson_test.pdf"
        pdf_path.touch()
        img = _make_extracted_image(image_hash="hash-xyz")
        donor = _donor_source_image()
        session = self._session_returning(donor)
        fresh_url = "http://minio/bucket/source-images/donaldson/Donaldson test/1_Figure_1.webp"
        fresh_key = "source-images/donaldson/Donaldson test/1_Figure_1.webp"

        with (
            patch(
                "app.ai.rag.pipeline.PDFImageExtractor.extract_images_from_pdf",
                return_value=[img],
            ),
            # donor storage_key AND storage_key_fr both missing
            patch(
                "app.ai.rag.pipeline.S3StorageService.object_exists",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.ai.rag.pipeline.S3StorageService.upload_bytes",
                new_callable=AsyncMock,
                return_value=fresh_url,
            ) as m_upload,
            patch.object(
                ImageLinker, "link_images_to_chunks", new_callable=AsyncMock, return_value=0
            ),
        ):
            count = await self.pipeline.process_pdf_images(
                pdf_path=str(pdf_path), source="donaldson", session=session
            )

        assert count == 1
        m_upload.assert_awaited_once()
        up = m_upload.await_args.kwargs
        assert up["key"] == fresh_key  # our own key, not the donor's dead one
        assert up["data"] == img.image_bytes
        stored = session.add.call_args[0][0]
        assert stored.storage_key == fresh_key
        assert stored.storage_url == fresh_url
        assert stored.storage_key_fr is None  # donor FR variant also dead → dropped
        assert stored.embedding == donor.embedding  # reused → no OpenAI call
        self.embedding_service.generate_embedding.assert_not_called()


class TestClearSourceImagesKeepsSharedObjects:
    """#2779 — clones share the donor's MinIO object; clearing one course's rows
    must not delete an object another course's row still references."""

    @staticmethod
    def _img(key: str, key_fr: str | None = None):
        import uuid

        from app.domain.models.source_image import SourceImage

        img = MagicMock(spec=SourceImage)
        img.id = uuid.uuid4()
        img.storage_key = key
        img.storage_key_fr = key_fr
        return img

    @pytest.mark.asyncio
    async def test_object_used_by_another_course_is_kept(self):
        import uuid

        own = self._img("source-images/a/book/1_Fig_1.webp")
        cloned = self._img("source-images/donor/book/2_Fig_2.webp")

        rows_result = MagicMock()
        rows_result.scalars.return_value.all.return_value = [own, cloned]
        refs_result = MagicMock()
        refs_result.all.return_value = [
            (own.id, own.storage_key, None),
            (cloned.id, cloned.storage_key, None),
            # The donor course's own row still points at the cloned object.
            (uuid.uuid4(), cloned.storage_key, None),
        ]
        session = AsyncMock()
        session.execute = AsyncMock(side_effect=[rows_result, refs_result, MagicMock()])

        with patch(
            "app.ai.rag.pipeline.S3StorageService.delete_object",
            new_callable=AsyncMock,
        ) as mock_delete:
            count = await RAGPipeline(AsyncMock()).clear_source_images("a", session=session)

        assert count == 2
        mock_delete.assert_awaited_once_with(own.storage_key)
        session.commit.assert_awaited()

    @pytest.mark.asyncio
    async def test_storage_keys_in_use_matches_fr_variant_and_ignores_deleted_rows(self):
        import uuid

        from app.ai.rag.pipeline import storage_keys_in_use

        deleting = uuid.uuid4()
        other = uuid.uuid4()
        result = MagicMock()
        result.all.return_value = [
            (deleting, "a.webp", "a.fr.svg"),
            (other, "z.webp", "a.fr.svg"),
        ]
        session = AsyncMock()
        session.execute = AsyncMock(return_value=result)

        in_use = await storage_keys_in_use(session, {"a.webp", "a.fr.svg"}, {deleting})

        assert in_use == {"a.fr.svg"}

    @pytest.mark.asyncio
    async def test_storage_keys_in_use_skips_query_without_keys(self):
        from app.ai.rag.pipeline import storage_keys_in_use

        session = AsyncMock()
        assert await storage_keys_in_use(session, set(), set()) == set()
        session.execute.assert_not_called()

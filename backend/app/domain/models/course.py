from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BIGINT, DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.models.base import Base

if TYPE_CHECKING:
    from app.domain.models.certificate import Certificate, CertificateTemplate
    from app.domain.models.course_resource import CourseResource
    from app.domain.models.module import Module
    from app.domain.models.preassessment import CoursePreAssessment
    from app.domain.models.taxonomy import TaxonomyCategory


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String, unique=True, index=True)
    title_fr: Mapped[str] = mapped_column(Text)
    title_en: Mapped[str] = mapped_column(Text)
    description_fr: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    languages: Mapped[str] = mapped_column(String, server_default="fr,en")
    # Admin-set AI-target total hours, fed into the syllabus generation prompt as a soft
    # target. Not the displayed course duration — the API computes that as SUM(modules.
    # estimated_hours) and only falls back to this column for courses without modules
    # yet (drafts, pre-syllabus). See #2223.
    estimated_hours: Mapped[int] = mapped_column(server_default="20")
    module_count: Mapped[int] = mapped_column(server_default="0")
    status: Mapped[str] = mapped_column(
        Enum("draft", "published", "archived", name="coursestatus"), server_default="draft"
    )
    cover_image_url: Mapped[str | None] = mapped_column(String)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rag_collection_id: Mapped[str | None] = mapped_column(String)
    indexation_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    syllabus_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    syllabus_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    creation_step: Mapped[str] = mapped_column(String(20), server_default="upload", nullable=False)
    creation_mode: Mapped[str] = mapped_column(String(20), server_default="legacy", nullable=False)
    preassessment_enabled: Mapped[bool] = mapped_column(server_default="false")
    preassessment_mandatory: Mapped[bool] = mapped_column(server_default="false")
    visibility: Mapped[str] = mapped_column(String(10), server_default="public")
    price_credits: Mapped[int] = mapped_column(BIGINT, server_default="0")
    objectives_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    syllabus_context: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    modules: Mapped[list[Module]] = relationship(back_populates="course", passive_deletes=True)
    enrollments: Mapped[list[UserCourseEnrollment]] = relationship(
        back_populates="course", passive_deletes=True
    )
    resources: Mapped[list[CourseResource]] = relationship(
        back_populates="course", passive_deletes=True
    )
    taxonomy_categories: Mapped[list[TaxonomyCategory]] = relationship(
        secondary="course_taxonomy", lazy="selectin"
    )
    preassessments: Mapped[list[CoursePreAssessment]] = relationship(
        back_populates="course", passive_deletes=True
    )
    certificate_template: Mapped[CertificateTemplate | None] = relationship(
        back_populates="course", uselist=False, passive_deletes=True
    )
    certificates: Mapped[list[Certificate]] = relationship(
        back_populates="course", passive_deletes=True
    )


class CourseSlugAlias(Base):
    """A slug a course had before it was renamed, kept so old links still work (#2817)."""

    __tablename__ = "course_slug_aliases"

    slug: Mapped[str] = mapped_column(String, primary_key=True)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserCourseEnrollment(Base):
    __tablename__ = "user_course_enrollment"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    enrolled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    status: Mapped[str] = mapped_column(
        Enum("active", "completed", "dropped", name="enrollmentstatus"),
        server_default="active",
    )
    completion_pct: Mapped[float] = mapped_column(server_default="0.0")
    last_interacted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    course: Mapped[Course] = relationship(back_populates="enrollments")

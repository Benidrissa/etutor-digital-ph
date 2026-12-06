"""Keep the slugs courses had before a rename (#2817).

``course_slug_aliases`` maps an old course slug to its course, so links to a
renamed course still resolve. The rename itself is done by
``scripts/rename_placeholder_course_slugs.py``, not here.

Revision ID: 116_course_slug_aliases
Revises: 115_ai_usage_call_kind
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "116_course_slug_aliases"
down_revision = "115_ai_usage_call_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "course_slug_aliases",
        sa.Column("slug", sa.String(), primary_key=True),
        sa.Column(
            "course_id",
            UUID(as_uuid=True),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_course_slug_aliases_course_id", "course_slug_aliases", ["course_id"])


def downgrade() -> None:
    op.drop_index("ix_course_slug_aliases_course_id", table_name="course_slug_aliases")
    op.drop_table("course_slug_aliases")

"""Plan 252: registry of published posts and repair of RSS DOIs.

Creates ``published_posts`` (the backend's record of which study each post
tells) and strips the trailing quote/punctuation the old RSS extractor left
on ``articles.doi`` (plan 249 fixed the extractor; 50 rows predate it).

Revision ID: a252c0de0001
Revises: f190a1b2c3d4
"""

import sqlalchemy as sa
from alembic import op

revision = "a252c0de0001"
down_revision = "f190a1b2c3d4"
branch_labels = None
depends_on = None

_TRAILING = ".,;:)]}'\""


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = inspector.get_table_names()
    # DatabaseManager.create_all may have created it already (dev convenience).
    if "published_posts" not in tables:
        op.create_table(
            "published_posts",
            sa.Column("slug", sa.String(300), primary_key=True),
            sa.Column("refinery_id", sa.String(50)),
            sa.Column("article_id", sa.Integer()),
            sa.Column("state", sa.String(20), nullable=False),
            sa.Column("dois", sa.JSON(), nullable=False),
            sa.Column("source_texts", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "state IN ('published', 'in_flight')", name="ck_published_posts_state"
            ),
        )
        op.create_index(
            "ix_published_posts_article_id", "published_posts", ["article_id"]
        )
    if "articles" not in tables or "doi" not in {
        c["name"] for c in inspector.get_columns("articles")
    }:
        return
    bind.execute(
        sa.text(
            "UPDATE articles SET doi = rtrim(doi, :chars) "
            "WHERE doi IS NOT NULL AND doi != rtrim(doi, :chars)"
        ),
        {"chars": _TRAILING},
    )


def downgrade():
    op.drop_index("ix_published_posts_article_id", table_name="published_posts")
    op.drop_table("published_posts")

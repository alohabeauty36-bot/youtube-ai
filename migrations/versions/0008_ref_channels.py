"""ref_channels — Kênh mẫu: đọc kênh nhiều view, lập chủ đề mới, làm video (1 tin nóng/ngày + phần còn lại theo kênh mẫu)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29 20:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "ref_channels" not in tables:
        op.create_table(
            "ref_channels",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("url", sa.String(500), nullable=False),
            sa.Column("youtube_channel_id", sa.String(64), nullable=True, index=True),
            sa.Column("title", sa.String(300), nullable=True),
            sa.Column("note", sa.Text(), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("status", sa.String(20), nullable=False, server_default="new"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("subscribers", sa.Integer(), nullable=True),
            sa.Column("video_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_videos", sa.Integer(), nullable=True),
            sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("analysis", sa.JSON(), nullable=True),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if "ref_videos" not in tables:
        op.create_table(
            "ref_videos",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("ref_channel_id", sa.String(36), nullable=False, index=True),
            sa.Column("youtube_video_id", sa.String(64), nullable=False),
            sa.Column("title", sa.Text(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("tags", sa.JSON(), nullable=True),
            sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("duration_seconds", sa.Integer(), nullable=True),
            sa.Column("views", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("likes", sa.Integer(), nullable=True),
            sa.Column("comments", sa.Integer(), nullable=True),
            sa.Column("top_comments", sa.JSON(), nullable=True),
            sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("ref_channel_id", "youtube_video_id", name="uq_ref_video"),
        )
    if "ref_topics" not in tables:
        op.create_table(
            "ref_topics",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ref_channel_id", sa.String(36), nullable=False, index=True),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("angle", sa.Text(), nullable=False, server_default=""),
            sa.Column("why", sa.Text(), nullable=False, server_default=""),
            sa.Column("audience_questions", sa.JSON(), nullable=True),
            sa.Column("queries", sa.JSON(), nullable=True),
            sa.Column("ref_video_ids", sa.JSON(), nullable=True),
            sa.Column("ref_views", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("potential", sa.Integer(), nullable=True),
            sa.Column("score", sa.Float(), nullable=False, server_default="0", index=True),
            sa.Column("score_reasons", sa.JSON(), nullable=True),
            sa.Column("pillar", sa.String(4), nullable=False, server_default="P1"),
            sa.Column("status", sa.String(20), nullable=False, server_default="new", index=True),
            sa.Column("news_item_id", sa.String(36), nullable=True),
            sa.Column("story_id", sa.String(36), nullable=True),
            sa.Column("sources", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    op.drop_table("ref_topics")
    op.drop_table("ref_videos")
    op.drop_table("ref_channels")

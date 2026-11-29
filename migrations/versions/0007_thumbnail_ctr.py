"""thumbnail_ctr — tạo lại thumbnail, đăng lại lên YouTube, theo dõi CTR (tỷ lệ nhấp) từng video

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29 16:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "video_reach_days" not in tables:
        op.create_table(
            "video_reach_days",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("channel_id", sa.String(64), nullable=False),
            sa.Column("youtube_video_id", sa.String(64), nullable=False),
            sa.Column("day", sa.String(10), nullable=False),
            sa.Column("impressions", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ctr_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.UniqueConstraint("channel_id", "youtube_video_id", "day", name="uq_reach_day"),
        )
        op.create_index("ix_video_reach_days_channel_id", "video_reach_days", ["channel_id"])
        op.create_index("ix_video_reach_days_youtube_video_id", "video_reach_days", ["youtube_video_id"])
        op.create_index("ix_video_reach_days_day", "video_reach_days", ["day"])
    if "thumbnail_changes" not in tables:
        op.create_table(
            "thumbnail_changes",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("story_id", sa.String(36), nullable=False),
            sa.Column("youtube_video_id", sa.String(64), nullable=True),
            sa.Column("actor", sa.String(100), nullable=False),
            sa.Column("action", sa.String(20), nullable=False, server_default="regenerate"),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("ctr_before_pct", sa.Float(), nullable=True),
            sa.Column("impressions_before", sa.Integer(), nullable=True),
            sa.Column("headline", sa.String(100), nullable=True),
            sa.Column("highlight", sa.String(60), nullable=True),
            sa.Column("image_prompt", sa.Text(), nullable=True),
            sa.Column("source", sa.String(20), nullable=True),
            sa.Column("paths", sa.JSON(), nullable=True),
            sa.Column("uploaded_path", sa.String(1000), nullable=True),
            sa.Column("uploaded", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index("ix_thumbnail_changes_at", "thumbnail_changes", ["at"])
        op.create_index("ix_thumbnail_changes_story_id", "thumbnail_changes", ["story_id"])
        op.create_index("ix_thumbnail_changes_youtube_video_id", "thumbnail_changes", ["youtube_video_id"])


def downgrade() -> None:
    op.drop_table("thumbnail_changes")
    op.drop_table("video_reach_days")

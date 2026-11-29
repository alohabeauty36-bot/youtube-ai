"""web_script_requests — viết kịch bản bằng Claude trên web (chủ kênh dán tay qua trang app / Telegram)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 06:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "web_script_requests" in tables:
        return
    op.create_table(
        "web_script_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("story_id", sa.String(36), nullable=False, index=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="waiting", index=True),
        sa.Column("reason", sa.String(20), nullable=False, server_default="first"),
        sa.Column("actual_audio_seconds", sa.Float(), nullable=True),
        sa.Column("prompt_path", sa.String(500), nullable=False, server_default=""),
        sa.Column("prompt_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("target_words", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tg_message_ids", sa.JSON(), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paste_buffer", sa.Text(), nullable=False, server_default=""),
        sa.Column("paste_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_by", sa.String(100), nullable=True),
        sa.Column("via", sa.String(20), nullable=True),
        sa.Column("script_version_id", sa.String(36), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("web_script_requests")

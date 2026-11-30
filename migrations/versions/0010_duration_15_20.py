"""Bài luận 15–20 phút (chủ kênh 30/11/2026): bỏ giá trị thời lượng cũ 600/660/720 giây đã lưu trong Thiết lập để
mặc định mới (900/1050/1200) có hiệu lực. Giá trị chủ kênh tự đặt khác các số cũ thì giữ nguyên.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-30 13:30:00
"""
import json

from alembic import op
import sqlalchemy as sa


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

OLD = {"cfg:duration_min_seconds": 600.0, "cfg:duration_target_seconds": 660.0, "cfg:duration_max_seconds": 720.0}


def upgrade() -> None:
    bind = op.get_bind()
    if "app_settings" not in set(sa.inspect(bind).get_table_names()):
        return
    t = sa.table("app_settings", sa.column("key", sa.String), sa.column("value", sa.JSON))
    for key, value in bind.execute(sa.select(t.c.key, t.c.value).where(t.c.key.in_(list(OLD)))).all():
        v = value if isinstance(value, dict) else (json.loads(value) if isinstance(value, str) else {})
        try:
            if float((v or {}).get("v")) == OLD[key]:
                bind.execute(t.delete().where(t.c.key == key))
        except (TypeError, ValueError):
            continue


def downgrade() -> None:
    pass

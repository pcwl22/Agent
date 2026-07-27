"""add reports index for performance

Revision ID: 20260724_0015
Revises: 20260723_0014
Create Date: 2026-07-24

为 reports 表添加租户级复合索引以优化列表查询性能。
RLS 列表查询按 tenant_id 过滤并按 (created_at DESC, report_id DESC)
排序分页,因此索引必须以 tenant_id 开头。
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = "20260724_0015"
down_revision = "20260723_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add composite index on reports table for list query optimization."""
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_reports_tenant_created_id
            ON reports (tenant_id, created_at DESC, report_id DESC)
            """
        )


def downgrade() -> None:
    """Remove the composite index."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_reports_tenant_created_id")

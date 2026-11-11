"""Add official X API feed metadata.

Revision ID: 044
Revises: 043
"""

import sqlalchemy as sa

from alembic import op

revision = "044"
down_revision = "043"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "feeds", sa.Column("source_type", sa.String(20), nullable=False, server_default="rss")
    )
    op.add_column("feeds", sa.Column("x_username", sa.String(100), nullable=True))
    op.add_column("feeds", sa.Column("x_user_id", sa.String(64), nullable=True))
    op.add_column("feeds", sa.Column("x_since_id", sa.String(64), nullable=True))


def downgrade():
    with op.batch_alter_table("feeds") as batch:
        batch.drop_column("x_since_id")
        batch.drop_column("x_user_id")
        batch.drop_column("x_username")
        batch.drop_column("source_type")

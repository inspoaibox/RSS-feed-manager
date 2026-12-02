"""Let one notification rule target several feeds, categories or keyword subscriptions.

Revision ID: 046
Revises: 045
"""

import sqlalchemy as sa
from alembic import op

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_rule_sources",
        sa.Column(
            "rule_id",
            sa.Integer(),
            sa.ForeignKey("notification_rules.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("source_id", sa.Integer(), primary_key=True),
    )
    op.execute(
        "INSERT INTO notification_rule_sources (rule_id, source_id) "
        "SELECT id, source_id FROM notification_rules"
    )
    with op.batch_alter_table("notification_rules") as batch:
        batch.drop_constraint("uq_notification_rule_name_source", type_="unique")
        batch.drop_column("source_id")


def downgrade():
    with op.batch_alter_table("notification_rules") as batch:
        batch.add_column(sa.Column("source_id", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE notification_rules SET source_id = ("
        "SELECT MIN(source_id) FROM notification_rule_sources s "
        "WHERE s.rule_id = notification_rules.id)"
    )
    # The old schema can neither hold keyword rules nor rules without a source.
    op.execute(
        "DELETE FROM notification_rules WHERE source_id IS NULL OR source_type = 'keyword'"
    )
    with op.batch_alter_table("notification_rules") as batch:
        batch.alter_column("source_id", existing_type=sa.Integer(), nullable=False)
        batch.create_unique_constraint(
            "uq_notification_rule_name_source", ["user_id", "name", "source_type", "source_id"]
        )
    op.drop_table("notification_rule_sources")

"""Verify single-source notification rules move into the rule-source table and back."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def load_migration():
    path = Path(__file__).parents[1] / "alembic/versions/046_notification_rule_sources.py"
    spec = importlib.util.spec_from_file_location("rule_sources_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_rule_sources_migration_preserves_existing_rules():
    migration = load_migration()
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "CREATE TABLE notification_rules (id INTEGER PRIMARY KEY, user_id INTEGER, "
                    "name VARCHAR(100), source_type VARCHAR(20), source_id INTEGER NOT NULL, "
                    "is_enabled BOOLEAN, CONSTRAINT uq_notification_rule_name_source "
                    "UNIQUE (user_id, name, source_type, source_id))"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO notification_rules VALUES "
                    "(1, 1, 'Feed rule', 'feed', 7, 1), (2, 1, 'Category rule', 'category', 3, 1)"
                )
            )
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                rows = connection.execute(
                    sa.text("SELECT rule_id, source_id FROM notification_rule_sources ORDER BY 1")
                ).all()
                assert rows == [(1, 7), (2, 3)]
                columns = {
                    column["name"]
                    for column in sa.inspect(connection).get_columns("notification_rules")
                }
                assert "source_id" not in columns

                connection.execute(
                    sa.text("INSERT INTO notification_rules VALUES (3, 1, 'Words', 'keyword', 1)")
                )
                connection.execute(
                    sa.text("INSERT INTO notification_rule_sources VALUES (1, 8), (3, 5)")
                )
                migration.downgrade()
                rows = connection.execute(
                    sa.text("SELECT id, source_id FROM notification_rules ORDER BY id")
                ).all()
                assert rows == [(1, 7), (2, 3)]
                assert "notification_rule_sources" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()

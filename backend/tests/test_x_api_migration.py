"""Verify X source metadata is added with safe RSS defaults."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_x_feed_migration_defaults_existing_feeds_to_rss():
    path = Path(__file__).parents[1] / "alembic/versions/044_add_x_api_feeds.py"
    spec = importlib.util.spec_from_file_location("x_feed_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE feeds (id INTEGER PRIMARY KEY, url TEXT)"))
            connection.execute(
                sa.text("INSERT INTO feeds (id,url) VALUES (1,'https://example.test/rss')")
            )
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                row = connection.execute(
                    sa.text("SELECT source_type,x_username,x_user_id,x_since_id FROM feeds")
                ).one()
                assert row == ("rss", None, None, None)
                migration.downgrade()
                assert "source_type" not in {
                    column["name"] for column in sa.inspect(connection).get_columns("feeds")
                }
    finally:
        engine.dispose()

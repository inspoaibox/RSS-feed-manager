"""Shared utilities for Celery task modules: DB sessions, Redis clients, and distributed locks."""

import os
from datetime import datetime, timedelta

from sqlalchemy import create_engine, delete, insert, literal, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import utc_now
from app.core.config import settings
from app.models.article import Article
from app.models.feed import Feed
from app.models.keyword_article_match import KeywordArticleMatch
from app.models.keyword_subscription import KeywordSubscription
from app.repositories.keyword_subscription_repository import (
    build_keyword_conditions,
    build_keyword_source_conditions,
)

# ---------------------------------------------------------------------------
# Environment-tunable constants
# ---------------------------------------------------------------------------
FEED_REFRESH_QUEUE_LOCK_TTL = int(os.environ.get("FEED_REFRESH_QUEUE_LOCK_TTL", "900"))
ARTICLE_TRANSLATION_QUEUE_LOCK_TTL = int(
    os.environ.get("ARTICLE_TRANSLATION_QUEUE_LOCK_TTL", "14400")
)
CUSTOM_RULE_EXECUTION_QUEUE_LOCK_TTL = int(
    os.environ.get("CUSTOM_RULE_EXECUTION_QUEUE_LOCK_TTL", "900")
)
ARTICLE_GUID_BATCH_SIZE = 1000

# ---------------------------------------------------------------------------
# Sync DB session
# ---------------------------------------------------------------------------
_sync_engine = None
_SyncSessionLocal = None


def get_sync_database_url() -> str:
    url = os.environ.get("DATABASE_URL", settings.DATABASE_URL)
    if "postgresql+asyncpg" in url:
        return url.replace("postgresql+asyncpg", "postgresql+psycopg2")
    elif "sqlite+aiosqlite" in url:
        return url.replace("sqlite+aiosqlite", "sqlite")
    return url


def get_sync_session():
    """Return a sync database session, initializing the engine on first call."""
    global _sync_engine, _SyncSessionLocal
    if _sync_engine is None:
        _sync_engine = create_engine(get_sync_database_url())
        _SyncSessionLocal = sessionmaker(bind=_sync_engine)
    return _SyncSessionLocal()


# ---------------------------------------------------------------------------
# Redis client
# ---------------------------------------------------------------------------


def get_redis_client():
    """Return a Redis client for distributed task locks."""
    import redis

    redis_url = os.environ.get("REDIS_URL", settings.REDIS_URL)
    return redis.from_url(redis_url, socket_connect_timeout=5, socket_timeout=5)


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------


def _iter_batches(values, batch_size: int = ARTICLE_GUID_BATCH_SIZE):
    batch = []
    for value in values:
        batch.append(value)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def _existing_article_guids(db: Session, feed_id: int, guids) -> set[str]:
    unique_guids = list(dict.fromkeys(guid for guid in guids if guid))
    if not unique_guids:
        return set()

    existing: set[str] = set()
    for guid_batch in _iter_batches(unique_guids):
        existing.update(
            db.execute(
                select(Article.guid).where(
                    Article.feed_id == feed_id,
                    Article.guid.in_(guid_batch),
                )
            )
            .scalars()
            .all()
        )
    return existing


def _sync_keyword_matches_for_articles_sync(
    db: Session,
    user_id: int,
    article_ids,
) -> None:
    unique_article_ids = list(dict.fromkeys(article_id for article_id in article_ids if article_id))
    if not unique_article_ids:
        return

    subscriptions = list(
        db.execute(
            select(KeywordSubscription)
            .where(KeywordSubscription.user_id == user_id)
            .order_by(KeywordSubscription.position, KeywordSubscription.created_at)
        )
        .scalars()
        .all()
    )
    subscription_ids = [subscription.id for subscription in subscriptions]
    if not subscription_ids:
        return

    db.execute(
        delete(KeywordArticleMatch).where(
            KeywordArticleMatch.article_id.in_(unique_article_ids),
            KeywordArticleMatch.keyword_subscription_id.in_(subscription_ids),
        )
    )

    for subscription in subscriptions:
        conditions = build_keyword_conditions(subscription)
        source_conditions = build_keyword_source_conditions(subscription)
        if not conditions:
            continue

        db.execute(
            insert(KeywordArticleMatch).from_select(
                ["keyword_subscription_id", "article_id"],
                select(literal(subscription.id), Article.id)
                .join(Feed, Article.feed_id == Feed.id)
                .where(
                    Feed.user_id == user_id,
                    Article.id.in_(unique_article_ids),
                    or_(*conditions),
                    *source_conditions,
                ),
            )
        )

    db.flush()


# ---------------------------------------------------------------------------
# Feed refresh distributed locks
# ---------------------------------------------------------------------------


def _feed_refresh_slot_key(feed_id: int) -> str:
    return f"refresh_feed_{feed_id}_queued_or_running"


def _redis_value_matches(value, expected: str) -> bool:
    if value is None:
        return False
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace") == expected
    return str(value) == expected


def _acquire_feed_refresh_slot(redis_client, feed_id: int, owner: str) -> bool:
    return bool(
        redis_client.set(
            _feed_refresh_slot_key(feed_id),
            owner,
            nx=True,
            ex=FEED_REFRESH_QUEUE_LOCK_TTL,
        )
    )


def _refresh_feed_slot_for_worker(redis_client, feed_id: int, owner: str) -> bool:
    key = _feed_refresh_slot_key(feed_id)
    current_owner = redis_client.get(key)
    if current_owner is None:
        return _acquire_feed_refresh_slot(redis_client, feed_id, owner)
    if _redis_value_matches(current_owner, owner):
        redis_client.expire(key, FEED_REFRESH_QUEUE_LOCK_TTL)
        return True
    return False


def _release_feed_refresh_slot(redis_client, feed_id: int, owner: str) -> None:
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    end
    return 0
    """
    try:
        redis_client.eval(script, 1, _feed_refresh_slot_key(feed_id), owner)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Custom rule execution distributed locks
# ---------------------------------------------------------------------------


def _custom_rule_execution_slot_key(rule_id: int) -> str:
    return f"execute_custom_rule_{rule_id}_queued_or_running"


def _acquire_custom_rule_execution_slot(redis_client, rule_id: int, owner: str) -> bool:
    return bool(
        redis_client.set(
            _custom_rule_execution_slot_key(rule_id),
            owner,
            nx=True,
            ex=CUSTOM_RULE_EXECUTION_QUEUE_LOCK_TTL,
        )
    )


def _refresh_custom_rule_slot_for_worker(redis_client, rule_id: int, owner: str) -> bool:
    key = _custom_rule_execution_slot_key(rule_id)
    current_owner = redis_client.get(key)
    if current_owner is None:
        return _acquire_custom_rule_execution_slot(redis_client, rule_id, owner)
    if _redis_value_matches(current_owner, owner):
        redis_client.expire(key, CUSTOM_RULE_EXECUTION_QUEUE_LOCK_TTL)
        return True
    return False


def _release_custom_rule_execution_slot(redis_client, rule_id: int, owner: str) -> None:
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    end
    return 0
    """
    try:
        redis_client.eval(script, 1, _custom_rule_execution_slot_key(rule_id), owner)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Article translation distributed locks
# ---------------------------------------------------------------------------


def _article_translation_slot_key(article_id: int) -> str:
    return f"translate_article_{article_id}_queued_or_running"


def _acquire_article_translation_slot(redis_client, article_id: int, owner: str) -> bool:
    return bool(
        redis_client.set(
            _article_translation_slot_key(article_id),
            owner,
            nx=True,
            ex=ARTICLE_TRANSLATION_QUEUE_LOCK_TTL,
        )
    )


def _release_article_translation_slot(redis_client, article_id: int, owner: str) -> None:
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    end
    return 0
    """
    try:
        redis_client.eval(script, 1, _article_translation_slot_key(article_id), owner)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Datetime helpers
# ---------------------------------------------------------------------------


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=None) if value.tzinfo else value


def _next_fetch_at(last_fetched_at: datetime | None, fetch_interval: int | None) -> datetime:
    last_fetched = _naive_utc(last_fetched_at)
    if last_fetched is None:
        return datetime.min
    return last_fetched + timedelta(seconds=fetch_interval or 0)


def _is_due_for_fetch(
    last_fetched_at: datetime | None, fetch_interval: int | None, now: datetime | None = None
) -> bool:
    return (now or utc_now()) >= _next_fetch_at(last_fetched_at, fetch_interval)


# ---------------------------------------------------------------------------
# Celery task / feed introspection helpers
# ---------------------------------------------------------------------------


def _current_task_queue(task) -> str | None:
    delivery_info = getattr(getattr(task, "request", None), "delivery_info", None) or {}
    return delivery_info.get("routing_key") or delivery_info.get("queue")


def _feed_uses_browser(feed: Feed) -> bool:
    if getattr(feed, "use_playwright", False):
        return True
    engine = (getattr(feed, "browser_engine", None) or "").strip().lower()
    return bool(engine and engine != "http")


def _feed_browser_engine_for_parse(feed: Feed) -> str | None:
    engine = (getattr(feed, "browser_engine", None) or "").strip().lower()
    if getattr(feed, "use_playwright", False) and (not engine or engine == "http"):
        return "playwright"
    return engine or None


def _rule_uses_browser(rule) -> bool:
    return bool(getattr(rule, "use_playwright", False))

"""Persist notifications in the same transaction as newly ingested articles."""

import functools
from collections import defaultdict
from urllib.parse import urlparse

from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session

from app.models.article import Article
from app.models.external_notification import (
    NotificationChannel,
    NotificationDelivery,
    NotificationRule,
    NotificationRuleChannel,
    NotificationRuleSource,
)
from app.models.feed import Feed
from app.models.keyword_subscription import KeywordSubscription
from app.repositories.keyword_subscription_repository import (
    build_keyword_conditions,
    build_keyword_source_conditions,
)
from app.services.ai_translation_service import extract_text_from_html

EXCERPT_CHARS = 500


def article_excerpt(article: Article, limit: int = EXCERPT_CHARS) -> str:
    for value in (article.content, article.summary, article.full_content):
        if not value or not value.strip():
            continue
        lines = (line.strip() for line in extract_text_from_html(value).splitlines())
        text = "\n".join(line for line in lines if line)
        if text:
            return text if len(text) <= limit else text[:limit].rstrip() + "…"
    return ""


def article_message(article: Article, feed: Feed) -> str:
    parts = ["📰 RSS 新文章", f"标题：{article.title[:500]}", f"来源：{feed.title}"]
    if article.published_at:
        timestamp = article.published_at.isoformat()
        if article.published_at.tzinfo is None:
            timestamp += "Z"
        parts.append(f"发布时间：{timestamp}")
    excerpt = article_excerpt(article)
    if excerpt:
        parts.append(f"内容：\n{excerpt}")
    if article.link and urlparse(article.link).scheme in {"http", "https"}:
        parts.append(f"原文：{article.link}")
    return "\n".join(parts)[:4000]


def _keyword_hits(
    db: Session, keyword_ids: set[int], user_ids: set[int], article_ids: list[int]
) -> dict[int, set[int]]:
    """Map each keyword subscription id to the given article ids it matches."""
    if not keyword_ids:
        return {}
    keywords = db.execute(
        select(KeywordSubscription).where(
            KeywordSubscription.id.in_(keyword_ids),
            KeywordSubscription.user_id.in_(user_ids),
        )
    ).scalars()
    hits: dict[int, set[int]] = {}
    for keyword in keywords:
        conditions = build_keyword_conditions(keyword)
        matched: set[int] = set()
        if conditions:
            source_conditions = build_keyword_source_conditions(keyword)
            for offset in range(0, len(article_ids), 500):
                matched.update(
                    db.execute(
                        select(Article.id)
                        .join(Feed, Article.feed_id == Feed.id)
                        .where(
                            Feed.user_id == keyword.user_id,
                            Article.id.in_(article_ids[offset : offset + 500]),
                            or_(*conditions),
                            *source_conditions,
                        )
                    ).scalars()
                )
        hits[keyword.id] = matched
    return hits


def enqueue_new_articles(db: Session, articles: list[Article]) -> int:
    if not articles:
        return 0
    feed_ids = {article.feed_id for article in articles}
    feeds = {
        feed.id: feed for feed in db.execute(select(Feed).where(Feed.id.in_(feed_ids))).scalars()
    }
    user_ids = {feed.user_id for feed in feeds.values()}
    routes = db.execute(
        select(NotificationRule, NotificationChannel)
        .join(NotificationRuleChannel, NotificationRuleChannel.rule_id == NotificationRule.id)
        .join(NotificationChannel, NotificationChannel.id == NotificationRuleChannel.channel_id)
        .where(
            NotificationRule.user_id.in_(user_ids),
            NotificationRule.is_enabled.is_(True),
            NotificationChannel.is_enabled.is_(True),
            NotificationChannel.user_id == NotificationRule.user_id,
        )
    ).all()
    if not routes:
        return 0
    rule_sources: dict[int, set[int]] = defaultdict(set)
    for rule_id, source_id in db.execute(
        select(NotificationRuleSource.rule_id, NotificationRuleSource.source_id).where(
            NotificationRuleSource.rule_id.in_({rule.id for rule, _ in routes})
        )
    ):
        rule_sources[rule_id].add(source_id)
    keyword_ids = set().union(
        *(rule_sources[rule.id] for rule, _ in routes if rule.source_type == "keyword")
    )
    keyword_hits = _keyword_hits(db, keyword_ids, user_ids, [article.id for article in articles])
    seen = set()
    for offset in range(0, len(articles), 500):
        ids = [article.id for article in articles[offset : offset + 500]]
        seen.update(
            db.execute(
                select(NotificationDelivery.channel_id, NotificationDelivery.article_id).where(
                    NotificationDelivery.article_id.in_(ids)
                )
            ).all()
        )
    count = 0
    for article in articles:
        feed = feeds.get(article.feed_id)
        if not feed:
            continue
        for rule, channel in routes:
            if rule.user_id != feed.user_id:
                continue
            sources = rule_sources[rule.id]
            if rule.source_type == "feed":
                matched = feed.id in sources
            elif rule.source_type == "category":
                matched = feed.category_id in sources
            else:
                matched = any(article.id in keyword_hits.get(kid, ()) for kid in sources)
            if not matched or (channel.id, article.id) in seen:
                continue
            seen.add((channel.id, article.id))
            db.add(
                NotificationDelivery(
                    user_id=feed.user_id,
                    channel_id=channel.id,
                    article_id=article.id,
                    channel_name=channel.name,
                    provider=channel.provider,
                    article_title=article.title,
                    message=article_message(article, feed),
                )
            )
            count += 1
    return count


def _remember_articles(db, _context, _instances):
    db.info["new_notification_articles"] = (
        []
        if db.info.get("suppress_external_notifications")
        else [item for item in db.new if isinstance(item, Article)]
    )


def _save_deliveries(db, _context):
    articles = db.info.pop("new_notification_articles", [])
    enqueue_new_articles(db, articles)


def install_outbox_hooks() -> None:
    if not event.contains(Session, "before_flush", _remember_articles):
        event.listen(Session, "before_flush", _remember_articles)
        event.listen(Session, "after_flush_postexec", _save_deliveries)


def suppress_import_notifications(operation):
    @functools.wraps(operation)
    async def wrapped(db, *args, **kwargs):
        previous = db.sync_session.info.get("suppress_external_notifications", False)
        db.sync_session.info["suppress_external_notifications"] = True
        try:
            return await operation(db, *args, **kwargs)
        finally:
            db.sync_session.info["suppress_external_notifications"] = previous

    return wrapped

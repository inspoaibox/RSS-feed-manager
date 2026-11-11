"""Article list and search filters must respect each user's read state."""

from datetime import timedelta

import pytest

from app.core.clock import utc_now
from app.models.article import Article, UserArticle
from app.models.feed import Feed
from app.models.user import User
from app.repositories.article_repository import ArticleRepository
from app.schemas.article import ArticleFilter, ArticleSearchRequest
from app.services.article_service import ArticleService


@pytest.mark.asyncio
async def test_article_list_and_search_filter_read_state(db_session):
    user = User(username="read-filter", email="read-filter@example.com", password_hash="unused")
    db_session.add(user)
    await db_session.flush()
    feed = Feed(user_id=user.id, url="https://read-filter.example/rss", title="Read filter")
    db_session.add(feed)
    await db_session.flush()
    articles = [
        Article(
            feed_id=feed.id,
            guid="unread",
            title="alpha unread",
            content="alpha",
            published_at=utc_now(),
        ),
        Article(
            feed_id=feed.id,
            guid="read",
            title="alpha read",
            content="alpha",
            published_at=utc_now(),
        ),
        Article(
            feed_id=feed.id,
            guid="other",
            title="beta unread",
            content="beta",
            published_at=utc_now(),
        ),
    ]
    db_session.add_all(articles)
    await db_session.flush()
    db_session.add(UserArticle(user_id=user.id, article_id=articles[1].id, is_read=True))
    await db_session.commit()

    repo = ArticleRepository(db_session)
    unread, unread_total = await repo.get_articles_paginated(
        user.id, is_read=False, page=1, page_size=50
    )
    read, read_total = await repo.get_articles_paginated(
        user.id, is_read=True, page=1, page_size=50
    )
    all_articles, all_total = await repo.get_articles_paginated(user.id, page=1, page_size=50)
    search_unread, search_unread_total = await repo.search(
        user.id, "alpha", is_read=False, page=1, page_size=50
    )
    search_read, search_read_total = await repo.search(
        user.id, "alpha", is_read=True, page=1, page_size=50
    )

    assert unread_total == 2
    assert {item["article"].guid for item in unread} == {"unread", "other"}
    assert read_total == 1
    assert {item["article"].guid for item in read} == {"read"}
    assert all_total == 3
    assert len(all_articles) == 3
    assert search_unread_total == 1
    assert {item["article"].guid for item in search_unread} == {"unread"}
    assert search_read_total == 1
    assert {item["article"].guid for item in search_read} == {"read"}


@pytest.mark.asyncio
@pytest.mark.parametrize("search", [False, True])
async def test_unread_pagination_compensates_for_retained_read_rows(db_session, search):
    user = User(username="retained-page", email="retained-page@example.com", password_hash="unused")
    db_session.add(user)
    await db_session.flush()
    feed = Feed(user_id=user.id, url="https://retained-page.example/rss", title="Retained page")
    db_session.add(feed)
    await db_session.flush()
    now = utc_now()
    articles = [
        Article(
            feed_id=feed.id,
            guid=f"article-{index}",
            title=f"alpha {index}",
            link=f"https://retained-page.example/{index}",
            published_at=now - timedelta(seconds=index),
        )
        for index in range(61)
    ]
    db_session.add_all(articles)
    await db_session.flush()
    service = ArticleService(db_session)

    async def get_page(page, offset=None):
        if search:
            return await service.search(
                user.id,
                ArticleSearchRequest(
                    query="alpha", is_read=False, page=page, page_size=30, offset=offset
                ),
            )
        return await service.get_articles(
            user.id, ArticleFilter(is_read=False, page=page, page_size=30, offset=offset)
        )

    first = await get_page(1)
    assert [item.id for item in first.items] == [article.id for article in articles[:30]]
    await service.mark_read(user.id, articles[0].id)

    second = await get_page(2, offset=29)
    assert [item.id for item in second.items] == [article.id for article in articles[30:60]]
    assert second.total == 60
    assert second.total_pages == 3
    last = await get_page(3, offset=59)
    assert [item.id for item in last.items] == [articles[60].id]
    assert last.total_pages == 3

    # Ordinary page-based API clients keep their previous behavior.
    ordinary_second = await get_page(2)
    assert [item.id for item in ordinary_second.items] == [
        article.id for article in articles[31:61]
    ]
    assert ordinary_second.total_pages == 2

"""Article list and search filters must respect each user's read state."""

import pytest

from app.core.clock import utc_now
from app.models.article import Article, UserArticle
from app.models.feed import Feed
from app.models.user import User
from app.repositories.article_repository import ArticleRepository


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

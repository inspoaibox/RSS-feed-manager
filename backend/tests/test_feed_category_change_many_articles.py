"""Changing a feed's category re-syncs keyword matches for every article in batches."""

import pytest
from sqlalchemy import func, insert, select

from app.core.security import create_access_token
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.keyword_article_match import KeywordArticleMatch
from app.models.keyword_subscription import KeywordSubscription
from app.models.user import User

ARTICLE_COUNT = 33_000


@pytest.mark.asyncio
async def test_category_change_on_feed_with_many_articles(client, db_session):
    user = User(username="many-articles", email="many@example.com", password_hash="unused")
    db_session.add(user)
    await db_session.flush()
    category = Category(user_id=user.id, name="New category")
    feed = Feed(user_id=user.id, url="https://many.example/rss", title="Busy feed")
    db_session.add_all([category, feed])
    await db_session.flush()
    db_session.add(KeywordSubscription(user_id=user.id, name="Hits", keyword="match"))
    user_id, feed_id, category_id = user.id, feed.id, category.id
    token = create_access_token({"sub": str(user_id), "token_version": user.token_version})
    await db_session.commit()
    await db_session.execute(
        insert(Article),
        [
            {
                "feed_id": feed_id,
                "guid": f"g{index}",
                "title": "match" if index % 1000 == 0 else "other",
            }
            for index in range(ARTICLE_COUNT)
        ],
    )
    await db_session.commit()

    response = await client.put(
        f"/api/v1/feeds/{feed_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"category_id": category_id},
    )

    assert response.status_code == 200, response.text
    assert response.json()["category_id"] == category_id
    matches = (await db_session.execute(select(func.count(KeywordArticleMatch.article_id)))).scalar()
    assert matches == ARTICLE_COUNT // 1000

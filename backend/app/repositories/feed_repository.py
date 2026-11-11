"""Feed repository for database operations."""

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.clock import utc_now
from app.models.article import Article, UserArticle
from app.models.feed import Feed


class FeedRepository:
    """Repository for Feed database operations."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        user_id: int,
        url: str,
        title: str,
        source_type: str = "rss",
        x_username: str | None = None,
        x_user_id: str | None = None,
        x_since_id: str | None = None,
        description: str | None = None,
        site_url: str | None = None,
        icon_url: str | None = None,
        category_id: int | None = None,
        fetch_interval: int = 3600,
        use_playwright: bool = False,
        browser_engine: str = "http",
        proxy_enabled: bool = False,
        proxy_url: str | None = None,
        proxy_mode: str = "none",
        proxy_pool_country: str | None = None,
        proxy_pool_protocol: str | None = None,
        auto_translate: bool = False,
        auto_summarize: bool = False,
        source_language: str | None = None,
        target_language: str | None = None,
        translate_method: str = "none",
        translate_title: bool = True,
        translate_content: bool = False,
    ) -> Feed:
        """Create a new feed."""
        # Get max position
        result = await self.session.execute(
            select(func.coalesce(func.max(Feed.position), -1)).where(Feed.user_id == user_id)
        )
        max_position = result.scalar()

        feed = Feed(
            user_id=user_id,
            url=url,
            title=title,
            source_type=source_type,
            x_username=x_username,
            x_user_id=x_user_id,
            x_since_id=x_since_id,
            description=description,
            site_url=site_url,
            icon_url=icon_url,
            category_id=category_id,
            fetch_interval=fetch_interval,
            use_playwright=use_playwright,
            browser_engine=browser_engine,
            proxy_enabled=proxy_enabled,
            proxy_url=proxy_url,
            proxy_mode=proxy_mode,
            proxy_pool_country=proxy_pool_country,
            proxy_pool_protocol=proxy_pool_protocol,
            auto_translate=auto_translate,
            auto_summarize=auto_summarize,
            source_language=source_language,
            target_language=target_language,
            translate_method=translate_method,
            translate_title=translate_title,
            translate_content=translate_content,
            position=max_position + 1,
        )
        self.session.add(feed)
        await self.session.flush()
        return feed

    async def get_by_id(self, feed_id: int, user_id: int) -> Feed | None:
        """Get feed by ID for a specific user."""
        result = await self.session.execute(
            select(Feed).where(Feed.id == feed_id, Feed.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_all_by_user(self, user_id: int) -> list[Feed]:
        """Get all feeds for a user."""
        result = await self.session.execute(
            select(Feed).where(Feed.user_id == user_id).order_by(Feed.position)
        )
        return list(result.scalars().all())

    async def get_by_category(self, user_id: int, category_id: int) -> list[Feed]:
        """Get feeds by category."""
        result = await self.session.execute(
            select(Feed)
            .where(Feed.user_id == user_id, Feed.category_id == category_id)
            .order_by(Feed.position)
        )
        return list(result.scalars().all())

    async def get_with_articles(self, feed_id: int, user_id: int) -> Feed | None:
        """Get feed with articles loaded."""
        result = await self.session.execute(
            select(Feed)
            .options(selectinload(Feed.articles))
            .where(Feed.id == feed_id, Feed.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_active_feeds(self) -> list[Feed]:
        """Get all active feeds for refresh."""
        result = await self.session.execute(select(Feed).where(Feed.is_active.is_(True)))
        return list(result.scalars().all())

    async def get_feeds_due_for_refresh(self) -> list[Feed]:
        """Get feeds that are due for refresh based on fetch_interval."""
        now = utc_now()
        result = await self.session.execute(
            select(Feed).where(
                Feed.is_active.is_(True),
                (Feed.last_fetched_at.is_(None))
                | (func.extract("epoch", now - Feed.last_fetched_at) >= Feed.fetch_interval),
            )
        )
        return list(result.scalars().all())

    async def update(self, feed: Feed, **kwargs) -> Feed:
        """Update feed fields."""
        nullable_fields = {
            "category_id",
            "source_language",
            "target_language",
            "proxy_url",
            "proxy_pool_country",
            "proxy_pool_protocol",
        }
        for key, value in kwargs.items():
            if hasattr(feed, key) and (value is not None or key in nullable_fields):
                setattr(feed, key, value)
        await self.session.flush()
        return feed

    async def update_fetch_status(
        self, feed: Feed, success: bool, error: str | None = None
    ) -> Feed:
        """Update feed fetch status."""
        feed.last_fetched_at = utc_now()
        if success:
            feed.last_error = None
            feed.error_count = 0
        else:
            feed.last_error = error
            feed.error_count += 1
        await self.session.flush()
        return feed

    async def delete(self, feed: Feed) -> None:
        """Delete a feed."""
        await self.session.delete(feed)
        await self.session.flush()

    async def exists_by_url(self, user_id: int, url: str, exclude_id: int | None = None) -> bool:
        """Check if feed URL exists for user."""
        query = select(Feed.id).where(Feed.user_id == user_id, Feed.url == url)
        if exclude_id:
            query = query.where(Feed.id != exclude_id)
        result = await self.session.execute(query.limit(1))
        return result.scalar_one_or_none() is not None

    async def count_by_user(self, user_id: int) -> int:
        """Count feeds for a user."""
        result = await self.session.execute(
            select(func.count(Feed.id)).where(Feed.user_id == user_id)
        )
        return result.scalar() or 0

    async def get_article_counts(self, user_id: int, feed_ids: list[int]) -> dict[int, dict]:
        """Get article counts and unread counts for feeds."""
        if not feed_ids:
            return {}

        counts_result = await self.session.execute(
            select(
                Article.feed_id,
                func.count(Article.id).label("article_count"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(UserArticle.is_read.is_(False), UserArticle.is_read.is_(None)),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("unread_count"),
            )
            .outerjoin(
                UserArticle,
                and_(UserArticle.article_id == Article.id, UserArticle.user_id == user_id),
            )
            .where(Article.feed_id.in_(feed_ids))
            .group_by(Article.feed_id)
        )
        counts = {
            row.feed_id: {
                "article_count": row.article_count or 0,
                "unread_count": row.unread_count or 0,
            }
            for row in counts_result.all()
        }

        result = {}
        for feed_id in feed_ids:
            result[feed_id] = {
                "article_count": counts.get(feed_id, {}).get("article_count", 0),
                "unread_count": counts.get(feed_id, {}).get("unread_count", 0),
            }
        return result

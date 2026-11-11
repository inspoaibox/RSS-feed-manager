"""Article service for business logic."""

import math

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utc_now
from app.models.article import Article
from app.repositories.article_repository import ArticleRepository
from app.repositories.feed_repository import FeedRepository
from app.repositories.keyword_subscription_repository import KeywordSubscriptionRepository
from app.schemas.article import (
    ArticleFilter,
    ArticleListResponse,
    ArticleResponse,
    ArticleSearchRequest,
)


class ArticleService:
    """Service for article operations."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = ArticleRepository(session)
        self.feed_repo = FeedRepository(session)
        self.keyword_repo = KeywordSubscriptionRepository(session)

    async def get_articles(self, user_id: int, filters: ArticleFilter) -> ArticleListResponse:
        """Get paginated articles with filters."""
        keyword = None
        if filters.keyword_id is not None:
            keyword = await self.keyword_repo.get_by_id(filters.keyword_id, user_id)
            if not keyword:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Keyword subscription not found"
                )
            await self.keyword_repo.ensure_article_matches(user_id, [keyword])

        articles_data, total = await self.repo.get_articles_paginated(
            user_id=user_id,
            feed_id=filters.feed_id,
            category_id=filters.category_id,
            keyword=keyword,
            is_read=filters.is_read,
            is_favorite=filters.is_favorite,
            sort_by=filters.sort_by,
            sort_order=filters.sort_order,
            date_from=filters.date_from,
            date_to=filters.date_to,
            page=filters.page,
            page_size=filters.page_size,
            offset=filters.offset,
        )

        items = [self._to_response(data) for data in articles_data]
        total_pages = math.ceil(total / filters.page_size) if total > 0 else 1
        if filters.offset is not None:
            total_pages = max(
                1,
                filters.page - 1 + math.ceil(max(0, total - filters.offset) / filters.page_size),
            )

        return ArticleListResponse(
            items=items,
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            total_pages=total_pages,
        )

    async def get_by_id(self, user_id: int, article_id: int) -> ArticleResponse:
        """Get article by ID and mark as read."""
        article = await self.repo.get_by_id(article_id)
        if not article:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")

        # Verify user owns the feed
        feed = await self.feed_repo.get_by_id(article.feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")

        # Mark as read
        await self.repo.mark_read(user_id, article_id)

        user_article = await self.repo.get_user_article(user_id, article_id)

        return ArticleResponse(
            id=article.id,
            feed_id=article.feed_id,
            feed_title=feed.title,
            title=article.title,
            link=article.link,
            content=article.content,
            full_content=article.full_content,
            summary=article.summary,
            translation=article.translation,
            translation_status=article.translation_status,
            translation_error=article.translation_error,
            translation_started_at=article.translation_started_at,
            translation_completed_at=article.translation_completed_at,
            author=article.author,
            published_at=article.published_at,
            is_read=user_article.is_read if user_article else True,
            is_favorite=user_article.is_favorite if user_article else False,
            read_at=user_article.read_at if user_article else None,
        )

    async def mark_read(self, user_id: int, article_id: int) -> None:
        """Mark article as read."""
        await self._verify_article_access(user_id, article_id)
        await self.repo.mark_read(user_id, article_id)

    async def mark_unread(self, user_id: int, article_id: int) -> None:
        """Mark article as unread."""
        await self._verify_article_access(user_id, article_id)
        await self.repo.mark_unread(user_id, article_id)

    async def toggle_favorite(self, user_id: int, article_id: int) -> bool:
        """Toggle article favorite status."""
        await self._verify_article_access(user_id, article_id)
        return await self.repo.toggle_favorite(user_id, article_id)

    async def mark_all_read(
        self,
        user_id: int,
        feed_id: int | None = None,
        category_id: int | None = None,
        keyword_id: int | None = None,
    ) -> int:
        """Mark all articles as read."""
        if feed_id:
            # Verify feed access
            feed = await self.feed_repo.get_by_id(feed_id, user_id)
            if not feed:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed not found")
            return await self.repo.mark_all_read_by_feed(user_id, feed_id)
        elif category_id:
            return await self.repo.mark_all_read_by_category(user_id, category_id)
        elif keyword_id:
            keyword = await self.keyword_repo.get_by_id(keyword_id, user_id)
            if not keyword:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Keyword subscription not found"
                )
            await self.keyword_repo.ensure_article_matches(user_id, [keyword])
            return await self.repo.mark_all_read_by_keyword(user_id, keyword)
        else:
            # Mark all user's articles as read
            feeds = await self.feed_repo.get_all_by_user(user_id)
            count = 0
            for feed in feeds:
                count += await self.repo.mark_all_read_by_feed(user_id, feed.id)
            return count

    async def search(self, user_id: int, request: ArticleSearchRequest) -> ArticleListResponse:
        """Search articles."""
        articles_data, total = await self.repo.search(
            user_id=user_id,
            query=request.query,
            feed_id=request.feed_id,
            category_id=request.category_id,
            is_read=request.is_read,
            page=request.page,
            page_size=request.page_size,
            offset=request.offset,
        )

        items = [self._to_response(data) for data in articles_data]
        total_pages = math.ceil(total / request.page_size) if total > 0 else 1
        if request.offset is not None:
            total_pages = max(
                1,
                request.page - 1 + math.ceil(max(0, total - request.offset) / request.page_size),
            )

        return ArticleListResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            total_pages=total_pages,
        )

    async def _verify_article_access(self, user_id: int, article_id: int) -> Article:
        """Verify user has access to article."""
        article = await self.repo.get_by_id(article_id)
        if not article:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")

        feed = await self.feed_repo.get_by_id(article.feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")

        return article

    def _to_response(self, data: dict) -> ArticleResponse:
        """Convert article data to response."""
        article = data["article"]
        return ArticleResponse(
            id=article.id,
            feed_id=article.feed_id,
            feed_title=data.get("feed_title"),
            title=article.title,
            link=article.link,
            content=article.content,
            full_content=article.full_content,
            summary=article.summary,
            translation=article.translation,
            translation_status=article.translation_status,
            translation_error=article.translation_error,
            translation_started_at=article.translation_started_at,
            translation_completed_at=article.translation_completed_at,
            author=article.author,
            published_at=article.published_at,
            is_read=data.get("is_read", False),
            is_favorite=data.get("is_favorite", False),
            read_at=data.get("read_at"),
        )

    def _extract_text_from_html(self, html_content: str) -> str:
        """Extract plain text from HTML content, preserving paragraph structure."""
        import re

        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html_content, "html.parser")

        # Remove script and style elements
        for tag in soup(["script", "style"]):
            tag.decompose()

        # Add newlines for block elements to preserve structure
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for tag in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"]):
            tag.insert_before("\n")
            tag.insert_after("\n")

        text = soup.get_text()
        # Clean up multiple newlines
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    async def translate_article(
        self,
        user_id: int,
        article_id: int,
        target_language: str,
        force_full: bool = False,
        retranslate: bool = False,
        retry_unknown: bool = False,
    ) -> dict:
        """Queue article title/content translation using the feed's configured provider.

        Args:
            user_id: User ID
            article_id: Article ID
            target_language: Target language code
            force_full: 为 True 时强制翻译标题和正文，忽略 Feed 的翻译范围配置
        """
        article = await self._verify_article_access(user_id, article_id)

        from sqlalchemy import select

        from app.models.article import Article
        from app.models.feed import Feed
        from app.services.translation_scope import (
            has_translatable_article_text,
            translation_satisfies_targets,
        )

        article = (
            await self.session.execute(
                select(Article)
                .where(Article.id == article_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        feed = (
            await self.session.execute(select(Feed).where(Feed.id == article.feed_id))
        ).scalar_one()
        translate_method = feed.translate_method

        # Check if translation is enabled
        if translate_method in {"none", "mc_translation"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="请先在订阅源设置中启用翻译"
            )

        if article.translation_status in {"queued", "translating"}:
            return {
                "message": "翻译任务已在队列中",
                "translation": article.translation,
                "translation_status": article.translation_status,
                "translation_error": article.translation_error,
                "method": translate_method,
            }

        if not retranslate and translation_satisfies_targets(
            article.translation,
            feed,
            article=article,
            target_language=target_language,
            force_full=force_full,
        ):
            article.translation_status = "completed"
            article.translation_error = None
            await self.session.commit()
            return {
                "message": "所选内容已翻译，无需重复发送",
                "translation": article.translation,
                "translation_status": "completed",
                "translation_error": None,
                "method": translate_method,
            }
        if not has_translatable_article_text(article, feed, force_full=force_full):
            raise HTTPException(status_code=400, detail="文章没有可翻译的可见文字")
        if translate_method == "ai":
            from app.repositories.ai_repository import AIModelRepository

            if not await AIModelRepository(self.session).get_default_model(user_id):
                raise HTTPException(status_code=400, detail="请先选择已启用渠道中的默认 AI 模型")
        if retranslate:
            article.translation_revision += 1
        elif retry_unknown:
            from sqlalchemy import update

            from app.models.ai_usage import AIUsage

            # Retain prior reservations: an uncertain request may already have been billed.
            await self.session.execute(
                update(AIUsage)
                .where(
                    AIUsage.user_id == user_id,
                    AIUsage.article_id == article.id,
                    AIUsage.status.in_(["pending", "unknown"]),
                )
                .values(cache_key=None, status="unknown")
            )
        revision = article.translation_revision

        article.translation_status = "queued"
        article.translation_error = None
        article.translation_started_at = None
        article.translation_completed_at = None
        await self.session.commit()

        from app.tasks.feed_tasks import dispatch_article_translation

        queued, error = dispatch_article_translation(
            article.id, target_language=target_language, force_full=force_full, revision=revision
        )
        if not queued and error != "duplicate":
            article.translation_status = "failed"
            article.translation_error = f"Translation queue dispatch failed: {error}"[:1000]
            article.translation_completed_at = utc_now()
            await self.session.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="翻译任务入队失败，请检查 Celery/Redis 状态",
            )

        return {
            "message": "翻译任务已加入队列",
            "translation": article.translation,
            "translation_status": article.translation_status,
            "translation_error": article.translation_error,
            "method": translate_method,
        }

    async def summarize_article(self, user_id: int, article_id: int) -> dict:
        """Summarize article using AI."""
        article = await self._verify_article_access(user_id, article_id)

        content = article.content or article.title
        if not content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Article has no content to summarize",
            )

        # Extract plain text from HTML
        content = self._extract_text_from_html(content)

        # Get default AI model
        from app.repositories.ai_repository import AIModelRepository, AIProviderRepository

        model_repo = AIModelRepository(self.session)
        provider_repo = AIProviderRepository(self.session)
        default_model = await model_repo.get_default_model(user_id)

        if not default_model:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="No default AI model configured"
            )

        provider = await provider_repo.get_by_id(default_model.provider_id, user_id)
        if not provider:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="AI provider not found"
            )

        # Get user's custom prompt
        from sqlalchemy import select

        from app.models.user import User

        result = await self.session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        custom_prompt = user.summarize_prompt if user and user.summarize_prompt else None

        from app.services.ai_client import AIClientError, create_ai_client

        try:
            client = create_ai_client(
                provider.type,
                provider.api_key,
                provider.base_url,
                default_model.model_id,
                token_limit_parameter=provider.token_limit_parameter,
            )
            summary = await client.summarize(content, custom_prompt)

            # Save summary
            article.summary = summary
            await self.keyword_repo.sync_article_matches(user_id, [article.id])
            await self.session.commit()

            return {"summary": summary}
        except AIClientError as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"AI summarization failed: {str(e)}",
            )

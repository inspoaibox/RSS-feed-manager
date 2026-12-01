"""Feed service for business logic."""

import json
import logging
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utc_now
from app.core.config import settings
from app.models.article import Article
from app.models.feed import Feed
from app.repositories.article_repository import ArticleRepository
from app.repositories.category_repository import CategoryRepository
from app.repositories.feed_repository import FeedRepository
from app.repositories.keyword_subscription_repository import KeywordSubscriptionRepository
from app.repositories.proxy_pool_repository import ProxyPoolRepository
from app.repositories.system_settings_repository import SystemSettingsRepository
from app.schemas.feed import FeedCreate, FeedReorder, FeedResponse, FeedUpdate, OPMLImportResult
from app.services.browser_fetch_settings import load_browser_fetch_settings
from app.services.translation_scope import has_translatable_article_text
from app.services.x_api_service import XApiClient, XApiError, normalize_x_username
from app.utils.feed_parser import (
    FeedParserError,
    ParsedFeed,
    is_browser_engine_enabled,
    is_browser_runtime_error,
    normalize_browser_engine,
    parse_feed,
)
from app.utils.opml import OPMLParseError, generate_opml, parse_opml

logger = logging.getLogger(__name__)

# 默认的同步间隔选项（秒）
DEFAULT_SYNC_INTERVALS = [300, 900, 1800, 3600, 7200, 14400, 43200, 86400]


class FeedService:
    """Service for feed operations."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = FeedRepository(session)
        self.category_repo = CategoryRepository(session)
        self.article_repo = ArticleRepository(session)
        self.keyword_repo = KeywordSubscriptionRepository(session)
        self.settings_repo = SystemSettingsRepository(session)
        self.proxy_repo = ProxyPoolRepository(session)

    async def _get_allowed_intervals(self) -> list[int]:
        """Get allowed sync intervals from system settings."""
        intervals_str = await self.settings_repo.get("sync_intervals")
        if intervals_str:
            try:
                data = json.loads(intervals_str)
                return [item["value"] for item in data]
            except (json.JSONDecodeError, TypeError, KeyError):
                pass
        return DEFAULT_SYNC_INTERVALS

    async def _validate_fetch_interval(self, interval: int) -> int:
        """Validate and adjust fetch interval to allowed values."""
        allowed = await self._get_allowed_intervals()
        if not allowed:
            return interval

        if interval in allowed:
            return interval

        # Find the closest allowed interval that is >= requested
        for allowed_interval in sorted(allowed):
            if allowed_interval >= interval:
                return allowed_interval

        # If requested is larger than all allowed, use the largest allowed
        return max(allowed)

    def _normalize_proxy_config(
        self,
        proxy_mode: str | None,
        proxy_enabled: bool | None,
        proxy_url: str | None,
        proxy_pool_country: str | None = None,
        proxy_pool_protocol: str | None = None,
    ) -> tuple[str, bool, str | None, str | None, str | None]:
        """Normalize and validate per-feed proxy settings."""
        mode = (proxy_mode or ("single" if proxy_enabled else "none")).strip().lower()
        if mode not in {"none", "single", "pool"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="代理模式无效",
            )

        normalized_url = proxy_url.strip() if proxy_url else None
        normalized_country = proxy_pool_country.strip().lower() if proxy_pool_country else None
        normalized_protocol = proxy_pool_protocol.strip().lower() if proxy_pool_protocol else None

        if normalized_protocol and normalized_protocol not in {
            "http",
            "https",
            "socks4",
            "socks5",
            "socks5h",
        }:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="代理池协议筛选无效",
            )

        if mode == "none":
            return "none", False, None, None, None

        if mode == "pool":
            return "pool", True, None, normalized_country, normalized_protocol

        if not normalized_url:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="使用单个代理时必须填写代理地址",
            )

        parsed = urlparse(normalized_url)
        if (
            parsed.scheme not in {"http", "https", "socks4", "socks5", "socks5h"}
            or not parsed.netloc
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="代理地址格式无效，请使用 http://host:port 或 socks5://host:port",
            )

        return "single", True, normalized_url, None, None

    def _placeholder_title(self, url: str) -> str:
        parsed = urlparse(url)
        return parsed.hostname or url

    def _validate_http_url(self, url: str, label: str = "URL") -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{label} 必须是有效的 http(s) 地址",
            )

    def _validate_x_api_source(self, source_type: str) -> None:
        if source_type == "x" and not settings.X_API_BEARER_TOKEN:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "服务器尚未配置 X_API_BEARER_TOKEN，请先在环境变量中配置官方 X API Bearer Token"
                ),
            )

    def _dispatch_feed_refresh(self, feed_id: int, *, browser: bool = False) -> None:
        from app.tasks.feed_tasks import refresh_single_feed

        queue_name = "browser" if browser else "feed"
        refresh_single_feed.apply_async(args=[feed_id], queue=queue_name)

    def _dispatch_custom_rule_execution(self, rule_id: int, *, browser: bool = False) -> None:
        from app.tasks.feed_tasks import execute_single_custom_rule

        queue_name = "browser" if browser else "feed"
        execute_single_custom_rule.apply_async(args=[rule_id], queue=queue_name)

    async def _parse_feed_with_proxy(
        self,
        user_id: int,
        url: str,
        browser_engine: str | None,
        proxy_mode: str,
        proxy_url: str | None,
        proxy_pool_country: str | None,
        proxy_pool_protocol: str | None,
        use_playwright: bool = False,
    ) -> ParsedFeed:
        """Parse a feed, rotating through proxy pool candidates when configured."""
        browser_settings = (
            await load_browser_fetch_settings(self.settings_repo)
            if is_browser_engine_enabled(browser_engine, use_playwright)
            else None
        )

        if proxy_mode == "pool":
            candidates = await self.proxy_repo.get_candidates(
                user_id,
                country=proxy_pool_country,
                protocol=proxy_pool_protocol,
            )
            if not candidates:
                raise FeedParserError("代理池没有可用代理")

            last_error = ""
            for proxy in candidates:
                try:
                    parsed = await parse_feed(
                        url,
                        use_playwright=use_playwright,
                        browser_engine=browser_engine,
                        proxy_url=proxy.proxy_url,
                        browser_settings=browser_settings,
                    )
                    await self.proxy_repo.record_success(proxy)
                    await self.session.commit()
                    return parsed
                except Exception as exc:
                    last_error = str(exc)
                    if is_browser_runtime_error(exc):
                        raise FeedParserError(f"浏览器运行环境异常，停止代理轮换: {last_error}")
                    await self.proxy_repo.record_failure(proxy, last_error)
                    await self.session.commit()

            raise FeedParserError(f"代理池全部失败: {last_error or '未知错误'}")

        return await parse_feed(
            url,
            use_playwright=use_playwright,
            browser_engine=browser_engine,
            proxy_url=proxy_url if proxy_mode == "single" else None,
            browser_settings=browser_settings,
        )

    async def create(self, user_id: int, data: FeedCreate) -> FeedResponse:
        """Create a new feed by parsing the URL."""
        if data.source_type == "x":
            self._validate_x_api_source("x")
            return await self._create_x_feed(user_id, data)

        # Check for duplicate URL
        if await self.repo.exists_by_url(user_id, data.url):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Feed with this URL already exists"
            )

        # Validate category if provided
        if data.category_id:
            category = await self.category_repo.get_by_id(data.category_id, user_id)
            if not category:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
                )

        if data.source_type == "whmcs":
            return await self._create_whmcs_monitor(user_id, data)

        browser_engine = data.resolved_browser_engine
        (
            proxy_mode,
            proxy_enabled,
            proxy_url,
            proxy_pool_country,
            proxy_pool_protocol,
        ) = self._normalize_proxy_config(
            data.proxy_mode,
            data.proxy_enabled,
            data.proxy_url,
            data.proxy_pool_country,
            data.proxy_pool_protocol,
        )

        browser_enabled = is_browser_engine_enabled(browser_engine)
        parsed: ParsedFeed | None = None

        if not browser_enabled:
            # Parse regular HTTP feeds immediately. Browser feeds are parsed by the browser worker
            # so the API/backend image does not need Playwright or CloakBrowser installed.
            try:
                parsed = await self._parse_feed_with_proxy(
                    user_id,
                    data.url,
                    browser_engine=browser_engine,
                    proxy_mode=proxy_mode,
                    proxy_url=proxy_url,
                    proxy_pool_country=proxy_pool_country,
                    proxy_pool_protocol=proxy_pool_protocol,
                )
            except FeedParserError as e:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))

        # Validate fetch interval
        validated_interval = await self._validate_fetch_interval(data.fetch_interval)

        # Create feed
        feed = await self.repo.create(
            user_id=user_id,
            url=data.url,
            source_type=data.source_type,
            title=parsed.title if parsed else self._placeholder_title(data.url),
            description=parsed.description if parsed else None,
            site_url=parsed.site_url if parsed else None,
            icon_url=parsed.icon_url if parsed else None,
            category_id=data.category_id,
            fetch_interval=validated_interval,
            use_playwright=browser_enabled,
            browser_engine=browser_engine,
            proxy_enabled=proxy_enabled,
            proxy_url=proxy_url,
            proxy_mode=proxy_mode,
            proxy_pool_country=proxy_pool_country,
            proxy_pool_protocol=proxy_pool_protocol,
            auto_translate=data.auto_translate,
            auto_summarize=data.auto_summarize,
            source_language=data.source_language,
            target_language=data.target_language,
            translate_method=data.translate_method,
            translate_title=data.translate_title,
            translate_content=data.translate_content,
        )

        if parsed:
            article_count = await self._save_articles(user_id, feed, parsed)
        else:
            await self.session.commit()
            await self.session.refresh(feed)
            self._dispatch_feed_refresh(feed.id, browser=True)
            article_count = 0

        return self._to_response(feed, article_count=article_count)

    async def _create_x_feed(self, user_id: int, data: FeedCreate) -> FeedResponse:
        """Create an official X API timeline subscription and fetch its first page."""
        if data.category_id:
            category = await self.category_repo.get_by_id(data.category_id, user_id)
            if not category:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
                )
        username = normalize_x_username(data.x_username or data.url)
        canonical_url = f"https://x.com/{username}"
        if await self.repo.exists_by_url(user_id, canonical_url):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该 X 用户已订阅")
        try:
            client = XApiClient()
            parsed, since_id, user = await client.fetch_timeline(username)
        except XApiError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        validated_interval = await self._validate_fetch_interval(data.fetch_interval)
        feed = await self.repo.create(
            user_id=user_id,
            url=canonical_url,
            title=parsed.title,
            description=parsed.description,
            site_url=parsed.site_url,
            icon_url=parsed.icon_url,
            source_type="x",
            x_username=username,
            x_user_id=str(user["id"]),
            x_since_id=since_id,
            category_id=data.category_id,
            fetch_interval=validated_interval,
            auto_translate=data.auto_translate,
            auto_summarize=data.auto_summarize,
            source_language=data.source_language,
            target_language=data.target_language,
            translate_method=data.translate_method,
            translate_title=data.translate_title,
            translate_content=data.translate_content,
        )
        article_count = await self._save_articles(user_id, feed, parsed)
        feed.last_fetched_at = utc_now()
        await self.session.commit()
        return self._to_response(feed, article_count=article_count)

    async def _create_whmcs_monitor(self, user_id: int, data: FeedCreate) -> FeedResponse:
        """Create a WHMCS availability monitor as a custom rule-backed feed."""
        from app.schemas.custom_rule import CustomRuleCreate
        from app.services.custom_rule_service import CustomRuleService

        self._validate_http_url(data.url, "WHMCS 产品页 URL")

        if data.resolved_browser_engine == "cloakbrowser":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="WHMCS 监控目前支持普通抓取或 Playwright，不支持 CloakBrowser",
            )

        validated_interval = await self._validate_fetch_interval(data.fetch_interval)
        rule_service = CustomRuleService(self.session)
        rule = await rule_service.create_rule(
            user_id,
            CustomRuleCreate(
                name=self._placeholder_title(data.url),
                target_url=data.url,
                rule_type="whmcs",
                list_selector="body",
                title_selector="title",
                link_selector="self",
                content_selector=None,
                date_selector=None,
                fetch_interval=validated_interval,
                use_playwright=data.resolved_browser_engine == "playwright",
                proxy_enabled=data.proxy_enabled,
                proxy_url=data.proxy_url,
                proxy_mode=data.proxy_mode,
                proxy_pool_country=data.proxy_pool_country,
                proxy_pool_protocol=data.proxy_pool_protocol,
                category_id=data.category_id,
                auto_translate=data.auto_translate,
                auto_summarize=data.auto_summarize,
                source_language=data.source_language,
                target_language=data.target_language,
                translate_method=data.translate_method,
                translate_title=data.translate_title,
                translate_content=data.translate_content,
                is_active=True,
            ),
        )

        feed = await self.repo.get_by_id(rule.feed_id, user_id) if rule.feed_id else None
        if not feed:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="WHMCS 监控订阅源创建失败",
            )

        if rule.use_playwright:
            self._dispatch_custom_rule_execution(rule.id, browser=True)
            return self._to_response(feed, article_count=0)

        try:
            articles = await rule_service.execute_rule(rule)
        except Exception as exc:
            now = utc_now()
            error_message = str(exc)[:500] or exc.__class__.__name__
            rule.last_fetched_at = rule.last_fetched_at or now
            rule.last_error = rule.last_error or error_message
            rule.error_count = rule.error_count or 1
            feed.last_fetched_at = feed.last_fetched_at or now
            feed.last_error = feed.last_error or error_message
            feed.error_count = feed.error_count or 1
            await self.session.commit()
            await self.session.refresh(feed)
            return self._to_response(feed, article_count=0)

        await self.session.refresh(feed)
        return self._to_response(feed, article_count=len(articles))

    async def get_all(self, user_id: int) -> list[FeedResponse]:
        """Get all feeds for a user."""
        feeds = await self.repo.get_all_by_user(user_id)

        # Get article counts for all feeds
        feed_ids = [f.id for f in feeds]
        counts = await self.repo.get_article_counts(user_id, feed_ids)

        return [
            self._to_response(
                f,
                article_count=counts.get(f.id, {}).get("article_count", 0),
                unread_count=counts.get(f.id, {}).get("unread_count", 0),
            )
            for f in feeds
        ]

    async def get_by_id(self, user_id: int, feed_id: int) -> FeedResponse:
        """Get a feed by ID."""
        feed = await self.repo.get_by_id(feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed not found")
        counts = await self.repo.get_article_counts(user_id, [feed_id])
        return self._to_response(
            feed,
            article_count=counts.get(feed_id, {}).get("article_count", 0),
            unread_count=counts.get(feed_id, {}).get("unread_count", 0),
        )

    async def update(self, user_id: int, feed_id: int, data: FeedUpdate) -> FeedResponse:
        """Update a feed."""
        feed = await self.repo.get_by_id(feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed not found")

        # Validate category if provided
        if data.category_id is not None:
            if data.category_id:
                category = await self.category_repo.get_by_id(data.category_id, user_id)
                if not category:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="Category not found"
                    )

        update_data = data.model_dump(exclude_unset=True)

        if "browser_engine" in update_data:
            update_data["browser_engine"] = normalize_browser_engine(update_data["browser_engine"])
            update_data["use_playwright"] = is_browser_engine_enabled(update_data["browser_engine"])
        elif "use_playwright" in update_data:
            update_data["browser_engine"] = normalize_browser_engine(
                None,
                update_data["use_playwright"],
            )

        if any(
            key in update_data
            for key in [
                "proxy_mode",
                "proxy_enabled",
                "proxy_url",
                "proxy_pool_country",
                "proxy_pool_protocol",
            ]
        ):
            (
                proxy_mode,
                proxy_enabled,
                proxy_url,
                proxy_pool_country,
                proxy_pool_protocol,
            ) = self._normalize_proxy_config(
                update_data.get("proxy_mode", getattr(feed, "proxy_mode", None)),
                update_data.get("proxy_enabled", feed.proxy_enabled),
                update_data.get("proxy_url", feed.proxy_url),
                update_data.get("proxy_pool_country", getattr(feed, "proxy_pool_country", None)),
                update_data.get("proxy_pool_protocol", getattr(feed, "proxy_pool_protocol", None)),
            )
            update_data["proxy_mode"] = proxy_mode
            update_data["proxy_enabled"] = proxy_enabled
            update_data["proxy_url"] = proxy_url
            update_data["proxy_pool_country"] = proxy_pool_country
            update_data["proxy_pool_protocol"] = proxy_pool_protocol

        # Validate fetch interval if provided
        if "fetch_interval" in update_data:
            update_data["fetch_interval"] = await self._validate_fetch_interval(
                update_data["fetch_interval"]
            )

        source_scope_changed = "category_id" in update_data
        feed = await self.repo.update(feed, **update_data)

        from sqlalchemy import select

        from app.models.custom_rule import CustomRule

        result = await self.session.execute(select(CustomRule).where(CustomRule.feed_id == feed_id))
        custom_rule = result.scalar_one_or_none()
        if custom_rule:
            for key in (
                "category_id",
                "fetch_interval",
                "is_active",
                "auto_translate",
                "auto_summarize",
                "source_language",
                "target_language",
                "translate_method",
                "translate_title",
                "translate_content",
                "proxy_enabled",
                "proxy_url",
                "proxy_mode",
                "proxy_pool_country",
                "proxy_pool_protocol",
            ):
                if key in update_data:
                    setattr(custom_rule, key, update_data[key])
            if "title" in update_data:
                custom_rule.name = update_data["title"]
            if "browser_engine" in update_data:
                custom_rule.use_playwright = update_data["browser_engine"] != "http"
            elif "use_playwright" in update_data:
                custom_rule.use_playwright = update_data["use_playwright"]
            await self.session.flush()

        if source_scope_changed:
            article_ids_result = await self.session.execute(
                select(Article.id).where(Article.feed_id == feed.id)
            )
            await self.keyword_repo.sync_article_matches(
                user_id,
                [row[0] for row in article_ids_result.all()],
            )

        counts = await self.repo.get_article_counts(user_id, [feed_id])
        return self._to_response(
            feed,
            article_count=counts.get(feed_id, {}).get("article_count", 0),
            unread_count=counts.get(feed_id, {}).get("unread_count", 0),
        )

    async def delete(self, user_id: int, feed_id: int) -> None:
        """Delete a feed."""
        feed = await self.repo.get_by_id(feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed not found")
        from sqlalchemy import select

        from app.models.custom_rule import CustomRule

        result = await self.session.execute(select(CustomRule).where(CustomRule.feed_id == feed_id))
        custom_rule = result.scalar_one_or_none()
        if custom_rule:
            await self.session.delete(custom_rule)
        await self.repo.delete(feed)

    async def refresh(self, user_id: int, feed_id: int) -> FeedResponse:
        """Manually refresh a feed."""
        from sqlalchemy import select

        from app.models.custom_rule import CustomRule

        feed = await self.repo.get_by_id(feed_id, user_id)
        if not feed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feed not found")

        # Check if this feed has an associated custom rule
        result = await self.session.execute(select(CustomRule).where(CustomRule.feed_id == feed_id))
        custom_rule = result.scalar_one_or_none()

        if custom_rule:
            # Use custom rule service to refresh
            if getattr(custom_rule, "use_playwright", False):
                self._dispatch_custom_rule_execution(custom_rule.id, browser=True)
            else:
                from app.services.custom_rule_service import CustomRuleService

                rule_service = CustomRuleService(self.session)
                try:
                    await rule_service.execute_rule(custom_rule)
                except Exception as e:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
                    )
        else:
            # Normal RSS feed refresh
            if getattr(feed, "source_type", "rss") == "x":
                try:
                    parsed, since_id, user = await XApiClient().fetch_timeline(
                        feed.x_username or feed.url,
                        user_id=feed.x_user_id,
                        since_id=feed.x_since_id,
                    )
                    feed.x_user_id = str(user["id"])
                    feed.x_since_id = since_id
                    await self._save_articles(user_id, feed, parsed)
                    feed.last_fetched_at = utc_now()
                    feed.last_error = None
                    feed.error_count = 0
                    await self.session.commit()
                except XApiError as exc:
                    await self.repo.update_fetch_status(feed, success=False, error=str(exc))
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
                    ) from exc
                counts = await self.repo.get_article_counts(user_id, [feed_id])
                return self._to_response(
                    feed,
                    article_count=counts.get(feed_id, {}).get("article_count", 0),
                    unread_count=counts.get(feed_id, {}).get("unread_count", 0),
                )
            if is_browser_engine_enabled(
                getattr(feed, "browser_engine", None),
                getattr(feed, "use_playwright", False),
            ):
                self._dispatch_feed_refresh(feed.id, browser=True)
                counts = await self.repo.get_article_counts(user_id, [feed_id])
                return self._to_response(
                    feed,
                    article_count=counts.get(feed_id, {}).get("article_count", 0),
                    unread_count=counts.get(feed_id, {}).get("unread_count", 0),
                )

            try:
                parsed = await self._parse_feed_with_proxy(
                    user_id,
                    feed.url,
                    use_playwright=feed.use_playwright,
                    browser_engine=getattr(feed, "browser_engine", None),
                    proxy_mode=getattr(
                        feed,
                        "proxy_mode",
                        "single" if feed.proxy_enabled else "none",
                    ),
                    proxy_url=feed.proxy_url,
                    proxy_pool_country=getattr(feed, "proxy_pool_country", None),
                    proxy_pool_protocol=getattr(feed, "proxy_pool_protocol", None),
                )
                await self.repo.update_fetch_status(feed, success=True)
                # Save new articles
                await self._save_articles(user_id, feed, parsed)
            except FeedParserError as e:
                await self.repo.update_fetch_status(feed, success=False, error=str(e))
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))

        counts = await self.repo.get_article_counts(user_id, [feed_id])
        return self._to_response(
            feed,
            article_count=counts.get(feed_id, {}).get("article_count", 0),
            unread_count=counts.get(feed_id, {}).get("unread_count", 0),
        )

    async def refresh_all(self, user_id: int, category_id: int | None = None) -> dict:
        """Refresh all feeds for a user, optionally filtered by category."""
        from sqlalchemy import select

        from app.models.custom_rule import CustomRule
        from app.services.custom_rule_service import CustomRuleService

        feeds = await self.repo.get_all_by_user(user_id)

        if category_id:
            feeds = [f for f in feeds if f.category_id == category_id]

        feed_ids = [feed.id for feed in feeds]
        custom_rules_by_feed_id: dict[int, CustomRule] = {}
        if feed_ids:
            rules_result = await self.session.execute(
                select(CustomRule).where(CustomRule.feed_id.in_(feed_ids))
            )
            custom_rules_by_feed_id = {
                rule.feed_id: rule
                for rule in rules_result.scalars().all()
                if rule.feed_id is not None
            }

        total = len(feeds)
        success = 0
        failed = 0
        new_articles = 0
        queued = 0
        rule_service = CustomRuleService(self.session)

        for feed in feeds:
            custom_rule = custom_rules_by_feed_id.get(feed.id)
            if custom_rule:
                if getattr(custom_rule, "use_playwright", False):
                    try:
                        self._dispatch_custom_rule_execution(custom_rule.id, browser=True)
                        queued += 1
                    except Exception:
                        failed += 1
                    continue

                try:
                    articles = await rule_service.execute_rule(custom_rule)
                    new_articles += len(articles)
                    success += 1
                except Exception:
                    failed += 1
                continue

            if getattr(feed, "source_type", "rss") == "x":
                try:
                    client = XApiClient()
                    parsed, since_id, user = await client.fetch_timeline(
                        feed.x_username or feed.url,
                        user_id=feed.x_user_id,
                        since_id=feed.x_since_id,
                    )
                    feed.x_user_id = str(user["id"])
                    feed.x_since_id = since_id
                    await self._save_articles(user_id, feed, parsed)
                    feed.last_fetched_at = utc_now()
                    feed.last_error = None
                    feed.error_count = 0
                    await self.session.commit()
                    success += 1
                except XApiError as exc:
                    await self.repo.update_fetch_status(feed, success=False, error=str(exc))
                    failed += 1
                continue

            if is_browser_engine_enabled(
                getattr(feed, "browser_engine", None),
                getattr(feed, "use_playwright", False),
            ):
                try:
                    self._dispatch_feed_refresh(feed.id, browser=True)
                    queued += 1
                except Exception:
                    failed += 1
                continue

            try:
                parsed = await self._parse_feed_with_proxy(
                    user_id,
                    feed.url,
                    use_playwright=feed.use_playwright,
                    browser_engine=getattr(feed, "browser_engine", None),
                    proxy_mode=getattr(
                        feed,
                        "proxy_mode",
                        "single" if feed.proxy_enabled else "none",
                    ),
                    proxy_url=feed.proxy_url,
                    proxy_pool_country=getattr(feed, "proxy_pool_country", None),
                    proxy_pool_protocol=getattr(feed, "proxy_pool_protocol", None),
                )
                await self.repo.update_fetch_status(feed, success=True)
                count = await self._save_articles(user_id, feed, parsed)
                new_articles += count
                success += 1
            except FeedParserError as e:
                await self.repo.update_fetch_status(feed, success=False, error=str(e))
                failed += 1
            except Exception:
                failed += 1

        return {
            "total": total,
            "success": success,
            "failed": failed,
            "queued": queued,
            "new_articles": new_articles,
        }

    async def import_opml(self, user_id: int, content: str) -> OPMLImportResult:
        """Import feeds from OPML content."""
        try:
            opml_feeds = parse_opml(content)
        except OPMLParseError as e:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))

        imported = 0
        skipped = 0
        errors = []

        # Cache categories
        category_cache: dict[str, int] = {}

        for opml_feed in opml_feeds:
            # Skip if URL already exists
            if await self.repo.exists_by_url(user_id, opml_feed.url):
                skipped += 1
                continue

            # Get or create category
            category_id = None
            if opml_feed.category:
                if opml_feed.category in category_cache:
                    category_id = category_cache[opml_feed.category]
                else:
                    # Check if category exists
                    categories = await self.category_repo.get_all_by_user(user_id)
                    existing = next((c for c in categories if c.name == opml_feed.category), None)
                    if existing:
                        category_id = existing.id
                    else:
                        # Create category
                        new_cat = await self.category_repo.create(user_id, opml_feed.category)
                        category_id = new_cat.id
                    category_cache[opml_feed.category] = category_id

            # Try to parse and add feed
            try:
                parsed = await parse_feed(opml_feed.url)
                await self.repo.create(
                    user_id=user_id,
                    url=opml_feed.url,
                    title=parsed.title or opml_feed.title,
                    description=parsed.description,
                    site_url=parsed.site_url or opml_feed.site_url,
                    icon_url=parsed.icon_url,
                    category_id=category_id,
                )
                imported += 1
            except FeedParserError as e:
                errors.append(f"{opml_feed.url}: {str(e)}")

        return OPMLImportResult(imported=imported, skipped=skipped, errors=errors)

    async def export_opml(self, user_id: int) -> str:
        """Export feeds to OPML format."""
        feeds = await self.repo.get_all_by_user(user_id)
        categories = await self.category_repo.get_all_by_user(user_id)

        # Build category name lookup
        cat_names = {c.id: c.name for c in categories}

        feed_data = []
        for feed in feeds:
            feed_data.append(
                {
                    "title": feed.title,
                    "url": feed.url,
                    "site_url": feed.site_url,
                    "category": cat_names.get(feed.category_id) if feed.category_id else None,
                }
            )

        return generate_opml(feed_data)

    async def _save_articles(self, user_id: int, feed: Feed, parsed: ParsedFeed) -> int:
        """Save articles from parsed feed. Returns count of new articles."""
        queued_translation_article_ids: list[int] = []
        existing_guids = await self.article_repo.get_existing_guids(
            feed.id,
            (article.guid for article in parsed.articles),
        )
        new_articles: list[Article] = []
        fetched_at = utc_now()

        for article in parsed.articles:
            if not article.guid or article.guid in existing_guids:
                continue

            saved_article = Article(
                feed_id=feed.id,
                guid=article.guid,
                title=article.title,
                link=article.link,
                content=article.content,
                author=article.author,
                published_at=article.published_at or fetched_at,
            )
            self.session.add(saved_article)
            new_articles.append(saved_article)
            existing_guids.add(article.guid)

        if new_articles:
            await self.session.flush()
            await self.keyword_repo.sync_article_matches(
                user_id,
                [article.id for article in new_articles],
            )

        for saved_article in new_articles:
            if await self._queue_article_translation(feed, saved_article):
                queued_translation_article_ids.append(saved_article.id)

        if queued_translation_article_ids:
            await self.session.commit()
            await self._dispatch_translation_tasks(queued_translation_article_ids)

        return len(new_articles)

    async def _queue_article_translation(self, feed: Feed, article) -> bool:
        """Mark a newly saved article for background translation."""
        translate_method = getattr(feed, "translate_method", None) or (
            "ai" if feed.auto_translate else "none"
        )
        if translate_method == "none" or not feed.target_language:
            return False

        if not has_translatable_article_text(article, feed):
            article.translation_status = "failed"
            article.translation_error = "Article has no content to translate"
            await self.session.flush()
            return False

        if article.translation_status in {"queued", "translating"}:
            return False

        article.translation_status = "queued"
        article.translation_error = None
        article.translation_started_at = None
        article.translation_completed_at = None
        await self.session.flush()
        return True

    async def _dispatch_translation_tasks(self, article_ids: list[int]) -> None:
        """Dispatch queued translation tasks after the article transaction is committed."""
        from sqlalchemy import select

        from app.models.article import Article
        from app.tasks.feed_tasks import dispatch_article_translation

        for article_id in article_ids:
            queued, error = dispatch_article_translation(article_id)
            if queued or error == "duplicate":
                continue

            result = await self.session.execute(select(Article).where(Article.id == article_id))
            article = result.scalar_one_or_none()
            if article:
                article.translation_status = "failed"
                article.translation_error = f"Translation queue dispatch failed: {error}"[:1000]
                await self.session.commit()
            logger.warning(
                "[FeedService] Translation dispatch failed for article %s: %s",
                article_id,
                error,
            )

    async def reorder(self, user_id: int, data: FeedReorder) -> list[FeedResponse]:
        """Reorder feeds by updating their positions."""
        # Update positions based on order in feed_ids
        for position, feed_id in enumerate(data.feed_ids):
            feed = await self.repo.get_by_id(feed_id, user_id)
            if feed:
                await self.repo.update(feed, position=position)

        return await self.get_all(user_id)

    def _to_response(
        self, feed: Feed, article_count: int = 0, unread_count: int = 0
    ) -> FeedResponse:
        """Convert feed model to response schema."""
        return FeedResponse(
            id=feed.id,
            url=feed.url,
            title=feed.title,
            description=feed.description,
            site_url=feed.site_url,
            icon_url=feed.icon_url,
            category_id=feed.category_id,
            source_type=getattr(feed, "source_type", "rss"),
            x_username=getattr(feed, "x_username", None),
            fetch_interval=feed.fetch_interval,
            last_fetched_at=feed.last_fetched_at,
            auto_translate=feed.auto_translate,
            auto_summarize=feed.auto_summarize,
            source_language=getattr(feed, "source_language", None),
            target_language=feed.target_language,
            translate_method=getattr(feed, "translate_method", "none"),
            translate_title=getattr(feed, "translate_title", True),
            translate_content=getattr(feed, "translate_content", False),
            is_active=feed.is_active,
            use_playwright=feed.use_playwright,
            browser_engine=getattr(
                feed,
                "browser_engine",
                "playwright" if feed.use_playwright else "http",
            ),
            proxy_enabled=getattr(feed, "proxy_enabled", False),
            proxy_url=getattr(feed, "proxy_url", None),
            proxy_mode=getattr(
                feed,
                "proxy_mode",
                "single" if getattr(feed, "proxy_enabled", False) else "none",
            ),
            proxy_pool_country=getattr(feed, "proxy_pool_country", None),
            proxy_pool_protocol=getattr(feed, "proxy_pool_protocol", None),
            position=feed.position,
            unread_count=unread_count,
            article_count=article_count,
        )

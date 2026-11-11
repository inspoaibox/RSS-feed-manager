"""Official X API adapter for public user timelines."""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.utils.feed_parser import FeedParserError, ParsedArticle, ParsedFeed

X_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


class XApiError(FeedParserError):
    """Raised when the official X API cannot provide a timeline."""

    pass


def normalize_x_username(value: str) -> str:
    raw = (value or "").strip()
    if raw.startswith("@"):  # Accept @name in the settings form.
        raw = raw[1:]
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        host = parsed.netloc.lower().split(":", 1)[0]
        if host not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
            raise XApiError("X 用户名或主页地址无效")
        raw = parsed.path.strip("/").split("/", 1)[0]
    raw = raw.strip().split("/", 1)[0].split("?", 1)[0]
    if not X_USERNAME_RE.fullmatch(raw):
        raise XApiError("X 用户名只能包含字母、数字和下划线，长度最多 15 个字符")
    return raw


class XApiClient:
    """Small async client for X API v2 user lookup and timelines."""

    def __init__(self, bearer_token: str | None = None, base_url: str | None = None):
        token = (bearer_token or settings.X_API_BEARER_TOKEN or "").strip()
        if not token:
            raise XApiError("未配置 X_API_BEARER_TOKEN，无法使用官方 X API")
        self.bearer_token = token
        self.base_url = (base_url or settings.X_API_BASE_URL).rstrip("/")

    async def _get(self, path: str, params: dict) -> dict:
        headers = {"Authorization": f"Bearer {self.bearer_token}"}
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
                response = await client.get(url, headers=headers, params=params)
            if response.status_code == 429:
                retry_after = response.headers.get("retry-after")
                suffix = f"，约 {retry_after} 秒后重试" if retry_after else ""
                raise XApiError(f"X API 请求频率受限{suffix}")
            if response.status_code in {401, 403}:
                raise XApiError("X API 凭据无效或没有读取用户时间线权限")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise XApiError("X API 返回格式无效")
            if data.get("errors"):
                detail = data["errors"][0].get("detail") or data["errors"][0].get("title")
                raise XApiError(f"X API 返回错误: {detail or '未知错误'}")
            return data
        except XApiError:
            raise
        except httpx.TimeoutException as exc:
            raise XApiError("X API 请求超时") from exc
        except httpx.RequestError as exc:
            raise XApiError(f"X API 网络请求失败: {exc}") from exc
        except ValueError as exc:
            raise XApiError("X API 未返回有效 JSON") from exc

    async def resolve_user(self, username: str) -> dict:
        username = normalize_x_username(username)
        data = await self._get(
            f"users/by/username/{username}",
            {"user.fields": "id,name,username,description,profile_image_url,public_metrics"},
        )
        user = data.get("data")
        if not isinstance(user, dict) or not user.get("id"):
            raise XApiError(f"找不到 X 用户 @{username}")
        return user

    async def fetch_timeline(
        self, username: str, *, user_id: str | None = None, since_id: str | None = None
    ) -> tuple[ParsedFeed, str | None, dict]:
        user = (
            await self.resolve_user(username)
            if not user_id
            else {"id": user_id, "username": username}
        )
        user_id = str(user["id"])
        params = {
            "max_results": settings.X_API_MAX_RESULTS,
            "tweet.fields": (
                "created_at,author_id,attachments,lang,entities,public_metrics,referenced_tweets"
            ),
            "expansions": "attachments.media_keys",
            "media.fields": "url,preview_image_url,type,alt_text",
        }
        excludes = []
        if not settings.X_API_INCLUDE_REPLIES:
            excludes.append("replies")
        excludes.append("retweets")
        params["exclude"] = ",".join(excludes)
        if since_id:
            params["since_id"] = since_id
        response = await self._get(f"users/{user_id}/tweets", params)
        media_by_key = {
            item.get("media_key"): item
            for item in response.get("includes", {}).get("media", [])
            if item.get("media_key")
        }
        articles: list[ParsedArticle] = []
        for post in response.get("data") or []:
            post_id = str(post.get("id") or "").strip()
            text = str(post.get("text") or "").strip()
            if not post_id or not text:
                continue
            link = f"https://x.com/{user.get('username', username)}/status/{post_id}"
            content = text
            media_keys = (post.get("attachments") or {}).get("media_keys", [])
            media_lines = []
            for media_key in media_keys:
                media = media_by_key.get(media_key, {})
                media_url = media.get("url") or media.get("preview_image_url")
                if media_url:
                    media_lines.append(
                        f'<p><a href="{media_url}">{media.get("type", "media")}</a></p>'
                    )
            if media_lines:
                content = f"<p>{text}</p>" + "".join(media_lines)
            published_at = None
            if post.get("created_at"):
                published_at = datetime.fromisoformat(post["created_at"].replace("Z", "+00:00"))
            articles.append(
                ParsedArticle(
                    guid=link,
                    title=text[:497] + "..." if len(text) > 500 else text,
                    link=link,
                    content=content,
                    author=f"@{user.get('username', username)}",
                    published_at=published_at,
                )
            )
        display_name = user.get("name")
        profile_username = user.get("username", username)
        profile_title = (
            f"{display_name} (@{profile_username})"
            if display_name and display_name != profile_username
            else f"@{profile_username}"
        )
        newest_id = max(
            (int(post["id"]) for post in response.get("data") or [] if post.get("id")),
            default=None,
        )
        return (
            ParsedFeed(
                title=profile_title,
                description=user.get("description"),
                site_url=f"https://x.com/{user.get('username', username)}",
                icon_url=user.get("profile_image_url"),
                articles=articles,
            ),
            str(newest_id) if newest_id is not None else None,
            user,
        )

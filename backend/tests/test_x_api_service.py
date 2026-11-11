"""Tests for the official X API adapter without network calls."""

import httpx
import pytest

from app.services.x_api_service import XApiClient, XApiError, normalize_x_username


def test_normalize_x_username_accepts_handle_and_profile_url():
    assert normalize_x_username("@thsottiaux") == "thsottiaux"
    assert normalize_x_username("https://x.com/thsottiaux") == "thsottiaux"
    assert normalize_x_username("https://twitter.com/thsottiaux/status/123") == "thsottiaux"


@pytest.mark.parametrize("value", ["", "bad name", "https://example.com/user", "a" * 16])
def test_normalize_x_username_rejects_invalid_input(value):
    with pytest.raises(XApiError):
        normalize_x_username(value)


class FakeClient:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def get(self, url, headers=None, params=None):
        return self.response


@pytest.mark.asyncio
async def test_fetch_timeline_maps_official_response_to_articles(monkeypatch):
    response = httpx.Response(
        200,
        json={
            "data": [
                {
                    "id": "123",
                    "text": "Hello from X",
                    "created_at": "2026-10-31T01:02:03.000Z",
                    "attachments": {"media_keys": ["3_1"]},
                }
            ],
            "includes": {
                "media": [{"media_key": "3_1", "type": "photo", "url": "https://img.example/x.jpg"}]
            },
            "meta": {"result_count": 1, "next_token": "NEXT"},
        },
        request=httpx.Request("GET", "https://api.x.com/2/users/1/tweets"),
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: FakeClient(response))
    parsed, since_id, user = await XApiClient("token").fetch_timeline("thsottiaux", user_id="1")
    assert since_id == "123"
    assert user["id"] == "1"
    assert parsed.title == "@thsottiaux"
    assert parsed.articles[0].guid == "https://x.com/thsottiaux/status/123"
    assert "Hello from X" in (parsed.articles[0].content or "")
    assert "img.example" in (parsed.articles[0].content or "")


@pytest.mark.asyncio
async def test_api_rate_limit_is_reported_without_retrying(monkeypatch):
    response = httpx.Response(
        429,
        headers={"retry-after": "60"},
        json={"title": "Too Many Requests"},
        request=httpx.Request("GET", "https://api.x.com/2/users/1"),
    )
    calls = []

    class RateLimitedClient(FakeClient):
        async def get(self, url, headers=None, params=None):
            calls.append(url)
            return self.response

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: RateLimitedClient(response))
    with pytest.raises(XApiError, match="60"):
        await XApiClient("token").resolve_user("thsottiaux")
    assert len(calls) == 1

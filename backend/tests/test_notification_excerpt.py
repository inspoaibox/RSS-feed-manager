"""Article notifications include a plain-text preview of the article body."""

from datetime import UTC, datetime

from app.models.article import Article
from app.models.feed import Feed
from app.services.notification_outbox import EXCERPT_CHARS, article_message
from app.services.notification_sender import build_provider_request

FEED = Feed(title="NodeSeek")


def message_for(**fields) -> str:
    article = Article(
        title="剩余价值出 hostdzire",
        link="https://www.nodeseek.com/post-1",
        published_at=datetime(2026, 12, 2, 3, 16, 24, tzinfo=UTC),
        **fields,
    )
    return article_message(article, FEED)


def test_message_includes_plain_text_excerpt_before_link():
    message = message_for(
        content="<p>配置：<b>2核</b> 4G</p><script>alert(1)</script>\n\n<p>价格 85.31 欧三年</p>"
    )
    assert "内容：\n配置：2核 4G\n价格 85.31 欧三年\n原文：https://www.nodeseek.com/post-1" in message
    assert "<" not in message and "alert" not in message


def test_long_excerpt_is_cut_to_limit_with_ellipsis():
    message = message_for(content="字" * (EXCERPT_CHARS + 50))
    excerpt = message.split("内容：\n", 1)[1].split("\n原文：", 1)[0]
    assert excerpt == "字" * EXCERPT_CHARS + "…"


def test_excerpt_falls_back_to_summary_and_is_omitted_when_empty():
    assert "内容：\n摘要文字" in message_for(content="  ", summary="摘要文字")
    assert "内容：" not in message_for(content=None, summary=None, full_content=None)


def test_wecom_keeps_link_when_excerpt_is_long():
    message = message_for(content="很长的内容" * EXCERPT_CHARS)
    _, payload = build_provider_request(
        "wecom", {"webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k"}, message
    )
    text = payload["text"]["content"]
    assert len(text.encode()) <= 2048
    assert text.endswith("原文：https://www.nodeseek.com/post-1")

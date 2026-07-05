from datetime import datetime, timezone

from info_collector.collectors.x_api import (
    _cap_results,
    _matched_keywords,
    _media_for_tweet,
    _parse_mcp_response,
    _popularity_score,
    _x_time,
)
from info_collector.types import CollectedItem


def test_matched_keywords_uses_ascii_boundaries():
    assert _matched_keywords("AI agents are useful", ["ai", "agent"]) == ["ai"]
    assert _matched_keywords("He said hello", ["ai"]) == []


def test_matched_keywords_supports_chinese_terms():
    assert _matched_keywords("这个大模型的推理能力变强了", ["大模型", "推理"]) == ["大模型", "推理"]


def test_popularity_score_weights_reposts_and_quotes():
    score = _popularity_score(
        {
            "like_count": 10,
            "retweet_count": 4,
            "quote_count": 3,
            "reply_count": 2,
        }
    )

    assert score == 29


def test_popularity_score_accepts_mcp_repost_count():
    score = _popularity_score(
        {
            "like_count": 10,
            "repost_count": 4,
            "quote_count": 3,
            "reply_count": 2,
        }
    )

    assert score == 29


def test_parse_mcp_response_reads_sse_data():
    payload = _parse_mcp_response(
        'event: message\n'
        'data: {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{}"}]}}\n\n'
    )

    assert payload["result"]["content"][0]["text"] == "{}"


def test_parse_mcp_response_uses_last_valid_sse_event():
    payload = _parse_mcp_response(
        'event: ping\n'
        'data: not-json\n\n'
        'event: message\n'
        'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
    )

    assert payload["result"]["ok"] is True


def test_x_time_uses_utc_without_microseconds():
    value = datetime(2026, 6, 14, 9, 1, 2, 123456, tzinfo=timezone.utc)

    assert _x_time(value) == "2026-06-14T09:01:02Z"


def test_cap_results_limits_each_account_after_sorting():
    items = [
        CollectedItem(
            source_id="x_ai",
            kind="x_timeline",
            category="ai",
            title=f"item {index}",
            content="AI",
            author=author,
            raw={"collector": {"popularity_score": score}},
        )
        for index, (author, score) in enumerate(
            [
                ("@a", 100),
                ("@a", 90),
                ("@a", 80),
                ("@b", 70),
            ]
        )
    ]

    capped = _cap_results(items, top_results=4, per_account_limit=2)

    assert [item.author for item in capped] == ["@a", "@a", "@b"]


def test_media_for_tweet_uses_photo_url_and_video_preview():
    media = _media_for_tweet(
        {"attachments": {"media_keys": ["a", "b", "missing"]}},
        {
            "a": {"media_key": "a", "type": "photo", "url": "https://example.com/a.jpg"},
            "b": {"media_key": "b", "type": "video", "preview_image_url": "https://example.com/b.jpg"},
        },
    )

    assert [item["url"] for item in media] == ["https://example.com/a.jpg", "https://example.com/b.jpg"]

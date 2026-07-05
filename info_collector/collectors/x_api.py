from __future__ import annotations

import os
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..config import SourceConfig
from ..layers import has_learning_value, learning_value_score
from ..types import CollectedItem
from .common import compact_text, parse_datetime


X_MCP_ENDPOINT = "https://api.x.com/mcp"
X_MCP_PROTOCOL_VERSION = "2025-06-18"

DEFAULT_AI_KEYWORDS = [
    "ai",
    "artificial intelligence",
    "agi",
    "llm",
    "llms",
    "gpt",
    "chatgpt",
    "claude",
    "gemini",
    "grok",
    "openai",
    "anthropic",
    "deepmind",
    "model",
    "models",
    "agent",
    "agents",
    "reasoning",
    "inference",
    "training",
    "fine-tuning",
    "finetune",
    "rlhf",
    "transformer",
    "multimodal",
    "vision",
    "diffusion",
    "robotics",
    "gpu",
    "nvidia",
    "cuda",
    "benchmark",
    "eval",
    "paper",
    "arxiv",
    "token",
    "context",
    "prompt",
    "embedding",
    "rag",
    "mcp",
    "sora",
    "midjourney",
    "stable diffusion",
    "comfyui",
    "人工智能",
    "大模型",
    "智能体",
    "推理",
    "训练",
    "微调",
    "多模态",
    "算力",
    "提示词",
    "论文",
    "机器人",
    "具身",
    "开源",
    "闭源",
    "上下文",
    "向量",
    "编程",
    "代码",
]


class XCollectorError(RuntimeError):
    pass


async def collect_x_timeline(source: SourceConfig) -> list[CollectedItem]:
    token_env = str(source.options.get("bearer_token_env") or "X_BEARER_TOKEN")
    token = os.environ.get(token_env)
    if not token:
        raise XCollectorError(f"{token_env} is not set")

    accounts = source.options.get("accounts") or []
    if isinstance(accounts, str):
        accounts = [item.strip() for item in accounts.split(",") if item.strip()]
    if not accounts:
        raise XCollectorError(f"X source {source.id} has no accounts")

    max_results = max(5, min(int(source.options.get("max_results", 50)), 100))
    top_results = max(1, int(source.options.get("top_results", 40)))
    per_account_limit = max(0, int(source.options.get("per_account_limit", 0) or 0))
    lookback_hours = max(1, int(source.options.get("lookback_hours", 24)))
    start_time = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    keywords = _parse_keywords(source.options.get("keywords"))
    require_keywords = _as_bool(source.options.get("require_keywords", True))
    min_popularity_score = float(source.options.get("min_popularity_score", 0) or 0)
    exclude_low_learning_value = _as_bool(source.options.get("exclude_low_learning_value", True))
    min_learning_value = int(source.options.get("min_learning_value", 1) or 0)
    min_like_count = source.options.get("min_like_count")
    if min_like_count is not None:
        min_like_count = int(min_like_count)

    exclude: list[str] = []
    if _as_bool(source.options.get("exclude_replies", True)):
        exclude.append("replies")
    if _as_bool(source.options.get("exclude_retweets", True)):
        exclude.append("retweets")

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": X_MCP_PROTOCOL_VERSION,
    }
    items: list[CollectedItem] = []
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=30, headers=headers) as client:
        users_by_username = await _get_users(client, [str(account).lstrip("@") for account in accounts])
        for username in accounts:
            clean_username = str(username).lstrip("@")
            user = users_by_username.get(clean_username.lower())
            if not user:
                errors.append(f"@{clean_username}: not found")
                continue
            try:
                tweets = await _get_tweets(client, user["id"], max_results, exclude, start_time)
            except httpx.HTTPStatusError as exc:
                errors.append(f"@{clean_username}: HTTP {exc.response.status_code}")
                continue
            except XCollectorError as exc:
                errors.append(f"@{clean_username}: {exc}")
                continue
            includes = tweets.get("includes", {})
            users_by_id = {item["id"]: item for item in includes.get("users", [])}
            media_by_key = {item["media_key"]: item for item in includes.get("media", [])}
            for tweet in tweets.get("data", []) or []:
                text = compact_text(tweet.get("text", ""))
                matched_keywords = _matched_keywords(text, keywords)
                if require_keywords and not matched_keywords:
                    continue
                author = users_by_id.get(tweet.get("author_id"), user)
                metrics = tweet.get("public_metrics", {}) or {}
                popularity_score = _popularity_score(metrics)
                if min_like_count is not None and int(metrics.get("like_count") or 0) < min_like_count:
                    continue
                if popularity_score < min_popularity_score:
                    continue
                item_url = f"https://x.com/{author.get('username', clean_username)}/status/{tweet['id']}"
                raw = {
                    **tweet,
                    "media": _media_for_tweet(tweet, media_by_key),
                    "collector": {
                        "lookback_hours": lookback_hours,
                        "matched_keywords": matched_keywords,
                        "popularity_score": popularity_score,
                    },
                }
                item = CollectedItem(
                    source_id=source.id,
                    kind=source.kind,
                    category=source.category,
                    title=_tweet_title(tweet.get("text", ""), author.get("username", clean_username)),
                    content=text,
                    url=item_url,
                    author=f"@{author.get('username', clean_username)}",
                    external_id=str(tweet["id"]),
                    published_at=parse_datetime(tweet.get("created_at")) or datetime.now(timezone.utc),
                    raw=raw,
                    tags=_tags(matched_keywords),
                    importance=_importance(metrics),
                )
                item_data = _item_dict(item)
                raw["collector"]["learning_value_score"] = learning_value_score(item_data)
                if exclude_low_learning_value and not has_learning_value(item_data, min_score=min_learning_value):
                    continue
                items.append(item)
    if not items and len(errors) == len(accounts):
        raise XCollectorError(f"All X accounts failed: {'; '.join(errors[:5])}")
    items.sort(key=_sort_key, reverse=True)
    return _cap_results(items, top_results=top_results, per_account_limit=per_account_limit)


async def _call_x_mcp_tool(client: httpx.AsyncClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    last_error: XCollectorError | None = None
    for attempt in range(2):
        response = await client.post(
            X_MCP_ENDPOINT,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        response.raise_for_status()
        try:
            return _decode_x_mcp_tool_response(name, response.text)
        except XCollectorError as exc:
            last_error = exc
            if attempt == 0 and "invalid JSON" in str(exc):
                continue
            raise
    raise last_error or XCollectorError(f"X MCP tool {name} failed")


def _decode_x_mcp_tool_response(name: str, response_text: str) -> dict[str, Any]:
    payload = _parse_mcp_response(response_text)
    result = payload.get("result") or {}
    content = result.get("content") or []
    text = ""
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text") or "")
            break
    if not text:
        raise XCollectorError(f"X MCP tool {name} returned no text content")
    try:
        tool_payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise XCollectorError(f"X MCP tool {name} returned invalid JSON: {exc}") from exc
    if result.get("isError"):
        detail = tool_payload.get("detail") or tool_payload.get("title") or tool_payload
        raise XCollectorError(str(detail))
    return tool_payload


def _parse_mcp_response(text: str) -> dict[str, Any]:
    stripped = text.strip()
    events = _mcp_data_events(stripped)
    if not events and stripped.startswith("{"):
        events = [stripped]
    if not events:
        raise XCollectorError("X MCP response did not include JSON-RPC data")
    for event in reversed(events):
        try:
            return json.loads(event)
        except json.JSONDecodeError:
            continue
    raise XCollectorError("X MCP response included invalid JSON-RPC data")


def _mcp_data_events(text: str) -> list[str]:
    events: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if not line:
            if current:
                events.append("\n".join(current))
                current = []
            continue
        if line.startswith("data:"):
            current.append(line.removeprefix("data:").strip())
    if current:
        events.append("\n".join(current))
    return events


async def _get_users(client: httpx.AsyncClient, usernames: list[str]) -> dict[str, dict[str, Any]]:
    payload = await _call_x_mcp_tool(
        client,
        "get_users_by_usernames",
        {
            "usernames": ",".join(usernames),
            "user.fields": "username,name,verified,verified_type,public_metrics",
        },
    )
    users = payload.get("data") or []
    if not users:
        raise XCollectorError(f"Could not resolve X users: {payload}")
    return {str(user["username"]).lower(): user for user in users}


async def _get_tweets(
    client: httpx.AsyncClient,
    user_id: str,
    max_results: int,
    exclude: list[str],
    start_time: datetime,
) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "id": user_id,
        "max_results": max_results,
        "post.fields": "created_at,public_metrics,entities,conversation_id,referenced_tweets,author_id,attachments",
        "expansions": "author_id,attachments.media_keys",
        "media.fields": "type,url,preview_image_url,alt_text,width,height",
        "user.fields": "username,name,verified",
        "start_time": _x_time(start_time),
    }
    if exclude:
        arguments["exclude"] = ",".join(exclude)
    return await _call_x_mcp_tool(client, "get_users_posts", arguments)


def _tweet_title(text: str, username: str) -> str:
    first_line = " ".join((text or "").split())
    if len(first_line) > 96:
        first_line = first_line[:93].rstrip() + "..."
    return first_line or f"Post by @{username}"


def _importance(metrics: dict[str, Any]) -> float:
    score = min(1.0, _popularity_score(metrics) / 5000)
    return 0.45 + score * 0.5


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _parse_keywords(value: Any) -> list[str]:
    if value is None:
        return DEFAULT_AI_KEYWORDS
    if isinstance(value, str):
        pieces = re.split(r"[,;\n]", value)
    else:
        pieces = [str(item) for item in value]
    keywords = [piece.strip() for piece in pieces if piece.strip()]
    return keywords or DEFAULT_AI_KEYWORDS


def _matched_keywords(text: str, keywords: list[str]) -> list[str]:
    lowered = text.lower()
    matched: list[str] = []
    for keyword in keywords:
        candidate = keyword.strip()
        if not candidate:
            continue
        if _keyword_in_text(lowered, candidate.lower()):
            matched.append(candidate)
    return matched


def _keyword_in_text(lowered_text: str, lowered_keyword: str) -> bool:
    if lowered_keyword.isascii():
        pattern = rf"(?<![a-z0-9_]){re.escape(lowered_keyword)}(?![a-z0-9_])"
        return re.search(pattern, lowered_text) is not None
    return lowered_keyword in lowered_text


def _popularity_score(metrics: dict[str, Any]) -> int:
    likes = int(metrics.get("like_count") or 0)
    reposts = int(metrics.get("retweet_count") or metrics.get("repost_count") or 0)
    replies = int(metrics.get("reply_count") or 0)
    quotes = int(metrics.get("quote_count") or 0)
    return likes + reposts * 2 + quotes * 3 + replies


def _sort_key(item: CollectedItem) -> tuple[float, datetime]:
    collector = item.raw.get("collector") or {}
    published_at = item.published_at or datetime.min.replace(tzinfo=timezone.utc)
    return float(collector.get("popularity_score") or 0), published_at


def _cap_results(
    items: list[CollectedItem],
    *,
    top_results: int,
    per_account_limit: int,
) -> list[CollectedItem]:
    if per_account_limit <= 0:
        return items[:top_results]
    counts: dict[str, int] = {}
    capped: list[CollectedItem] = []
    for item in items:
        account = item.author or ""
        if counts.get(account, 0) >= per_account_limit:
            continue
        counts[account] = counts.get(account, 0) + 1
        capped.append(item)
        if len(capped) >= top_results:
            break
    return capped


def _item_dict(item: CollectedItem) -> dict[str, Any]:
    return {
        "source_id": item.source_id,
        "kind": item.kind,
        "category": item.category,
        "title": item.title,
        "content": item.content,
        "author": item.author,
        "url": item.url,
        "tags": item.tags,
        "importance": item.importance,
        "raw": item.raw,
    }


def _media_for_tweet(tweet: dict[str, Any], media_by_key: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    keys = ((tweet.get("attachments") or {}).get("media_keys") or [])
    media: list[dict[str, Any]] = []
    for key in keys:
        item = media_by_key.get(str(key))
        if not item:
            continue
        media_url = item.get("url") or item.get("preview_image_url")
        if not media_url:
            continue
        media.append(
            {
                "type": item.get("type"),
                "url": media_url,
                "preview_image_url": item.get("preview_image_url"),
                "alt_text": item.get("alt_text"),
                "width": item.get("width"),
                "height": item.get("height"),
            }
        )
    return media


def _tags(matched_keywords: list[str]) -> list[str]:
    seen: set[str] = set()
    tags: list[str] = []
    for tag in ["x", "twitter", "ai", *matched_keywords[:5]]:
        normalized = tag.strip().lower()
        if normalized and normalized not in seen:
            seen.add(normalized)
            tags.append(normalized)
    return tags


def _x_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")

from __future__ import annotations

import feedparser
import httpx

from ..config import SourceConfig
from ..types import CollectedItem
from .common import compact_text, html_to_text, parse_datetime


async def collect_rss(source: SourceConfig) -> list[CollectedItem]:
    feed_url = str(source.options.get("url") or source.options.get("feed_url") or "")
    if not feed_url:
        raise ValueError(f"RSS source {source.id} is missing url")

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        response = await client.get(feed_url)
        response.raise_for_status()

    parsed = feedparser.parse(response.text)
    items: list[CollectedItem] = []
    limit = int(source.options.get("limit", 30))
    for entry in parsed.entries[:limit]:
        title = str(entry.get("title") or "Untitled")
        url = str(entry.get("link") or "")
        summary = entry.get("summary") or entry.get("description") or ""
        content = html_to_text(summary) or title
        author = entry.get("author") or parsed.feed.get("title") or source.name
        published = parse_datetime(entry.get("published") or entry.get("updated"))
        tags = ["rss"]
        for tag in entry.get("tags", []) or []:
            term = tag.get("term") if isinstance(tag, dict) else None
            if term:
                tags.append(str(term))
        items.append(
            CollectedItem(
                source_id=source.id,
                kind=source.kind,
                category=source.category,
                title=title,
                content=compact_text(content),
                url=url or None,
                author=str(author),
                external_id=str(entry.get("id") or url or title),
                published_at=published,
                raw=dict(entry),
                tags=tags,
                importance=0.55,
            )
        )
    return items


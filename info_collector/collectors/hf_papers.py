from __future__ import annotations

from datetime import datetime, timezone

import feedparser
import httpx
from bs4 import BeautifulSoup

from ..config import SourceConfig
from ..types import CollectedItem
from .common import compact_text, parse_datetime


HF_BASE = "https://huggingface.co"


async def collect_hf_papers(source: SourceConfig) -> list[CollectedItem]:
    feed_url = source.options.get("feed_url")
    if feed_url:
        return await _collect_feed(source, str(feed_url))
    return await _collect_html(source)


async def _collect_feed(source: SourceConfig, feed_url: str) -> list[CollectedItem]:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        response = await client.get(feed_url)
        response.raise_for_status()
    parsed = feedparser.parse(response.text)
    items: list[CollectedItem] = []
    limit = int(source.options.get("limit", 25))
    for entry in parsed.entries[:limit]:
        title = str(entry.get("title") or "Untitled paper")
        url = str(entry.get("link") or "")
        content = entry.get("summary") or entry.get("description") or title
        published = parse_datetime(entry.get("published") or entry.get("updated"))
        items.append(
            CollectedItem(
                source_id=source.id,
                kind=source.kind,
                category=source.category,
                title=title,
                content=compact_text(content),
                url=url or None,
                author="Hugging Face Papers",
                external_id=url or title,
                published_at=published,
                raw=dict(entry),
                tags=["paper", "huggingface"],
                importance=0.7,
            )
        )
    return items


async def _collect_html(source: SourceConfig) -> list[CollectedItem]:
    url = str(source.options.get("url") or "https://huggingface.co/papers")
    limit = int(source.options.get("limit", 25))
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    seen: set[str] = set()
    items: list[CollectedItem] = []

    for anchor in soup.select("a[href^='/papers/']"):
        href = anchor.get("href")
        if not href or href in seen:
            continue
        title = " ".join(anchor.get_text(" ", strip=True).split())
        if not title or len(title) < 8:
            continue
        seen.add(href)
        full_url = HF_BASE + href
        items.append(
            CollectedItem(
                source_id=source.id,
                kind=source.kind,
                category=source.category,
                title=title,
                content=title,
                url=full_url,
                author="Hugging Face Papers",
                external_id=href,
                published_at=datetime.now(timezone.utc),
                raw={"href": href},
                tags=["paper", "huggingface"],
                importance=0.65,
            )
        )
        if len(items) >= limit:
            break
    return items


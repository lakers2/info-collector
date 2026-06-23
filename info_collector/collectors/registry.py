from __future__ import annotations

import asyncio

from ..config import SourceConfig
from ..types import CollectedItem
from .email_imap import collect_imap
from .hf_papers import collect_hf_papers
from .rss import collect_rss
from .x_api import collect_x_timeline


async def collect_source(source: SourceConfig) -> list[CollectedItem]:
    if not source.enabled:
        return []
    if source.kind == "hf_papers":
        return await collect_hf_papers(source)
    if source.kind == "rss":
        return await collect_rss(source)
    if source.kind == "x_timeline":
        return await collect_x_timeline(source)
    if source.kind == "imap":
        return await asyncio.to_thread(collect_imap, source)
    raise ValueError(f"Unsupported source kind: {source.kind}")


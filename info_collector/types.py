from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_space(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def content_hash(*parts: str | None) -> str:
    joined = "\n".join(normalize_space(part) for part in parts if part)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@dataclass(slots=True)
class CollectedItem:
    source_id: str
    kind: str
    category: str
    title: str
    content: str
    url: str | None = None
    author: str | None = None
    external_id: str | None = None
    published_at: datetime | None = None
    collected_at: datetime = field(default_factory=utc_now)
    raw: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    importance: float = 0.0

    @property
    def unique_key(self) -> str:
        if self.external_id:
            return f"{self.source_id}:{self.external_id}"
        if self.url:
            return f"url:{self.url}"
        return f"hash:{content_hash(self.source_id, self.title, self.content)}"

    @property
    def hash(self) -> str:
        return content_hash(self.title, self.content, self.url)


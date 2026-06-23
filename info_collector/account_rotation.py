from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings, SourceConfig
from .db import Database


@dataclass(slots=True)
class TwitterRotationResult:
    active_count: int
    candidate_count: int
    paused_count: int
    discovered: int = 0
    scored: int = 0
    promoted: list[str] = field(default_factory=list)
    paused: list[str] = field(default_factory=list)


def x_source(settings: Settings) -> SourceConfig | None:
    for source in settings.sources:
        if source.id == "x_ai" or (source.kind == "x_timeline" and source.category == "ai"):
            return source
    return None


def ensure_twitter_pool(db: Database, settings: Settings) -> None:
    source = x_source(settings)
    if not source:
        return
    active_accounts = _as_accounts(source.options.get("accounts"))
    candidate_accounts = list(settings.twitter_rotation.candidate_accounts)
    candidate_accounts.extend(_as_accounts(source.options.get("candidate_accounts")))
    db.seed_twitter_accounts(
        active_accounts=active_accounts,
        candidate_accounts=candidate_accounts,
        category=source.category,
    )


def accounts_for_collection(db: Database, settings: Settings, source: SourceConfig) -> list[str]:
    if not settings.twitter_rotation.enabled or source.id != "x_ai":
        return _as_accounts(source.options.get("accounts"))
    ensure_twitter_pool(db, settings)
    accounts = db.active_twitter_accounts(settings.twitter_rotation.target_active)
    return accounts or _as_accounts(source.options.get("accounts"))


def with_rotation_accounts(db: Database, settings: Settings, source: SourceConfig) -> SourceConfig:
    accounts = accounts_for_collection(db, settings, source)
    if not accounts:
        return source
    options = dict(source.options)
    options["accounts"] = accounts
    return SourceConfig(
        id=source.id,
        kind=source.kind,
        name=source.name,
        category=source.category,
        enabled=source.enabled,
        options=options,
    )


def run_weekly_twitter_rotation(settings: Settings, db: Database | None = None) -> TwitterRotationResult:
    db = db or Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    ensure_twitter_pool(db, settings)
    source = x_source(settings)
    if not source:
        return TwitterRotationResult(active_count=0, candidate_count=0, paused_count=0)

    since = datetime.now(timezone.utc) - timedelta(days=settings.twitter_rotation.review_days)
    discovered = _discover_candidates(db, source_id=source.id, since=since)
    scored = _score_accounts(db, source_id=source.id, since=since)
    promoted, paused = _rotate_accounts(
        db,
        target_active=settings.twitter_rotation.target_active,
        weekly_swap_limit=settings.twitter_rotation.weekly_swap_limit,
    )
    counts = db.twitter_account_counts()
    return TwitterRotationResult(
        active_count=counts.get("active", 0),
        candidate_count=counts.get("candidate", 0),
        paused_count=counts.get("paused", 0),
        discovered=discovered,
        scored=scored,
        promoted=promoted,
        paused=paused,
    )


def _discover_candidates(db: Database, *, source_id: str, since: datetime) -> int:
    discovered = 0
    for row in db.recent_x_items_for_account_scores(source_id=source_id, since=since):
        raw = row.get("raw_json") or {}
        if not isinstance(raw, dict):
            continue
        author = str(row.get("author") or "").lstrip("@").lower()
        mentions = ((raw.get("entities") or {}).get("mentions") or [])
        for mention in mentions:
            username = str(mention.get("username") or "").strip()
            if not username or username.lower() == author:
                continue
            db.upsert_twitter_candidate(
                username,
                source="mention",
                reason=f"mentioned by @{author or 'tracked account'} in an AI-related post",
            )
            discovered += 1
    return discovered


def _score_accounts(db: Database, *, source_id: str, since: datetime) -> int:
    rows = db.recent_x_items_for_account_scores(source_id=source_id, since=since)
    scores: dict[str, float] = {}
    counts: dict[str, int] = {}
    last_seen: dict[str, datetime] = {}
    for row in rows:
        username = str(row.get("author") or "").lstrip("@")
        if not username:
            continue
        key = username.lower()
        raw = row.get("raw_json") or {}
        collector = raw.get("collector") if isinstance(raw, dict) else {}
        popularity = float((collector or {}).get("popularity_score") or 0)
        scores[key] = scores.get(key, 0) + popularity + 20
        counts[key] = counts.get(key, 0) + 1
        timestamp = _parse_time(row.get("published_at") or row.get("collected_at"))
        if timestamp and (key not in last_seen or timestamp > last_seen[key]):
            last_seen[key] = timestamp

    scored = 0
    for account in db.list_twitter_accounts(limit=1000):
        username = str(account["username"])
        key = username.lower()
        discovery_bonus = min(int(account.get("discovery_count") or 0) * 6, 60)
        total = scores.get(key, 0) + discovery_bonus
        db.update_twitter_account_stats(
            username,
            score=total,
            post_count=counts.get(key, 0),
            last_seen_at=last_seen.get(key),
        )
        scored += 1
    return scored


def _rotate_accounts(db: Database, *, target_active: int, weekly_swap_limit: int) -> tuple[list[str], list[str]]:
    promoted: list[str] = []
    paused: list[str] = []
    active = db.list_twitter_accounts(status="active", limit=1000)
    candidates = db.list_twitter_accounts(status="candidate", limit=1000)
    filled_from_below_target = len(active) < target_active

    while len(active) < target_active and candidates:
        candidate = candidates.pop(0)
        username = str(candidate["username"])
        db.set_twitter_account_status(username, "active", reason="promoted to keep 50 active tracked accounts")
        promoted.append(username)
        active.append(candidate | {"status": "active"})

    if len(active) > target_active:
        overflow = sorted(active, key=_weakest_key)[: len(active) - target_active]
        for account in overflow:
            username = str(account["username"])
            db.set_twitter_account_status(username, "paused", reason="paused because active pool is above target")
            paused.append(username)
        active = [account for account in active if str(account["username"]) not in set(paused)]

    if filled_from_below_target:
        return promoted, paused

    if weekly_swap_limit <= 0 or not candidates:
        return promoted, paused

    active = sorted(db.list_twitter_accounts(status="active", limit=1000), key=_weakest_key)
    candidates = db.list_twitter_accounts(status="candidate", limit=1000)
    swaps = 0
    for incumbent, challenger in zip(active, candidates):
        if swaps >= weekly_swap_limit:
            break
        incumbent_score = float(incumbent.get("score") or 0)
        challenger_score = float(challenger.get("score") or 0)
        should_swap = challenger_score > incumbent_score or incumbent_score <= 0
        if not should_swap:
            break
        incumbent_name = str(incumbent["username"])
        challenger_name = str(challenger["username"])
        db.set_twitter_account_status(
            incumbent_name,
            "paused",
            reason=f"weekly rotation: replaced by @{challenger_name}",
        )
        db.set_twitter_account_status(
            challenger_name,
            "active",
            reason=f"weekly rotation: replaced low-signal @{incumbent_name}",
        )
        paused.append(incumbent_name)
        promoted.append(challenger_name)
        swaps += 1
    return promoted, paused


def _weakest_key(account: dict[str, Any]) -> tuple[float, int, str]:
    return (
        float(account.get("score") or 0),
        int(account.get("post_count") or 0),
        str(account.get("username") or "").lower(),
    )


def _as_accounts(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [item.strip() for item in value.split(",")]
    else:
        raw = [str(item).strip() for item in value]
    accounts: list[str] = []
    seen: set[str] = set()
    for account in raw:
        username = account.lstrip("@")
        key = username.lower()
        if username and key not in seen:
            seen.add(key)
            accounts.append(username)
    return accounts


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

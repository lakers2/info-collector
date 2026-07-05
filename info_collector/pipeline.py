from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .account_rotation import ensure_twitter_pool, with_rotation_accounts
from .collectors import collect_source
from .config import Settings, load_settings
from .db import Database
from .layers import layer_counts, select_report_items
from .notifier import notify_daily_report, notify_twitter_payment_required
from .summarizer import ReportDraft, build_daily_report
from .types import CollectedItem


@dataclass(slots=True)
class CollectionStats:
    inserted: int = 0
    duplicates: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    by_source: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class DailyRunResult:
    collection: CollectionStats
    report: ReportDraft
    report_path: Path
    item_count: int


def today(settings: Settings) -> date:
    return datetime.now(ZoneInfo(settings.app.timezone)).date()


async def run_collection(settings: Settings | None = None) -> CollectionStats:
    settings = settings or load_settings()
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    ensure_twitter_pool(db, settings)
    stats = CollectionStats()

    for source in settings.sources:
        if not source.enabled:
            continue
        source = with_rotation_accounts(db, settings, source)
        try:
            collected = await collect_source(source)
        except Exception as exc:  # noqa: BLE001 - one broken source should not stop the day.
            message = f"{type(exc).__name__}: {exc}"
            stats.errors[source.id] = message
            db.record_source_error(source.id, message)
            if _is_twitter_payment_required(source.kind, message):
                notify_twitter_payment_required(settings, source_name=source.name)
            continue
        inserted = _insert_items(db, collected)
        stats.inserted += inserted
        stats.duplicates += max(0, len(collected) - inserted)
        stats.by_source[source.id] = inserted
        db.record_source_success(source.id)
    return stats


async def generate_report(settings: Settings | None = None, report_date: date | None = None) -> tuple[ReportDraft, Path, int]:
    settings = settings or load_settings()
    report_date = report_date or today(settings)
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    ensure_twitter_pool(db, settings)
    since = datetime.now(ZoneInfo(settings.app.timezone)) - timedelta(hours=24)
    candidate_limit = max(settings.openai.max_items_per_report * 3, settings.openai.max_items_per_report)
    candidates = db.recent_items_for_report(report_date, candidate_limit, since=since)
    items = select_report_items(
        candidates,
        limit=settings.openai.max_items_per_report,
        application_ratio=settings.openai.application_layer_ratio,
    )
    report = await build_daily_report(report_date=report_date, items=items, config=settings.openai)
    db.upsert_daily_report(
        report_date=report_date,
        title=report.title,
        overview=report.overview,
        body_markdown=report.body_markdown,
        item_count=len(items),
        raw={
            **report.raw,
            "ai_layer_counts": layer_counts(items),
            "importance_method": "heat + learning_value + impact + cross_source_resonance + source_quality - low_value_penalty",
            "item_scores": [
                {
                    "title": item.get("title"),
                    "author": item.get("author"),
                    "source_id": item.get("source_id"),
                    "report_score": item.get("report_score"),
                    "signals": item.get("report_signals"),
                }
                for item in items
            ],
        },
    )
    path = settings.app.reports_dir / f"{report_date.isoformat()}.md"
    path.write_text(report.body_markdown, encoding="utf-8")
    return report, path, len(items)


async def run_daily(settings: Settings | None = None) -> DailyRunResult:
    settings = settings or load_settings()
    collection = await run_collection(settings)
    report, path, item_count = await generate_report(settings)
    notify_daily_report(settings, item_count=item_count)
    return DailyRunResult(collection=collection, report=report, report_path=path, item_count=item_count)


def run_daily_sync(settings: Settings | None = None) -> DailyRunResult:
    return asyncio.run(run_daily(settings))


def _insert_items(db: Database, items: list[CollectedItem]) -> int:
    inserted = 0
    for item in items:
        if not item.content.strip() and not item.title.strip():
            continue
        if db.insert_item(item):
            inserted += 1
        else:
            db.update_item_metadata(item)
    return inserted


def _is_twitter_payment_required(source_kind: str, message: str) -> bool:
    if source_kind != "x_timeline":
        return False
    normalized = message.lower()
    return "402" in normalized or "payment required" in normalized

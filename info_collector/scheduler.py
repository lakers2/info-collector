from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .account_rotation import run_weekly_twitter_rotation
from .config import Settings
from .pipeline import run_daily_sync


LOGGER = logging.getLogger(__name__)


def create_scheduler(settings: Settings) -> BackgroundScheduler | None:
    if not settings.schedule.enabled:
        return None

    hour, minute = _parse_time(settings.schedule.daily_time)
    schedule_timezone = settings.schedule.timezone or settings.app.timezone
    scheduler = BackgroundScheduler(timezone=schedule_timezone)
    scheduler.add_job(
        lambda: _run_job(settings),
        CronTrigger(hour=hour, minute=minute, timezone=schedule_timezone),
        id="daily-briefing",
        replace_existing=True,
        max_instances=1,
    )
    if settings.twitter_rotation.enabled:
        rotation_hour, rotation_minute = _parse_time(settings.twitter_rotation.time)
        scheduler.add_job(
            lambda: _run_rotation_job(settings),
            CronTrigger(
                day_of_week=settings.twitter_rotation.weekday,
                hour=rotation_hour,
                minute=rotation_minute,
                timezone=settings.app.timezone,
            ),
            id="twitter-account-rotation",
            replace_existing=True,
            max_instances=1,
        )
    return scheduler


def _run_job(settings: Settings) -> None:
    try:
        result = run_daily_sync(settings)
        LOGGER.info(
            "Daily briefing generated: inserted=%s duplicates=%s item_count=%s path=%s",
            result.collection.inserted,
            result.collection.duplicates,
            result.item_count,
            result.report_path,
        )
    except Exception:
        LOGGER.exception("Daily briefing job failed")


def _run_rotation_job(settings: Settings) -> None:
    try:
        result = run_weekly_twitter_rotation(settings)
        LOGGER.info(
            "Twitter account rotation completed: active=%s candidates=%s promoted=%s paused=%s discovered=%s",
            result.active_count,
            result.candidate_count,
            len(result.promoted),
            len(result.paused),
            result.discovered,
        )
    except Exception:
        LOGGER.exception("Twitter account rotation job failed")


def _parse_time(value: str) -> tuple[int, int]:
    hour_text, minute_text = value.split(":", 1)
    hour = int(hour_text)
    minute = int(minute_text)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid schedule time: {value}")
    return hour, minute

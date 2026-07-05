from __future__ import annotations

import platform
import subprocess

from .config import Settings


def notify_daily_report(settings: Settings, *, item_count: int) -> None:
    if not settings.notifications.enabled:
        return
    if settings.notifications.macos and platform.system() == "Darwin":
        _notify_macos(
            title=settings.app.name,
            message=f"今日简报已生成，包含 {item_count} 条信息。",
            sound=settings.notifications.sound,
        )


def notify_twitter_payment_required(settings: Settings, *, source_name: str) -> None:
    if not settings.notifications.enabled:
        return
    if settings.notifications.macos and platform.system() == "Darwin":
        _notify_macos(
            title=settings.app.name,
            message=f"{source_name} 采集失败：X API 需要充值或升级套餐。",
            sound=settings.notifications.sound,
        )


def _notify_macos(*, title: str, message: str, sound: str | None) -> None:
    script = f"display notification {_quote(message)} with title {_quote(title)}"
    if sound:
        script += f" sound name {_quote(sound)}"
    try:
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True, text=True, timeout=5)
    except Exception:
        return


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

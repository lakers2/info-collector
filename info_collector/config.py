from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path("config.toml")


@dataclass(slots=True)
class SourceConfig:
    id: str
    kind: str
    name: str
    category: str = "other"
    enabled: bool = True
    options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceConfig":
        known = {"id", "kind", "name", "category", "enabled"}
        options = {key: value for key, value in data.items() if key not in known}
        return cls(
            id=str(data["id"]),
            kind=str(data["kind"]),
            name=str(data.get("name") or data["id"]),
            category=str(data.get("category") or "other"),
            enabled=bool(data.get("enabled", True)),
            options=options,
        )


@dataclass(slots=True)
class AppConfig:
    name: str = "Info Collector"
    timezone: str = "Asia/Bangkok"
    data_dir: Path = Path("data")
    reports_dir: Path = Path("reports")
    database_path: Path = Path("data/info_collector.sqlite3")
    port: int = 8123


@dataclass(slots=True)
class OpenAIConfig:
    model: str = "gpt-4.1-mini"
    api_key_env: str = "OPENAI_API_KEY"
    max_items_per_report: int = 60
    application_layer_ratio: float = 0.8


@dataclass(slots=True)
class ScheduleConfig:
    enabled: bool = True
    daily_time: str = "08:30"
    timezone: str | None = None


@dataclass(slots=True)
class TwitterRotationConfig:
    enabled: bool = True
    weekday: str = "mon"
    time: str = "07:45"
    target_active: int = 50
    weekly_swap_limit: int = 5
    review_days: int = 30
    candidate_accounts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class NotificationConfig:
    enabled: bool = True
    macos: bool = True
    sound: str | None = None


@dataclass(slots=True)
class Settings:
    app: AppConfig = field(default_factory=AppConfig)
    openai: OpenAIConfig = field(default_factory=OpenAIConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    twitter_rotation: TwitterRotationConfig = field(default_factory=TwitterRotationConfig)
    notifications: NotificationConfig = field(default_factory=NotificationConfig)
    sources: list[SourceConfig] = field(default_factory=list)


def _path(value: str | Path, base_dir: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return base_dir / path


def load_settings(config_path: str | Path | None = None) -> Settings:
    path = Path(config_path or os.environ.get("INFO_COLLECTOR_CONFIG", DEFAULT_CONFIG_PATH))
    base_dir = path.parent if path.parent != Path("") else Path.cwd()
    load_dotenv(base_dir / ".env", override=False)
    data: dict[str, Any] = {}
    if path.exists():
        data = tomllib.loads(path.read_text(encoding="utf-8"))

    app_data = data.get("app", {})
    data_dir = _path(app_data.get("data_dir", "data"), base_dir)
    reports_dir = _path(app_data.get("reports_dir", "reports"), base_dir)
    database_path = _path(app_data.get("database_path", data_dir / "info_collector.sqlite3"), base_dir)

    settings = Settings(
        app=AppConfig(
            name=str(app_data.get("name", "Info Collector")),
            timezone=str(app_data.get("timezone", "Asia/Bangkok")),
            data_dir=data_dir,
            reports_dir=reports_dir,
            database_path=database_path,
            port=int(app_data.get("port", 8123)),
        ),
        openai=OpenAIConfig(
            model=str(data.get("openai", {}).get("model", "gpt-4.1-mini")),
            api_key_env=str(data.get("openai", {}).get("api_key_env", "OPENAI_API_KEY")),
            max_items_per_report=int(data.get("openai", {}).get("max_items_per_report", 60)),
            application_layer_ratio=float(data.get("openai", {}).get("application_layer_ratio", 0.8)),
        ),
        schedule=ScheduleConfig(
            enabled=bool(data.get("schedule", {}).get("enabled", True)),
            daily_time=str(data.get("schedule", {}).get("daily_time", "08:30")),
            timezone=data.get("schedule", {}).get("timezone"),
        ),
        twitter_rotation=TwitterRotationConfig(
            enabled=bool(data.get("twitter_rotation", {}).get("enabled", True)),
            weekday=str(data.get("twitter_rotation", {}).get("weekday", "mon")),
            time=str(data.get("twitter_rotation", {}).get("time", "07:45")),
            target_active=int(data.get("twitter_rotation", {}).get("target_active", 50)),
            weekly_swap_limit=int(data.get("twitter_rotation", {}).get("weekly_swap_limit", 5)),
            review_days=int(data.get("twitter_rotation", {}).get("review_days", 30)),
            candidate_accounts=[
                str(item).strip()
                for item in data.get("twitter_rotation", {}).get("candidate_accounts", [])
                if str(item).strip()
            ],
        ),
        notifications=NotificationConfig(
            enabled=bool(data.get("notifications", {}).get("enabled", True)),
            macos=bool(data.get("notifications", {}).get("macos", True)),
            sound=data.get("notifications", {}).get("sound"),
        ),
        sources=[SourceConfig.from_dict(item) for item in data.get("sources", [])],
    )

    settings.app.data_dir.mkdir(parents=True, exist_ok=True)
    settings.app.reports_dir.mkdir(parents=True, exist_ok=True)
    settings.app.database_path.parent.mkdir(parents=True, exist_ok=True)
    return settings


def env_value(name: str | None) -> str | None:
    if not name:
        return None
    value = os.environ.get(name)
    if value:
        return value
    return None

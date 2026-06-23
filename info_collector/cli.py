from __future__ import annotations

import argparse
import asyncio
import os
import shutil
from pathlib import Path

import uvicorn

from .account_rotation import run_weekly_twitter_rotation
from .config import DEFAULT_CONFIG_PATH, load_settings
from .db import Database
from .pipeline import generate_report, run_collection, run_daily


def main() -> None:
    parser = argparse.ArgumentParser(prog="info-collector")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to config.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="Create or migrate the local SQLite database")
    sub.add_parser("collect", help="Run all enabled collectors")
    sub.add_parser("report", help="Generate today's daily report from stored items")
    sub.add_parser("run", help="Collect sources and generate today's report")
    sub.add_parser("rotate-accounts", help="Run weekly X/Twitter account rotation")
    serve = sub.add_parser("serve", help="Start the local web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=None)
    sub.add_parser("init-config", help="Copy config.example.toml to config.toml")

    args = parser.parse_args()
    if args.command == "init-config":
        _init_config(Path(args.config))
        return

    settings = load_settings(args.config)
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)

    if args.command == "init-db":
        print(f"Database ready: {settings.app.database_path}")
    elif args.command == "collect":
        result = asyncio.run(run_collection(settings))
        print(f"Inserted: {result.inserted}; duplicates: {result.duplicates}; errors: {len(result.errors)}")
        for source_id, error in result.errors.items():
            print(f"- {source_id}: {error}")
    elif args.command == "report":
        report, path, item_count = asyncio.run(generate_report(settings))
        print(f"Generated {report.title} with {item_count} items: {path}")
    elif args.command == "run":
        result = asyncio.run(run_daily(settings))
        print(
            f"Inserted: {result.collection.inserted}; duplicates: {result.collection.duplicates}; "
            f"report items: {result.item_count}; path: {result.report_path}"
        )
        for source_id, error in result.collection.errors.items():
            print(f"- {source_id}: {error}")
    elif args.command == "rotate-accounts":
        result = run_weekly_twitter_rotation(settings, db)
        print(
            f"Active: {result.active_count}; candidates: {result.candidate_count}; "
            f"paused: {result.paused_count}; discovered: {result.discovered}; scored: {result.scored}"
        )
        if result.promoted:
            print("Promoted: " + ", ".join(result.promoted))
        if result.paused:
            print("Paused: " + ", ".join(result.paused))
    elif args.command == "serve":
        port = args.port or settings.app.port
        os.environ["INFO_COLLECTOR_CONFIG"] = args.config
        uvicorn.run("info_collector.web:app", host=args.host, port=port, reload=False)


def _init_config(path: Path) -> None:
    if path.exists():
        print(f"Config already exists: {path}")
        return
    source = Path("config.example.toml")
    if not source.exists():
        raise FileNotFoundError("config.example.toml is missing")
    shutil.copyfile(source, path)
    print(f"Created {path}")


if __name__ == "__main__":
    main()

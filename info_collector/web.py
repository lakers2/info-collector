from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import markdown as markdown_lib
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .account_rotation import ensure_twitter_pool, run_weekly_twitter_rotation
from .config import Settings, load_settings
from .db import Database
from .pipeline import generate_report, run_collection, run_daily, today
from .scheduler import create_scheduler
from .types import CollectedItem


PACKAGE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
ASSET_VERSION = str(int((PACKAGE_DIR / "static" / "styles.css").stat().st_mtime))


def markdown(value: str) -> Markup:
    html = markdown_lib.markdown(value or "", extensions=["extra", "sane_lists", "tables"])
    return Markup(html)


def local_time(value: str | None, timezone_name: str) -> str:
    if not value:
        return "暂无"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz = ZoneInfo(timezone_name)
        local = dt.astimezone(tz)
        now = datetime.now(tz)
    except (ValueError, TypeError):
        return str(value)
    if local.date() == now.date():
        return f"今天 {local:%H:%M}"
    if local.year == now.year:
        return f"{local:%m-%d %H:%M}"
    return f"{local:%Y-%m-%d %H:%M}"


templates.env.filters["markdown"] = markdown
templates.env.filters["local_time"] = local_time
templates.env.globals["asset_version"] = ASSET_VERSION


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    ensure_twitter_pool(db, settings)
    app.state.settings = settings
    app.state.db = db
    scheduler = create_scheduler(settings)
    app.state.scheduler = scheduler
    if scheduler:
        scheduler.start()
    try:
        yield
    finally:
        if scheduler:
            scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    app = FastAPI(title="Info Collector", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(PACKAGE_DIR / "static")), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request, notice: str | None = None):
        settings = _settings(request)
        db = _db(request)
        report = db.latest_report()
        reports = db.list_reports(limit=8)
        items = db.list_items(limit=12)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "settings": settings,
                "report": report,
                "reports": reports,
                "items": items,
                "stats": db.stats(),
                "notice": notice,
                "today": today(settings).isoformat(),
            },
        )

    @app.get("/reports", response_class=HTMLResponse)
    async def reports(request: Request):
        db = _db(request)
        return templates.TemplateResponse(
            request,
            "reports.html",
            {"settings": _settings(request), "reports": db.list_reports(limit=60), "stats": db.stats()},
        )

    @app.get("/reports/{report_date}", response_class=HTMLResponse)
    async def report_detail(request: Request, report_date: str):
        db = _db(request)
        report = db.get_report(report_date)
        return templates.TemplateResponse(
            request,
            "report_detail.html",
            {
                "settings": _settings(request),
                "report": report,
                "items": db.list_items(report_date=datetime.fromisoformat(report_date).date(), limit=80)
                if report
                else [],
            },
            status_code=200 if report else 404,
        )

    @app.get("/feed", response_class=HTMLResponse)
    async def feed(
        request: Request,
        q: Annotated[str | None, Query()] = None,
        category: Annotated[str | None, Query()] = None,
        source_id: Annotated[str | None, Query()] = None,
    ):
        db = _db(request)
        error = None
        try:
            items = db.list_items(limit=160, category=category or None, source_id=source_id or None, query=q or None)
        except Exception as exc:  # noqa: BLE001 - keep the page alive for malformed FTS input.
            items = []
            error = f"搜索语法无法解析：{exc}"
        return templates.TemplateResponse(
            request,
            "feed.html",
            {
                "settings": _settings(request),
                "items": items,
                "sources": db.list_sources(),
                "q": q or "",
                "category": category or "",
                "source_id": source_id or "",
                "error": error,
            },
        )

    @app.get("/sources", response_class=HTMLResponse)
    async def sources(request: Request):
        db = _db(request)
        return templates.TemplateResponse(
            request,
            "sources.html",
            {
                "settings": _settings(request),
                "sources": db.list_sources(),
                "stats": db.stats(),
            },
        )

    @app.get("/accounts", response_class=HTMLResponse)
    async def accounts(request: Request, notice: str | None = None):
        db = _db(request)
        settings = _settings(request)
        ensure_twitter_pool(db, settings)
        return templates.TemplateResponse(
            request,
            "accounts.html",
            {
                "settings": settings,
                "accounts": db.list_twitter_accounts(limit=300),
                "counts": db.twitter_account_counts(),
                "rotation": settings.twitter_rotation,
                "notice": notice,
            },
        )

    @app.get("/import", response_class=HTMLResponse)
    async def import_form(request: Request):
        return templates.TemplateResponse(
            request,
            "import.html",
            {"settings": _settings(request), "notice": None},
        )

    @app.post("/import", response_class=HTMLResponse)
    async def import_item(
        request: Request,
        title: Annotated[str, Form()],
        content: Annotated[str, Form()],
        url: Annotated[str | None, Form()] = None,
        category: Annotated[str, Form()] = "other",
        author: Annotated[str | None, Form()] = None,
    ):
        db = _db(request)
        item = CollectedItem(
            source_id="manual",
            kind="manual",
            category=category,
            title=title,
            content=content,
            url=url or None,
            author=author or "manual",
            external_id=url or None,
            published_at=datetime.now(timezone.utc),
            tags=["manual"],
            importance=0.5,
        )
        inserted = db.insert_item(item)
        notice = "已导入收集箱。" if inserted else "这条内容已经存在，已跳过。"
        return templates.TemplateResponse(
            request,
            "import.html",
            {"settings": _settings(request), "notice": notice},
        )

    @app.post("/actions/collect")
    async def action_collect(request: Request):
        result = await run_collection(_settings(request))
        notice = f"采集完成：新增 {result.inserted}，重复 {result.duplicates}，错误 {len(result.errors)}。"
        return RedirectResponse(url=f"/?notice={notice}", status_code=303)

    @app.post("/actions/report")
    async def action_report(request: Request):
        report, path, item_count = await generate_report(_settings(request))
        notice = f"日报已生成：{report.title}，包含 {item_count} 条，保存到 {path.name}。"
        return RedirectResponse(url=f"/?notice={notice}", status_code=303)

    @app.post("/actions/daily")
    async def action_daily(request: Request):
        result = await run_daily(_settings(request))
        notice = (
            f"完整流程完成：新增 {result.collection.inserted}，重复 {result.collection.duplicates}，"
            f"日报 {result.report_path.name}。"
        )
        return RedirectResponse(url=f"/?notice={notice}", status_code=303)

    @app.post("/actions/rotate-accounts")
    async def action_rotate_accounts(request: Request):
        result = run_weekly_twitter_rotation(_settings(request), _db(request))
        notice = (
            f"账号轮换完成：active {result.active_count}，candidate {result.candidate_count}，"
            f"换入 {len(result.promoted)}，换出 {len(result.paused)}。"
        )
        return RedirectResponse(url=f"/accounts?notice={notice}", status_code=303)

    @app.get("/healthz")
    async def healthz(request: Request):
        db = _db(request)
        return {"ok": True, "stats": db.stats()}

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        return Response(status_code=204)

    return app


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _db(request: Request) -> Database:
    return request.app.state.db


app = create_app()

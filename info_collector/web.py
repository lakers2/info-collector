from __future__ import annotations

import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import markdown as markdown_lib
from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .account_rotation import ensure_twitter_pool, run_weekly_twitter_rotation
from .agent_backend import (
    AgentBackendError,
    HERMES_PROVIDER,
    cache_remote_images,
    chat_about_company,
    generate_comic_images,
    rewrite_item_for_comic,
)
from .config import Settings, load_settings
from .db import Database
from .pipeline import generate_report, run_collection, run_daily, today
from .scheduler import create_scheduler
from .types import CollectedItem, content_hash


PACKAGE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
ASSET_VERSION = str(int((PACKAGE_DIR / "static" / "styles.css").stat().st_mtime))

KNOWN_COMPANIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("OpenAI", ("openai", "chatgpt", "codex", "sora", "gpt-4", "gpt-5", "@openai")),
    ("Anthropic", ("anthropic", "claude", "@anthropicai")),
    ("Google DeepMind", ("google deepmind", "deepmind", "@googledeepmind")),
    ("Google", ("google ai", "gemini", "vertex ai", "@googleai")),
    ("Mistral AI", ("mistral", "@mistralai")),
    ("Hugging Face", ("hugging face", "huggingface", "@huggingface")),
    ("xAI", ("xai", "grok", "@xai")),
    ("Cursor", ("cursor", "@cursor_ai")),
    ("Perplexity", ("perplexity", "@perplexity_ai")),
    ("OpenRouter", ("openrouter", "@openrouter")),
    ("Meta", ("meta ai", "llama", "facebook ai")),
    ("Microsoft", ("microsoft", "azure ai", "copilot", "github copilot")),
    ("NVIDIA", ("nvidia", "cuda", "dgx")),
    ("Apple", ("apple intelligence", "apple ai")),
    ("Amazon", ("amazon bedrock", "aws bedrock", "aws ai")),
    ("Databricks", ("databricks", "mosaicml")),
    ("Vercel", ("vercel", "v0.dev", "v0")),
    ("Replit", ("replit", "repl.it")),
    ("LangChain", ("langchain", "langgraph", "langsmith")),
    ("LlamaIndex", ("llamaindex", "llama index")),
    ("Runway", ("runwayml", "runway")),
    ("ElevenLabs", ("elevenlabs", "eleven labs")),
    ("Midjourney", ("midjourney",)),
    ("Stability AI", ("stability ai", "stable diffusion")),
    ("Cohere", ("cohere", "command r")),
    ("Character.AI", ("character.ai", "character ai")),
    ("DeepSeek", ("deepseek", "deep seek", "深度求索")),
    ("Moonshot AI", ("moonshot", "kimi", "月之暗面")),
    ("MiniMax", ("minimax", "海螺 ai", "hailuo")),
    ("Zhipu AI", ("zhipu", "智谱", "glm")),
    ("Alibaba Qwen", ("qwen", "通义千问", "通义", "alibaba cloud")),
    ("Tencent Hunyuan", ("hunyuan", "混元", "腾讯元宝")),
    ("ByteDance Doubao", ("doubao", "豆包", "bytedance", "字节")),
    ("Baidu ERNIE", ("ernie", "文心一言", "百度智能云")),
    ("Manus", ("manus",)),
    ("Lovable", ("lovable",)),
    ("Windsurf", ("windsurf", "codeium")),
)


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
        items = db.list_swipe_cards(limit=80)
        for item in items:
            item["comic_job"] = db.latest_comic_image_job(int(item["id"]))
        cards = [_card_payload(item, settings.app.timezone) for item in items]
        companies = [_company_match_payload(row, settings.app.timezone) for row in db.list_company_matches(limit=80)]
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "settings": settings,
                "stats": db.stats(),
                "notice": notice,
                "today": today(settings).isoformat(),
                "swipe_state": {"cards": cards, "companies": companies},
                "body_class": "immersive-home",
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

    @app.post("/api/swipes")
    async def api_swipes(request: Request):
        payload = await request.json()
        try:
            item_id = int(payload.get("item_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="item_id is required") from None

        decision = _normalize_decision(str(payload.get("decision") or ""))
        if not decision:
            raise HTTPException(status_code=400, detail="decision must be interested or skipped")

        db = _db(request)
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")

        company = _company_for_item(item)
        company_key = company["key"] if decision == "interested" else None
        db.record_item_swipe(item_id=item_id, decision=decision, company_key=company_key)

        response: dict[str, Any] = {"ok": True, "decision": decision, "item_id": item_id}
        if decision == "interested":
            is_new_match = db.upsert_company_match(
                company_key=company["key"],
                company_name=company["name"],
                item_id=item_id,
                summary=_profile_summary(item),
            )
            profile = db.get_company_profile(company["key"])
            response["is_new_match"] = is_new_match
            response["company"] = _company_profile_payload(profile, _settings(request).app.timezone) if profile else None
        return JSONResponse(response)

    @app.get("/api/companies/{company_key}")
    async def api_company_profile(request: Request, company_key: str):
        profile = _db(request).get_company_profile(company_key)
        if not profile:
            raise HTTPException(status_code=404, detail="company not found")
        return JSONResponse(_company_profile_payload(profile, _settings(request).app.timezone))

    @app.post("/api/companies/{company_key}/chat")
    async def api_company_chat(request: Request, company_key: str):
        payload = await request.json()
        question = str(payload.get("message") or "").strip()
        if not question:
            raise HTTPException(status_code=400, detail="message is required")
        db = _db(request)
        profile = db.get_company_profile(company_key)
        if not profile:
            raise HTTPException(status_code=404, detail="company not found")
        db.add_company_chat_message(
            company_key=company_key,
            role="user",
            content=question,
            provider="user",
        )
        fallback = _local_company_reply(profile, question, _settings(request).app.timezone)
        try:
            reply = await chat_about_company(
                profile=profile,
                question=question,
                timezone_name=_settings(request).app.timezone,
                fallback_reply=fallback,
            )
            provider = HERMES_PROVIDER
        except AgentBackendError:
            reply = f"{fallback}\n\n注：Ark 接口本次调用失败，已使用本地资料回退。"
            provider = "local_fallback"
        db.add_company_chat_message(
            company_key=company_key,
            role="assistant",
            content=reply,
            provider=provider,
        )
        db.add_company_profile_note(
            company_key=company_key,
            title=_profile_note_title(question),
            body=_profile_note_body(question, reply),
            source=provider,
        )
        updated_profile = db.get_company_profile(company_key)
        return JSONResponse(
            {
                "reply": reply,
                "provider": provider,
                "profile": _company_profile_payload(updated_profile, _settings(request).app.timezone),
            }
        )

    @app.post("/api/cards/{item_id}/comic")
    async def api_create_comic_job(request: Request, item_id: int):
        db = _db(request)
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="item not found")
        latest_job = db.latest_comic_image_job(item_id)
        if latest_job and latest_job.get("status") == "completed":
            latest_job = await _ensure_local_comic_images(request, latest_job)
            return JSONResponse(_comic_job_payload(latest_job))
        company = _company_for_item(item)
        source = _source_label(item)
        fallback_storyboard = _storyboard_payload(item, company["name"], source)
        try:
            storyboard = await rewrite_item_for_comic(
                item=item,
                company_name=company["name"],
                source=source,
                timezone_name=_settings(request).app.timezone,
                fallback_storyboard=fallback_storyboard,
            )
        except AgentBackendError:
            storyboard = {
                "provider": "local_storyboard",
                "summary_zh": _signal_card_summary(item, company["name"], source),
                "panels": fallback_storyboard,
            }
        panels = _comic_panels(
            item,
            company,
            storyboard=storyboard.get("panels") if isinstance(storyboard.get("panels"), list) else fallback_storyboard,
            summary_zh=str(storyboard.get("summary_zh") or ""),
        )
        prompt = _comic_image_prompt(panels, summary_zh=str(storyboard.get("summary_zh") or ""))
        job = db.create_comic_image_job(
            item_id=item_id,
            company_key=company["key"],
            prompt=prompt,
            provider=f"{storyboard.get('provider') or 'local_storyboard'}+ark_seedream",
            status="running",
        )
        try:
            images = await generate_comic_images(panels=panels)
            images = await cache_remote_images(
                images=images,
                output_dir=_settings(request).app.data_dir / "comic_images",
                item_id=item_id,
            )
        except Exception as exc:
            failed_job = db.update_comic_image_job(
                int(job["id"]),
                status="failed",
                error=str(exc),
            )
            return JSONResponse(_comic_job_payload(failed_job), status_code=502)
        completed_job = db.update_comic_image_job(
            int(job["id"]),
            status="completed",
            result={
                "images": images,
                "panels": panels,
                "summary_zh": storyboard.get("summary_zh") or "",
                "storyboard_provider": storyboard.get("provider") or "local_storyboard",
            },
        )
        return JSONResponse(_comic_job_payload(completed_job))

    @app.get("/comic-images/{filename}", include_in_schema=False)
    async def comic_image(request: Request, filename: str):
        image_path = _settings(request).app.data_dir / "comic_images" / Path(filename).name
        if not image_path.exists():
            raise HTTPException(status_code=404, detail="image not found")
        return FileResponse(image_path)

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


def _normalize_decision(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"right", "like", "interested"}:
        return "interested"
    if normalized in {"left", "skip", "skipped", "nope"}:
        return "skipped"
    return ""


def _card_payload(item: dict[str, Any], timezone_name: str) -> dict[str, Any]:
    company = _company_for_item(item)
    raw = item.get("raw_json") if isinstance(item.get("raw_json"), dict) else {}
    metrics = raw.get("public_metrics") if isinstance(raw.get("public_metrics"), dict) else {}
    content = str(item.get("content") or "")
    source = _source_label(item)
    summary = _signal_card_summary(item, company["name"], source)
    return {
        "id": item.get("id"),
        "company": company,
        "title": str(item.get("title") or "(untitled)"),
        "content": summary,
        "rawContent": _clip(content, 700),
        "source": source,
        "sourceName": item.get("source_name") or item.get("source_id") or "",
        "author": item.get("author") or "",
        "url": item.get("url") or "",
        "category": item.get("category") or "other",
        "time": local_time(item.get("published_at") or item.get("collected_at"), timezone_name),
        "media": _media_payload(item),
        "metrics": {
            "likes": int(metrics.get("like_count") or 0),
            "reposts": int(metrics.get("repost_count") or metrics.get("retweet_count") or 0),
            "bookmarks": int(metrics.get("bookmark_count") or 0),
            "views": int(metrics.get("impression_count") or 0),
        },
        "storyboard": _storyboard_payload(item, company["name"], source),
        "comic": _comic_job_payload(item["comic_job"]) if item.get("comic_job") else None,
    }


def _company_match_payload(row: dict[str, Any], timezone_name: str) -> dict[str, Any]:
    return {
        "key": row.get("company_key"),
        "name": row.get("company_name"),
        "summary": row.get("summary") or "",
        "itemCount": int(row.get("item_count") or 0),
        "latestTitle": row.get("latest_title") or "",
        "latestAuthor": row.get("latest_author") or "",
        "latestUrl": row.get("latest_url") or "",
        "updatedAt": local_time(row.get("updated_at"), timezone_name),
        "latestAt": local_time(row.get("latest_published_at") or row.get("latest_collected_at"), timezone_name),
    }


def _company_profile_payload(profile: dict[str, Any] | None, timezone_name: str) -> dict[str, Any]:
    if not profile:
        return {}
    base = _company_match_payload(profile, timezone_name)
    base["updates"] = [_card_payload(item, timezone_name) for item in profile.get("items", [])]
    base["notes"] = [_profile_note_payload(note, timezone_name) for note in profile.get("notes", [])]
    base["messages"] = [_chat_message_payload(message, timezone_name) for message in profile.get("messages", [])]
    return base


def _profile_note_payload(note: dict[str, Any], timezone_name: str) -> dict[str, Any]:
    return {
        "id": note.get("id"),
        "title": note.get("title") or "Agent note",
        "body": note.get("body") or "",
        "source": note.get("source") or "agent",
        "createdAt": local_time(note.get("created_at"), timezone_name),
    }


def _chat_message_payload(message: dict[str, Any], timezone_name: str) -> dict[str, Any]:
    return {
        "id": message.get("id"),
        "role": message.get("role") or "assistant",
        "text": message.get("content") or "",
        "provider": message.get("provider") or "",
        "createdAt": local_time(message.get("created_at"), timezone_name),
    }


def _company_for_item(item: dict[str, Any]) -> dict[str, str]:
    text = " ".join(
        str(item.get(key) or "")
        for key in ("title", "content", "author", "source_name", "source_id")
    ).lower()
    for company_name, aliases in KNOWN_COMPANIES:
        for alias in aliases:
            if alias.lower() in text:
                return {"name": company_name, "key": _company_key(company_name)}

    author = str(item.get("author") or "").strip().lstrip("@")
    if author:
        name = _humanize_token(author)
        return {"name": name, "key": _company_key(name)}

    source = str(item.get("source_name") or item.get("source_id") or "Unknown Project")
    name = source.replace(" Papers", "").strip() or "Unknown Project"
    return {"name": name, "key": _company_key(name)}


def _company_key(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or f"company-{content_hash(name)[:12]}"


def _humanize_token(value: str) -> str:
    value = re.sub(r"[_-]+", " ", value).strip()
    return value or "Unknown Project"


def _source_label(item: dict[str, Any]) -> str:
    return str(item.get("author") or item.get("source_name") or item.get("source_id") or "source")


def _media_payload(item: dict[str, Any]) -> list[dict[str, str]]:
    raw = item.get("raw_json") if isinstance(item.get("raw_json"), dict) else {}
    media = raw.get("media") if isinstance(raw.get("media"), list) else []
    result: list[dict[str, str]] = []
    for entry in media:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or entry.get("preview_image_url") or "")
        if not url:
            continue
        result.append(
            {
                "url": url,
                "type": str(entry.get("type") or "image"),
                "alt": str(entry.get("alt_text") or item.get("title") or "source image"),
            }
        )
    return result[:4]


def _storyboard_payload(item: dict[str, Any], company_name: str, source: str) -> list[dict[str, str]]:
    event = _clip(_clean_text(str(item.get("content") or item.get("title") or "")), 170)
    return [
        {
            "label": "01",
            "title": "发生了什么",
            "text": f"{source} 提到 {company_name} 的新动态：{event}",
            "dialogue": "发生什么了？",
        },
        {
            "label": "02",
            "title": "为什么重要",
            "text": "这可能影响产品节奏、开发者采用、生态合作或市场预期。",
            "dialogue": "这很关键",
        },
        {
            "label": "03",
            "title": "追踪点",
            "text": "继续观察后续发布、用户反馈、竞品反应和商业化信号。",
            "dialogue": "继续追踪",
        },
    ]


def _comic_panels(
    item: dict[str, Any],
    company: dict[str, str],
    *,
    storyboard: list[dict[str, str]] | None = None,
    summary_zh: str = "",
) -> list[dict[str, str]]:
    storyboard = storyboard or _storyboard_payload(item, company["name"], _source_label(item))
    source_text = _clip(str(item.get("content") or item.get("title") or ""), 900)
    summary_text = _clip(summary_zh or _signal_card_summary(item, company["name"], _source_label(item)), 320)
    panels: list[dict[str, str]] = []
    for frame in storyboard:
        dialogue = _clip(str(frame.get("dialogue") or frame.get("title") or ""), 18)
        prompt = (
            "科技商业漫画单格，竖版 9:16，1080P 信息流卡片，电影感真实质感，现代创业公司氛围，"
            "包含简短中文对白或字幕，文字清晰可读，像漫画气泡，不超过 12 个中文字，"
            "文字不要遮挡主体，不要 UI 截图，构图清晰，光影强，对比色。"
            f"公司/项目：{company['name']}。"
            f"这一格主题：{frame['title']}。"
            f"画面内容：{frame['text']}。"
            f"中文对白/字幕：{dialogue}。"
            f"中文摘要：{summary_text}。"
            f"原始信息背景：{source_text}"
        )
        panels.append(
            {
                "label": frame["label"],
                "title": frame["title"],
                "text": frame["text"],
                "dialogue": dialogue,
                "prompt": prompt,
            }
        )
    return panels


def _comic_image_prompt(panels: list[dict[str, str]], *, summary_zh: str = "") -> str:
    frames = "\n".join(
        f"{panel['label']}. {panel['title']}：{panel['text']}｜对白：{panel.get('dialogue') or ''}"
        for panel in panels
    )
    return (
        "生成三张可连续阅读的科技商业漫画分镜图，真实质感、电影感、现代创业公司氛围，带短中文对白。\n"
        f"中文摘要：{summary_zh}\n"
        f"分镜：\n{frames}\n"
        "每张图竖版 9:16，第一格展示事件信号，第二格展示产品或市场变化，第三格展示用户或投资人做判断。"
    )


def _comic_job_payload(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result_json") if isinstance(job.get("result_json"), dict) else {}
    images = result.get("images") if isinstance(result.get("images"), list) else []
    panels = result.get("panels") if isinstance(result.get("panels"), list) else []
    return {
        "id": job.get("id"),
        "itemId": job.get("item_id"),
        "companyKey": job.get("company_key"),
        "provider": job.get("provider"),
        "status": job.get("status"),
        "prompt": job.get("prompt"),
        "images": images,
        "panels": panels,
        "summary": result.get("summary_zh") or "",
        "error": job.get("error") or "",
        "createdAt": job.get("created_at"),
    }


async def _ensure_local_comic_images(request: Request, job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result_json") if isinstance(job.get("result_json"), dict) else {}
    images = result.get("images") if isinstance(result.get("images"), list) else []
    if not images or all(isinstance(image, dict) and image.get("local_url") for image in images):
        return job
    try:
        cached_images = await cache_remote_images(
            images=[image for image in images if isinstance(image, dict)],
            output_dir=_settings(request).app.data_dir / "comic_images",
            item_id=int(job["item_id"]),
        )
    except Exception:  # noqa: BLE001 - expired signed URLs should not break existing completed jobs.
        return job
    result["images"] = cached_images
    return _db(request).update_comic_image_job(
        int(job["id"]),
        status=str(job.get("status") or "completed"),
        result=result,
        error=job.get("error") or None,
    )


def _profile_summary(item: dict[str, Any]) -> str:
    text = _clean_text(str(item.get("content") or item.get("title") or ""))
    return _clip(text, 220)


def _signal_card_summary(item: dict[str, Any], company_name: str, source: str) -> str:
    event = _clip(str(item.get("content") or item.get("title") or ""), 220)
    if not event:
        return f"{source} 提到 {company_name} 的一条新动态。先观察它是否会影响产品节奏、开发者采用或市场预期。"
    return (
        f"{source} 提到 {company_name} 的新动态：{event} "
        "重点看它是否会影响产品节奏、开发者采用、生态合作或市场预期。"
    )


def _local_company_reply(profile: dict[str, Any], question: str, timezone_name: str) -> str:
    items = profile.get("items", [])
    latest = items[0] if items else {}
    company_name = str(profile.get("company_name") or "这家公司")
    latest_title = str(latest.get("title") or "暂无最新标题")
    latest_source = _source_label(latest) if latest else "本地信息库"
    latest_time = local_time(latest.get("published_at") or latest.get("collected_at"), timezone_name) if latest else "暂无"
    return (
        f"基于当前已 match 的本地资料，{company_name} 目前有 {len(items)} 条相关动态。"
        f"最新一条是 {latest_time} 来自 {latest_source} 的「{latest_title}」。"
        f"针对你的问题「{_clip(question, 80)}」，建议先看 profile 里的时间线：它能显示这家公司/项目最近被哪些 KOL 或官方源反复提到，"
        "再决定是否需要接入真正的 agent 做深度尽调。"
    )


def _profile_note_title(question: str) -> str:
    question = _clean_text(question)
    if len(question) <= 48:
        return question or "Agent summary"
    return question[:47].rstrip() + "..."


def _profile_note_body(question: str, reply: str) -> str:
    return f"Q: {_clip(question, 180)}\n\n{_clip(reply, 900)}"


def _clean_text(value: str) -> str:
    return " ".join(value.replace("\n", " ").split())


def _clip(value: str, limit: int) -> str:
    value = _clean_text(value)
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "..."


app = create_app()

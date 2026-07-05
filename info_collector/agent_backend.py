from __future__ import annotations

import os
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx


ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
ARK_API_KEY_ENV = "ARK_API_KEY"
ARK_ENDPOINT_ID_ENV = "ARK_ENDPOINT_ID"
ARK_IMAGE_API_KEY_ENV = "ARK_IMAGE_API_KEY"
ARK_IMAGE_MODEL_ENV = "ARK_IMAGE_MODEL"
ARK_IMAGE_SIZE_ENV = "ARK_IMAGE_SIZE"
ARK_IMAGE_CACHE_WIDTH_ENV = "ARK_IMAGE_CACHE_WIDTH"
ARK_IMAGE_CACHE_HEIGHT_ENV = "ARK_IMAGE_CACHE_HEIGHT"
DEFAULT_IMAGE_MODEL = "doubao-seedream-5-0-260128"
DEFAULT_IMAGE_SIZE = "1440x2560"
DEFAULT_CACHE_WIDTH = 1080
DEFAULT_CACHE_HEIGHT = 1920
HERMES_PROVIDER = "hermes_ark"


class AgentBackendError(RuntimeError):
    pass


class ImageGenerationError(RuntimeError):
    pass


async def chat_about_company(
    *,
    profile: dict[str, Any],
    question: str,
    timezone_name: str,
    fallback_reply: str,
) -> str:
    api_key = os.environ.get(ARK_API_KEY_ENV)
    endpoint_id = os.environ.get(ARK_ENDPOINT_ID_ENV)
    if not api_key or not endpoint_id:
        return fallback_reply

    context = _company_context(profile, timezone_name)
    payload = {
        "model": endpoint_id,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是 Hermes，一个面向投资和产品判断的信息分析 agent。"
                    "只基于用户提供的本地资料回答；不知道就说明资料不足。"
                    "回答要具体，优先提炼事实、变化、风险、后续观察点。"
                ),
            },
            {
                "role": "user",
                "content": f"公司资料：\n{context}\n\n用户问题：{question}",
            },
        ],
        "temperature": 0.2,
    }

    try:
        async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
            response = await client.post(
                f"{ARK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise AgentBackendError(str(exc)) from exc

    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AgentBackendError("Ark response did not contain chat content") from exc
    return str(content).strip() or fallback_reply


async def rewrite_item_for_comic(
    *,
    item: dict[str, Any],
    company_name: str,
    source: str,
    timezone_name: str,
    fallback_storyboard: list[dict[str, str]],
) -> dict[str, Any]:
    api_key = os.environ.get(ARK_API_KEY_ENV)
    endpoint_id = os.environ.get(ARK_ENDPOINT_ID_ENV)
    if not api_key or not endpoint_id:
        return {
            "provider": "local_storyboard",
            "summary_zh": _fallback_signal_summary(item, company_name, source),
            "panels": fallback_storyboard,
        }

    context = _comic_context(item, company_name, source, timezone_name)
    payload = {
        "model": endpoint_id,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是 Hermes，一个把 Twitter/行业动态改写成中文漫画分镜的 agent。"
                    "先判断具体发生了什么，再解释为什么值得关注。"
                    "只输出 JSON，不要输出 Markdown。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{context}\n\n"
                    "请输出如下 JSON："
                    "{\"summary_zh\":\"用 2-3 句中文讲清楚发生了什么、为什么重要\","
                    "\"panels\":["
                    "{\"label\":\"01\",\"title\":\"发生了什么\",\"text\":\"这一格画面说明\","
                    "\"dialogue\":\"不超过12个中文字的对白或字幕\"},"
                    "{\"label\":\"02\",\"title\":\"为什么重要\",\"text\":\"这一格画面说明\","
                    "\"dialogue\":\"不超过12个中文字的对白或字幕\"},"
                    "{\"label\":\"03\",\"title\":\"下一步观察\",\"text\":\"这一格画面说明\","
                    "\"dialogue\":\"不超过12个中文字的对白或字幕\"}"
                    "]}"
                ),
            },
        ],
        "temperature": 0.35,
    }

    try:
        async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
            response = await client.post(
                f"{ARK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise AgentBackendError(f"{type(exc).__name__}: {exc}") from exc

    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AgentBackendError("Ark response did not contain storyboard content") from exc

    parsed = _parse_model_json(str(content))
    return {
        "provider": HERMES_PROVIDER,
        **_normalize_storyboard_response(parsed, item, company_name, source, fallback_storyboard),
    }


async def generate_comic_images(*, panels: list[dict[str, str]]) -> list[dict[str, str]]:
    api_key = os.environ.get(ARK_IMAGE_API_KEY_ENV)
    if not api_key:
        raise ImageGenerationError(f"{ARK_IMAGE_API_KEY_ENV} is not configured")
    model = os.environ.get(ARK_IMAGE_MODEL_ENV) or DEFAULT_IMAGE_MODEL
    size = os.environ.get(ARK_IMAGE_SIZE_ENV) or DEFAULT_IMAGE_SIZE

    images: list[dict[str, str]] = []
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        for index, panel in enumerate(panels, start=1):
            prompt = str(panel.get("prompt") or panel.get("text") or "").strip()
            if not prompt:
                continue
            payload = {
                "model": model,
                "prompt": prompt,
                "sequential_image_generation": "disabled",
                "response_format": "url",
                "size": size,
                "stream": False,
                "watermark": True,
            }
            try:
                response = await client.post(
                    f"{ARK_BASE_URL}/images/generations",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                detail = exc.response.text[:1000] if exc.response is not None else ""
                raise ImageGenerationError(f"{exc}; response={detail}") from exc
            except httpx.HTTPError as exc:
                raise ImageGenerationError(str(exc)) from exc
            data = response.json()
            url = _image_url_from_response(data)
            if not url:
                raise ImageGenerationError("Ark image response did not contain an image URL")
            images.append(
                {
                    "url": url,
                    "label": str(panel.get("label") or f"{index:02d}"),
                    "title": str(panel.get("title") or f"Panel {index}"),
                    "prompt": prompt,
                    "model": model,
                    "size": size,
                }
            )
    return images


async def cache_remote_images(
    *,
    images: list[dict[str, str]],
    output_dir: Path,
    item_id: int,
) -> list[dict[str, str]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    cached: list[dict[str, str]] = []
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        for index, image in enumerate(images, start=1):
            url = str(image.get("url") or "")
            if not url:
                cached.append(image)
                continue
            response = await client.get(url)
            response.raise_for_status()
            extension = _image_extension(url, response.headers.get("content-type"))
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
            filename = f"item-{item_id}-panel-{index:02d}-{digest}{extension}"
            path = output_dir / filename
            path.write_bytes(response.content)
            cached_size = _resize_cached_image(path)
            cached_image = dict(image)
            cached_image["local_url"] = f"/comic-images/{filename}"
            if cached_size:
                cached_image["cached_size"] = cached_size
            cached.append(cached_image)
    return cached


def _company_context(profile: dict[str, Any], timezone_name: str) -> str:
    name = str(profile.get("company_name") or "未知公司")
    summary = str(profile.get("summary") or "")
    lines = [f"公司：{name}", f"摘要：{summary}", "相关动态："]
    for item in list(profile.get("items") or [])[:12]:
        title = str(item.get("title") or "")
        content = str(item.get("content") or "")
        author = str(item.get("author") or item.get("source_name") or item.get("source_id") or "")
        item_time = _local_time(item.get("published_at") or item.get("collected_at"), timezone_name)
        url = str(item.get("url") or "")
        lines.append(
            "\n".join(
                [
                    f"- 时间：{item_time}",
                    f"  来源：{author}",
                    f"  标题：{title}",
                    f"  内容：{_clip(content, 520)}",
                    f"  链接：{url}",
                ]
            )
        )
    return "\n".join(lines)


def _comic_context(item: dict[str, Any], company_name: str, source: str, timezone_name: str) -> str:
    published_at = _local_time(item.get("published_at") or item.get("collected_at"), timezone_name)
    raw = item.get("raw_json") if isinstance(item.get("raw_json"), dict) else {}
    metrics = raw.get("public_metrics") if isinstance(raw.get("public_metrics"), dict) else {}
    metric_text = ", ".join(
        part
        for part in [
            f"likes={metrics.get('like_count')}" if metrics.get("like_count") is not None else "",
            f"reposts={metrics.get('repost_count') or metrics.get('retweet_count')}"
            if metrics.get("repost_count") is not None or metrics.get("retweet_count") is not None
            else "",
            f"quotes={metrics.get('quote_count')}" if metrics.get("quote_count") is not None else "",
        ]
        if part
    )
    return "\n".join(
        [
            f"公司/项目：{company_name}",
            f"来源：{source}",
            f"时间：{published_at}",
            f"标题：{item.get('title') or ''}",
            f"正文：{_clip(str(item.get('content') or ''), 1200)}",
            f"链接：{item.get('url') or ''}",
            f"互动数据：{metric_text or '暂无'}",
        ]
    )


def _fallback_signal_summary(item: dict[str, Any], company_name: str, source: str) -> str:
    event = _clip(str(item.get("content") or item.get("title") or ""), 180)
    if not event:
        return f"{source} 提到 {company_name} 的一条新动态。需要继续观察它是否影响产品、开发者生态或市场预期。"
    return f"{source} 提到 {company_name} 的新动态：{event}。需要继续观察它是否影响产品、开发者生态或市场预期。"


def _parse_model_json(value: str) -> dict[str, Any]:
    text = value.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise AgentBackendError("Storyboard response was not JSON")
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise AgentBackendError("Storyboard response was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise AgentBackendError("Storyboard response JSON was not an object")
    return parsed


def _normalize_storyboard_response(
    parsed: dict[str, Any],
    item: dict[str, Any],
    company_name: str,
    source: str,
    fallback_storyboard: list[dict[str, str]],
) -> dict[str, Any]:
    summary = _clip(str(parsed.get("summary_zh") or ""), 360)
    if not summary:
        summary = _fallback_signal_summary(item, company_name, source)

    raw_panels = parsed.get("panels")
    if not isinstance(raw_panels, list):
        raw_panels = []

    panels: list[dict[str, str]] = []
    for index in range(3):
        fallback = fallback_storyboard[index] if index < len(fallback_storyboard) else {}
        raw_panel = raw_panels[index] if index < len(raw_panels) and isinstance(raw_panels[index], dict) else {}
        label = str(raw_panel.get("label") or fallback.get("label") or f"{index + 1:02d}")
        title = _clip(str(raw_panel.get("title") or fallback.get("title") or "分镜"), 32)
        text = _clip(str(raw_panel.get("text") or fallback.get("text") or summary), 220)
        dialogue = _clip(str(raw_panel.get("dialogue") or fallback.get("dialogue") or title), 18)
        panels.append(
            {
                "label": label,
                "title": title,
                "text": text,
                "dialogue": dialogue,
            }
        )
    return {"summary_zh": summary, "panels": panels}


def _image_url_from_response(data: dict[str, Any]) -> str:
    items = data.get("data")
    if not isinstance(items, list) or not items:
        return ""
    first = items[0]
    if not isinstance(first, dict):
        return ""
    return str(first.get("url") or first.get("b64_json") or "")


def _image_extension(url: str, content_type: str | None) -> str:
    if content_type:
        normalized = content_type.split(";")[0].strip().lower()
        if normalized == "image/png":
            return ".png"
        if normalized == "image/webp":
            return ".webp"
        if normalized in {"image/jpeg", "image/jpg"}:
            return ".jpg"
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ".jpg"


def _resize_cached_image(path: Path) -> str:
    width = _int_env(ARK_IMAGE_CACHE_WIDTH_ENV, DEFAULT_CACHE_WIDTH)
    height = _int_env(ARK_IMAGE_CACHE_HEIGHT_ENV, DEFAULT_CACHE_HEIGHT)
    if width <= 0 or height <= 0:
        return ""
    sips = shutil.which("sips")
    if not sips:
        return ""
    try:
        result = subprocess.run(
            [sips, "-z", str(height), str(width), str(path)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return f"{width}x{height}"


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def _local_time(value: str | None, timezone_name: str) -> str:
    if not value:
        return "暂无"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return str(value)


def _clip(value: str, limit: int) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "..."

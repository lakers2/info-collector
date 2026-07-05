from __future__ import annotations

import html
import os
from dataclasses import dataclass
from datetime import date
from html import escape
import re
from textwrap import shorten
from typing import Any

from openai import OpenAI

from .config import OpenAIConfig
from .layers import APPLICATION_LAYER, MODEL_LAYER, annotate_layers, layer_counts


@dataclass(slots=True)
class ReportDraft:
    title: str
    overview: str
    body_markdown: str
    raw: dict[str, Any]


async def build_daily_report(
    *,
    report_date: date,
    items: list[dict[str, Any]],
    config: OpenAIConfig,
) -> ReportDraft:
    if not items:
        title = f"{report_date.isoformat()} 信息简报"
        body = (
            f"# {title}\n\n"
            "今天还没有采集到信息。可以先在导入页手动添加链接或文本，"
            "也可以在 `config.toml` 里启用 X、RSS、HF Papers 或 IMAP 来源。\n"
        )
        return ReportDraft(title=title, overview="今天还没有采集到信息。", body_markdown=body, raw={})

    items = annotate_layers(items)
    api_key = os.environ.get(config.api_key_env)
    if api_key:
        try:
            return await _build_with_openai(report_date=report_date, items=items, config=config, api_key=api_key)
        except Exception as exc:  # noqa: BLE001 - keep the daily run useful even if model calls fail.
            fallback = _build_offline(report_date, items)
            fallback.body_markdown += (
                "\n\n---\n\n"
                f"> OpenAI 摘要暂不可用（{type(exc).__name__}），已使用本地规则摘要。\n"
            )
            fallback.raw["openai_error"] = str(exc)
            return fallback
    return _build_offline(report_date, items)


async def _build_with_openai(
    *,
    report_date: date,
    items: list[dict[str, Any]],
    config: OpenAIConfig,
    api_key: str,
) -> ReportDraft:
    import asyncio

    prompt_items = _format_items(items[: config.max_items_per_report])
    system = (
        "你是一个信息分析助手，帮助用户每天阅读 AI/科技和投资信息。"
        "你要做高密度、低废话的中文日报。保留来源编号，不编造事实。"
        "对投资信息要标注不确定性，不提供个性化投资建议。"
    )
    user = f"""
请基于下面的原始信息，生成 {report_date.isoformat()} 的每日简报。

要求：
- 使用 Markdown。
- “今日总览”要让读者一眼知道今天具体发生了什么。每条都必须包含：谁发布/提出、具体事件或观点、它影响什么工作流/产品/市场、为什么值得看。不要只写方向口号，也不要只写“出现产品或功能更新”这类抽象判断。
- 主题明显偏应用层，应用层和模型层大约 8:2。应用层包括产品、工具、工作流、Agent 落地、编程/设计/企业采用；模型层只保留高信号论文、训练、评测、架构变化。
- 分区包含：AI/科技、投资/市场、值得细读、风险与待确认、来源索引。
- 每条结论后必须带来源编号，例如 [S3] 或 [S2][S5]。
- 合并重复信息，不要机械逐条复述。
- 不要直接截取、翻译或压缩原文。每条总结要说明：具体发生了什么、它影响什么工作流/产品/市场、为什么值得用户看。
- 明确区分事实、观点、传闻/待确认信息。
- 输出不要超过 1200 中文字。

原始信息：
{prompt_items}
""".strip()

    def call() -> str:
        client = OpenAI(api_key=api_key)
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.2,
        )
        return response.choices[0].message.content or ""

    body = await asyncio.to_thread(call)
    title = f"{report_date.isoformat()} 信息简报"
    overview = _first_section(body) or _overview_from_items(items)
    return ReportDraft(title=title, overview=overview, body_markdown=body, raw={"mode": "openai", "model": config.model})


def _build_offline(report_date: date, items: list[dict[str, Any]]) -> ReportDraft:
    title = f"{report_date.isoformat()} 信息简报"
    items = annotate_layers(items)
    indexed_items = [(idx, item) for idx, item in enumerate(items, start=1)]
    ai_topics = _cluster_items(indexed_items, AI_TOPICS, category="ai")
    other_topics = _cluster_items(indexed_items, OTHER_TOPICS, category="other")
    all_topics = ai_topics + other_topics

    lines = [f"# {title}", "", "## 今日总览"]
    counts = layer_counts(items)
    lines.append(
        f"- **今日结构**：主要看应用层，入报 {counts['application']} 条产品/工具/工作流，"
        f"{counts['model']} 条模型/论文。"
    )
    lines.append("- **筛选依据**：按热度、学习价值、影响面和跨来源共振综合排序；纯 demo、梗和缺少上下文的信息会降权或过滤。")
    overview_points = _overview_item_bullets(indexed_items, limit=10, include_media=True)
    overview_text_points = _overview_item_bullets(indexed_items, limit=6, include_media=False)
    for point in overview_points:
        lines.append(point)

    lines.extend(["", "## AI/科技"])
    _append_topic_section(lines, ai_topics)

    lines.extend(["", "## 值得细读"])
    for idx, item in _worth_reading(indexed_items):
        lines.append(f"- {_source_ref(idx)} {_linked_title(item)}：{_why_read(item)}")

    lines.extend(
        [
            "",
            "## 风险与待确认",
            "- 当前 OpenAI 摘要不可用时，本地规则会根据标题、正文和来源做主题归纳；它能减少堆叠，但不能替代原文判断。",
            "",
            "## 来源索引",
        ]
    )
    for idx, item in indexed_items[:40]:
        url = item.get("url")
        source = item.get("source_name") or item.get("source_id")
        title_text = item.get("title") or "(untitled)"
        if url:
            lines.append(f"- [S{idx}] [{title_text}]({url}) - {source}")
        else:
            lines.append(f"- [S{idx}] {title_text} - {source}")

    body = "\n".join(lines) + "\n"
    return ReportDraft(
        title=title,
        overview="\n".join(overview_text_points),
        body_markdown=body,
        raw={"mode": "offline", "topics": [topic["label"] for topic in all_topics], "ai_layer_counts": counts},
    )


AI_TOPICS = [
    {
        "label": "AI 产品与应用落地",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "app",
            "product",
            "workflow",
            "use case",
            "launch",
            "shipping",
            "tool",
            "startup",
            "应用",
            "产品",
            "工具",
            "工作流",
            "落地",
            "上线",
        ],
        "takeaway": "看哪些产品、工具和工作流真的开始被使用，而不是只看模型发布",
    },
    {
        "label": "Agent 工作流与自动化",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "agent",
            "agents",
            "workflow",
            "automation",
            "mcp",
            "browser",
            "computer-use",
            "task",
            "harness",
            "智能体",
            "自动化",
            "任务",
            "浏览器",
        ],
        "takeaway": "关注 Agent 是否接入真实任务、工具链和验证闭环",
    },
    {
        "label": "编程工具与开发者工作流",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "coding",
            "code",
            "developer",
            "ide",
            "cursor",
            "codex",
            "claude code",
            "devin",
            "replit",
            "github",
            "api",
            "sdk",
            "编程",
            "代码",
            "开发者",
        ],
        "takeaway": "开发者工具最容易验证效果，重点看效率提升和工作流迁移",
    },
    {
        "label": "设计、内容与创作工具",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "design",
            "content",
            "creative",
            "video",
            "image",
            "sora",
            "midjourney",
            "stable diffusion",
            "claude design",
            "comfyui",
            "设计",
            "内容",
            "创作",
            "视频",
            "图像",
        ],
        "takeaway": "重点看输出质量、迭代速度和人机协作方式有没有变化",
    },
    {
        "label": "企业采用与商业化",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "enterprise",
            "customer",
            "sales",
            "support",
            "pricing",
            "revenue",
            "adoption",
            "business",
            "企业",
            "客户",
            "商业化",
            "收入",
            "定价",
            "销售",
            "客服",
        ],
        "takeaway": "看 AI 是否从 demo 进入预算、客户和正式流程",
    },
    {
        "label": "搜索、知识与信息入口",
        "layer": APPLICATION_LAYER,
        "keywords": [
            "search",
            "rag",
            "knowledge",
            "perplexity",
            "browser",
            "answer",
            "retrieval",
            "搜索",
            "知识",
            "检索",
            "浏览器",
            "问答",
        ],
        "takeaway": "看 AI 如何改变信息获取、研究和决策流程",
    },
    {
        "label": "模型、论文与能力边界",
        "layer": MODEL_LAYER,
        "keywords": [
            "paper",
            "arxiv",
            "model",
            "training",
            "reasoning",
            "benchmark",
            "eval",
            "tokenizer",
            "attention",
            "reinforcement",
            "multimodal",
            "论文",
            "模型",
            "训练",
            "推理",
            "评测",
            "多模态",
        ],
        "takeaway": "只保留少量高信号研究，用来判断能力边界和应用可能性",
    },
]

INVESTMENT_TOPICS = [
    {
        "label": "宏观与利率",
        "keywords": ["fed", "rate", "inflation", "cpi", "macro", "yield", "treasury", "central bank"],
        "takeaway": "宏观线索主要影响风险偏好和估值折现，需要和市场价格变化交叉确认",
    },
    {
        "label": "公司与财报",
        "keywords": ["earnings", "revenue", "guidance", "margin", "stock", "shares", "company"],
        "takeaway": "公司层面的信息需要区分业绩事实、管理层指引和市场解读",
    },
    {
        "label": "AI 投资与半导体",
        "keywords": ["ai", "gpu", "chip", "semiconductor", "nvidia", "amd", "compute", "datacenter"],
        "takeaway": "AI 投资线仍围绕算力、芯片、数据中心和应用变现展开",
    },
    {
        "label": "加密与风险资产",
        "keywords": ["bitcoin", "btc", "ethereum", "crypto", "token", "defi", "stablecoin"],
        "takeaway": "加密资产相关信息波动性高，适合单独标注催化剂和风险",
    },
]

OTHER_TOPICS = [
    {
        "label": "其他值得关注",
        "keywords": [],
        "takeaway": "这些信息暂时不属于主要分类，但可能作为后续线索保留",
    }
]


def _append_topic_section(lines: list[str], topics: list[dict[str, Any]]) -> None:
    if not topics:
        lines.append("- 暂无。")
        return
    for topic in topics:
        lines.append(f"### {topic['label']}")
        lines.append(f"- {_topic_takeaway(topic)}")
        examples = topic["items"][:5]
        for idx, item in examples:
            lines.append(f"  - {_source_ref(idx)} {_linked_title(item)}：{_item_understanding(item)}")


def _cluster_items(
    indexed_items: list[tuple[int, dict[str, Any]]],
    definitions: list[dict[str, Any]],
    *,
    category: str,
) -> list[dict[str, Any]]:
    buckets: list[dict[str, Any]] = [{**definition, "items": []} for definition in definitions]
    fallback = buckets[-1] if category == "other" and buckets else None
    for idx, item in indexed_items:
        item_category = str(item.get("category") or "other")
        if item_category != category:
            continue
        text = _item_text(item)
        matched = False
        for bucket in buckets:
            layer = bucket.get("layer")
            if layer and item.get("ai_layer") and item.get("ai_layer") != layer:
                continue
            keywords = bucket.get("keywords", [])
            if keywords and any(keyword in text for keyword in keywords):
                bucket["items"].append((idx, item))
                matched = True
        if not matched:
            if fallback is not None:
                fallback["items"].append((idx, item))
            elif buckets:
                buckets[0]["items"].append((idx, item))
    topics = [bucket for bucket in buckets if bucket["items"]]
    topics.sort(key=lambda topic: (_topic_importance(topic), len(topic["items"])), reverse=True)
    return topics


def _overview_points(
    topics: list[dict[str, Any]],
    indexed_items: list[tuple[int, dict[str, Any]]],
) -> list[str]:
    points = [_topic_takeaway(topic, concise=True) for topic in topics[:4]]
    if points:
        return points
    return [_single_item_takeaway(idx, item) for idx, item in indexed_items[:4]]


def _overview_item_bullets(
    indexed_items: list[tuple[int, dict[str, Any]]],
    *,
    limit: int,
    include_media: bool = False,
) -> list[str]:
    selected: list[tuple[int, dict[str, Any]]] = []
    author_counts: dict[str, int] = {}
    model_count = 0
    for idx, item in indexed_items:
        if str(item.get("category") or "") != "ai":
            continue
        layer = item.get("ai_layer")
        if layer == MODEL_LAYER and model_count >= 2:
            continue
        author = str(item.get("author") or item.get("source_name") or item.get("source_id") or "")
        if author_counts.get(author, 0) >= 3:
            continue
        selected.append((idx, item))
        author_counts[author] = author_counts.get(author, 0) + 1
        if layer == MODEL_LAYER:
            model_count += 1
        if len(selected) >= limit:
            break
    return [_overview_item_bullet(idx, item, include_media=include_media) for idx, item in selected]


def _overview_item_bullet(idx: int, item: dict[str, Any], *, include_media: bool = False) -> str:
    headline = _item_headline(item)
    source = _source_label(item)
    event = _event_summary(item)
    insight = _item_understanding(item)
    media_note = "（原始 source 带图/视频）" if _item_media(item) else ""
    if event:
        line = f"- **{headline}**：{source} 这条讲的是：{event}。{insight}{media_note}。{_source_ref(idx)}"
    else:
        line = f"- **{headline}**：{source}，{insight}{media_note}。{_source_ref(idx)}"
    if include_media:
        inline_media = _inline_media_section(idx, item)
        if inline_media:
            return f"{line}\n\n{inline_media}"
    return line


def _event_summary(item: dict[str, Any]) -> str:
    content = _clean_event_text(str(item.get("content") or ""))
    title = _clean_event_text(str(item.get("title") or ""))
    if content and title and content.lower().startswith(title.lower()):
        value = content
    elif content and (not title or len(content) >= len(title)):
        value = content
    else:
        value = title
    if not value or value == "(untitled)":
        return ""
    return _trim_sentence(_first_event_clauses(value), width=180)


def _clean_event_text(value: str) -> str:
    value = html.unescape(value)
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"\bpic\.twitter\.com/\S+", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = value.strip(" -—:：。.!！?？；;、，,👇")
    return value


def _first_event_clauses(value: str) -> str:
    parts = [part.strip() for part in re.split(r"(?<=[。！？!?])\s+|(?<=[。！？!?])|(?<=\.)\s+", value) if part.strip()]
    if not parts:
        return value
    selected: list[str] = []
    length = 0
    for part in parts:
        selected.append(part)
        length += len(part)
        if length >= 110 or len(selected) >= 2:
            break
    return " ".join(selected)


def _item_topic_label(item: dict[str, Any]) -> str:
    text = _item_text(item)
    for topic in AI_TOPICS:
        layer = topic.get("layer")
        if layer and item.get("ai_layer") and item.get("ai_layer") != layer:
            continue
        if any(keyword in text for keyword in topic.get("keywords", [])):
            return str(topic["label"])
    return "AI 应用"


def _item_headline(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)
    if "qwen" in text and "fable" in text:
        return "Qwen / Fable 评测"
    if "software for x" in text and "ai for x" in text:
        return "AI for X"
    if "digital leverage" in text or "force multiplier" in text:
        return "AI 生产力观点"
    if "closed-source" in text and "open-source" in text:
        return "开源 AI 路线"
    if "claude design" in text and ("desktop" in text or "harness" in text):
        return "Claude Design 集成"
    if "claude design" in text and "codex" in text:
        return "Claude Design / Codex"
    if "fable" in text and ("one-shot" in text or "simulation" in text or "build me" in text):
        return "Fable 交互原型"
    if "googleaistudio" in text or "google ai studio" in text:
        return "Google AI Studio"
    if "token 资本" in text or "token capital" in text:
        return "Token 资本"
    if "anthropic" in text and any(keyword in text for keyword in ["bloomberg", "circuit", "dario", "内幕"]):
        return "Anthropic 路线"
    subject = _primary_subject(item)
    if subject:
        return subject
    return _item_topic_label(item)


def _item_understanding(item: dict[str, Any]) -> str:
    specific = _specific_understanding(item)
    if specific:
        return _trim_sentence(specific)
    if str(item.get("category") or "") == "investment":
        return _investment_understanding(item)
    if item.get("ai_layer") == MODEL_LAYER or str(item.get("source_id") or "") == "hf_papers":
        return _model_understanding(item)
    if str(item.get("category") or "") == "ai":
        return _application_understanding(item)
    return _trim_sentence("这条信息暂时不在主要分类里，适合作为后续观察线索保留")


def _specific_understanding(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)

    if "悬赏任务市场" in text or "猪八戒" in text:
        return "出现面向 AI Agent 的任务悬赏/外包市场，信号在于复杂任务开始被拆成可发布、可竞价、可验收的工作单元"
    if "lovable" in text and ("高效团队" in text or "team" in text):
        return "总结 Lovable 这类 AI 应用团队的协作经验，重点看小团队如何把 AI 嵌进产品、设计和迭代流程"
    if "self-evolving multi-agent systems" in text or "decentralized memory" in text:
        return "关注多 Agent 系统用去中心化记忆自我演进，重点是长期协作时记忆如何共享、更新和避免混乱"
    if "googleaistudio" in text or "google ai studio" in text:
        return "把 Google AI Studio 定位成低摩擦的 AI 应用开发入口，先降低个人构建成本，再延伸到企业业务流程"
    if "closed-source" in text and "open-source" in text:
        return "把 AI 未来拆成封闭集中和开源共建两条路，重点是生态权力、参与机会和开发者拥有感"
    if "fable" in text and ("one-shot" in text or "build me a cool simulation" in text or "simulation" in text):
        return "展示 Fable 能用一句需求生成可交互模拟 demo；重点不是 prompt 本身，而是创作型 AI 从想法到可演示产品的速度"
    if "rebuilding companies" in text and "ai agents" in text:
        return "提醒围绕 AI Agent 重建公司还没有成熟方法；真正问题是组织、流程和竞争优势怎么被重构"
    if "anthropic" in text and "预测" in text:
        return "复盘此前对 Anthropic 路线的预测，价值在于对照当前事件验证判断，而不是独立的新产品发布"
    if "qwen" in text and "fable" in text:
        return "提到小模型在特定框架/评测中挑战 Fable 5；这是能力评测线索，但需要确认 benchmark 是否对应真实体验"
    if "private evals" in text:
        return "强调私有评测要衡量真实业务结果，而不是只看公开榜单分数；这是应用落地的验收思路"
    if "won’t beat fable" in text or "won't beat fable" in text or "worse models" in text:
        return "提醒高分 benchmark 不等于真实产品胜出，多个弱模型拼接可能只是在特定评测上占优"
    if "fable being down" in text or "toast" in text:
        return "Fable 下线/中断引发社区对 Claude Code 产物的观察，更像产品可用性和生态反应信号"
    if "digital leverage" in text or "force multiplier" in text:
        return "把近期 AI 理解为数字杠杆：有明确方向和人类流程才有用，单独堆模型不等于生产力"
    if "software for x" in text and "ai for x" in text:
        return "判断垂直软件公司有机会自然延伸到“AI for X”，因为它们已有领域知识、客户和反馈回路"
    if "token 资本" in text or "token capital" in text:
        return "把 AI 调用、自动化能力和算力视作企业新资产；公司未来可能要同时经营人力资本和 Token 资本"
    if "extend.md" in text or "baoyu-skills" in text:
        return "用技能配置案例提醒：Agent 个性化不能只依赖一段 Markdown，更需要结构化设置和可验证的读取方式"
    if ("怎么验证" in text or "验证" in text or "verify" in text) and "agent" in text:
        return "提醒给 Agent 派任务时要同时给验收方法，重点是把执行闭环从人工盯过程转向结果验证"
    if "设计系统" in text and ("agent" in text or "ai" in text):
        return "把 AI 辅助设计的关键放在设计系统上：少手调字号颜色，多把修改沉淀成可复用规范"
    if "gpt 3.5" in text and "gpt-4" in text:
        return "提醒“让模型假装更强”的提示词不会带来真实能力跃迁，核心差异仍是底层模型能力"
    if "claude design" in text and ("desktop" in text or "harness" in text):
        return "判断 Claude Design 这类 Harness 可能并入主应用，应用层差异会从独立工具转向插件和工作流集成"
    if "claude design" in text and "codex" in text:
        return "讨论 Codex 是否该补上类似 Claude Design 的设计型 Agent；核心信号是自然语言生成交互原型正在变成常用工作流"
    if "claude design" in text and ("字幕" in text or "代码" in text or "更新设计" in text):
        return "用真实小工具迭代案例说明 Claude Design 已能参与 UI 和代码调整，价值在进入产品迭代而不是只产静态图"
    if "claude design" in text and ("简历" in text or "resume" in text):
        return "把 Claude Design 用到简历生成这类明确场景，说明设计型 Agent 短期价值更像可复用任务模板"
    if "anthropic" in text and any(keyword in text for keyword in ["bloomberg", "circuit", "dario", "内幕", "上市前夕"]):
        return "这是 Anthropic 商业化前夜的背景线索，重点看安全叙事、权力结构、就业冲击和芯片政策立场"
    if "from agi to asi" in text or ("deepmind" in text and "agi" in text and "asi" in text):
        return "梳理 DeepMind 对 AGI 到 ASI 的定义和路径，更偏能力边界与治理讨论，不是产品发布"
    if "one ai model is used" in text and ("deepmind" in text or "model" in text):
        return "关注用一个模型辅助或评估另一个模型的研究方向，可能影响多模型协作和自动评审流程"
    if "open-source ai" in text and "participate" in text:
        return "强调开源 AI 让更多人参与、拥有和构建，是对封闭 API 生态的一种路线选择"
    return ""


def _application_understanding(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)
    subject = _primary_subject(item) or "这条应用层线索"
    subject_prefix = "" if subject == "这条应用层线索" else f"{subject} "
    if any(keyword in text for keyword in ["launch", "released", "announced", "发布", "推出", "上线", "adds"]):
        return _trim_sentence(f"{subject_prefix}出现产品或功能更新，重点看它是否降低真实工作流里的使用成本")
    if any(keyword in text for keyword in ["demo", "showcase", "生成", "prototype", "原型", "演示"]):
        return _trim_sentence(f"{subject_prefix}被用来演示从自然语言到可交互结果的流程，重点看生成结果能否直接进入工作流")
    if any(keyword in text for keyword in ["agent", "agents", "workflow", "automation", "智能体", "工作流", "自动化"]):
        return _trim_sentence(f"{subject_prefix}指向 Agent/工作流落地，关键不是模型名，而是任务、工具调用和验收闭环能否跑通")
    if any(keyword in text for keyword in ["design", "creative", "video", "image", "content", "设计", "创作", "视频", "图像"]):
        return _trim_sentence(f"{subject_prefix}属于创作或设计工具信号，重点看输出质量、可编辑性和人机协作方式是否变好")
    if any(keyword in text for keyword in ["enterprise", "business", "customer", "adoption", "企业", "客户", "商业化"]):
        return _trim_sentence(f"{subject_prefix}更偏企业采用线索，重点看它是否进入预算、客户流程和正式业务指标")
    return _trim_sentence(f"{subject_prefix or '这条信息'}是应用层观察点，重点看它能否把模型能力转成可验证、可重复的日常工作流")


def _model_understanding(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)
    for keyword, summary in MODEL_SUMMARY_RULES:
        if keyword in text:
            return _trim_sentence(summary)
    title = _clean_title(str(item.get("title") or ""))
    if any(keyword in text for keyword in ["benchmark", "bench", "eval", "evaluation", "评测"]):
        return _trim_sentence(f"{title} 更像评测/基准工作，用来判断模型或 Agent 在复杂任务里的真实能力边界")
    if any(keyword in text for keyword in ["attention", "decoding", "tokenizer", "routing", "inference", "注意力", "推理"]):
        return _trim_sentence(f"{title} 偏模型效率或架构优化，重点看能否降低推理成本或提升长上下文处理能力")
    if any(keyword in text for keyword in ["agent", "agents", "search", "memory", "environment"]):
        return _trim_sentence(f"{title} 关注 Agent 的长期任务、搜索或记忆能力，和应用层自动化有潜在连接")
    if any(keyword in text for keyword in ["video", "image", "visual", "multimodal", "vision", "多模态", "图像", "视频"]):
        return _trim_sentence(f"{title} 关注多模态生成/理解，可能影响视频、图像或视觉任务应用")
    return _trim_sentence(f"{title} 是模型/论文线索，适合用来跟踪能力边界，但需要继续看实验设定和复现情况")


def _investment_understanding(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)
    if any(keyword in text for keyword in ["earnings", "revenue", "guidance", "margin", "财报", "收入", "指引"]):
        return "这是公司基本面线索，需要区分业绩事实、管理层指引和市场解读"
    if any(keyword in text for keyword in ["fed", "rate", "inflation", "cpi", "yield", "利率", "通胀"]):
        return "这是宏观/利率线索，主要影响风险偏好和估值折现，需要和价格走势交叉确认"
    if any(keyword in text for keyword in ["gpu", "chip", "semiconductor", "nvidia", "amd", "算力", "芯片"]):
        return "这是 AI 算力链线索，重点看需求、供给和资本开支是否继续匹配"
    return "这是投资观察线索，需要回到原文确认事实、立场和潜在利益相关方"


MODEL_SUMMARY_RULES = [
    ("evoarena", "提出跟踪 Agent 记忆随环境变化而演进的评测思路，重点是长期任务里记忆更新是否可靠"),
    ("minimax sparse attention", "讨论稀疏注意力以扩展上下文和降低计算成本，属于模型效率方向"),
    ("weavebench", "提出面向长程真实任务的 Computer-use Agent 基准，用来观察 Agent 跨网页/桌面界面执行任务的稳定性"),
    ("spatialclaw", "为空间推理 Agent 重新设计动作接口，关注视觉/空间任务能不能被更可靠地操作"),
    ("maxproof", "用生成器-验证器强化学习和测试时扩展来推进数学证明，偏高难推理能力"),
    ("interleavethinker", "训练模型在思考和生成之间交错推进，关注 Agent 长任务里的中间状态管理"),
    ("robust-u1", "关注多模态模型面对受损视觉内容时能否自我恢复，提高真实视觉输入下的鲁棒性"),
    ("fort-searcher", "合成更难走捷径的搜索任务来训练 Deep Search Agent，目标是提升真实检索和推理能力"),
    ("labvla", "把视觉-语言-动作模型落到科学实验室场景，连接机器人/实验自动化应用"),
    ("via-sd", "用模型内部路由做 speculative decoding 验证，重点是提升推理速度同时控制错误"),
    ("hydra-x", "探索统一多模态模型和视觉 tokenizer，关注图像/视频等输入如何被更好纳入同一模型"),
    ("n-grpo", "改进强化学习优化方式，尝试用 embedding 邻近混合提升策略学习稳定性"),
    ("tree-seeker", "把 trial、error、return 做成树状深度搜索，关注复杂问题里的搜索式推理能力"),
    ("harnessbridge", "为 LLM Agent Harness 设计可学习的双向控制器，目标是让模型和工具运行环境协同更顺"),
]


KNOWN_SUBJECTS = [
    ("Google AI Studio", ["googleaistudio", "google ai studio", "ai studio"]),
    ("Cursor", ["cursor"]),
    ("Claude Design", ["claude design"]),
    ("Claude Code", ["claude code"]),
    ("Claude Desktop", ["claude desktop"]),
    ("Codex", ["codex"]),
    ("Fable", ["fable"]),
    ("Anthropic", ["anthropic", "dario amodei", "amodei"]),
    ("Qwen", ["qwen"]),
    ("Hugging Face", ["hugging face"]),
    ("Open-source AI", ["open-source ai", "开源 ai", "开源AI"]),
    ("Computer-use Agent", ["computer-use", "computer use"]),
    ("Agent", ["agent", "agents", "智能体"]),
    ("设计系统", ["设计系统"]),
]


def _primary_subject(item: dict[str, Any]) -> str:
    text = _normalized_item_text(item)
    for label, keywords in KNOWN_SUBJECTS:
        if any(keyword.lower() in text for keyword in keywords):
            return label
    title = _clean_title(str(item.get("title") or ""))
    if ":" in title:
        prefix = title.split(":", 1)[0].strip()
        if 2 <= len(prefix) <= 40:
            return prefix
    return ""


def _source_label(item: dict[str, Any]) -> str:
    return str(item.get("author") or item.get("source_name") or item.get("source_id") or "source").strip()


def _normalized_item_text(item: dict[str, Any]) -> str:
    return _plain_item_text(item).lower()


def _plain_item_text(item: dict[str, Any]) -> str:
    value = " ".join(
        [
            str(item.get("title") or ""),
            str(item.get("content") or ""),
            str(item.get("author") or ""),
            str(item.get("source_name") or ""),
            str(item.get("source_id") or ""),
            " ".join(str(tag) for tag in item.get("tags", []) if tag),
        ]
    )
    value = html.unescape(value)
    value = re.sub(r"https?://\S+", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _trim_sentence(value: str, *, width: int = 128) -> str:
    value = html.unescape(value)
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = value.rstrip("。.!！?？；; ")
    return shorten(value, width=width, placeholder="...")


def _topic_takeaway(topic: dict[str, Any], *, concise: bool = False) -> str:
    items: list[tuple[int, dict[str, Any]]] = topic["items"]
    refs = "".join(_source_ref(idx) for idx, _ in items[:5])
    if concise:
        return f"**{topic['label']}**：{topic['takeaway']}。{refs}"
    if len(items) == 1:
        idx, item = items[0]
        return f"**{topic['label']}**：{topic['takeaway']}。{_source_ref(idx)}"
    return f"**{topic['label']}**：{topic['takeaway']}。共 {len(items)} 条来源，重点看 {refs}"


def _single_item_takeaway(idx: int, item: dict[str, Any]) -> str:
    title = _short_title(item)
    category = str(item.get("category") or "other")
    if category == "investment":
        prefix = "投资线索"
    elif category == "ai":
        prefix = "AI/科技线索"
    else:
        prefix = "信息线索"
    return f"**{prefix}**：{title} 值得回看原文确认细节。{_source_ref(idx)}"


def _topic_importance(topic: dict[str, Any]) -> float:
    return sum(float(item.get("importance") or 0) for _, item in topic["items"])


def _worth_reading(indexed_items: list[tuple[int, dict[str, Any]]]) -> list[tuple[int, dict[str, Any]]]:
    with_urls = [entry for entry in indexed_items if entry[1].get("url")]
    return sorted(
        with_urls,
        key=lambda entry: (
            float(entry[1].get("report_score") or 0),
            float(entry[1].get("importance") or 0),
        ),
        reverse=True,
    )[:8]


def _source_ref(idx: int) -> str:
    return f"[S{idx}]"


def _linked_title(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "(untitled)")
    url = item.get("url")
    if url:
        return f"[{title}]({url})"
    return title


def _short_title(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "(untitled)")
    title = _clean_title(title)
    return shorten(title, width=72, placeholder="...")


def _clean_title(title: str) -> str:
    title = re.sub(r"https?://\S+", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title or "(untitled)"


def _why_read(item: dict[str, Any]) -> str:
    insight = _item_understanding(item)
    if _item_media(item):
        return f"{insight}；原文里有图表/视频，适合点开看具体效果。"
    if str(item.get("source_id") or "") == "hf_papers":
        return f"{insight}；适合点开看任务设定、实验指标和局限。"
    return f"{insight}；适合点开看上下文和证据。"


def _inline_media_section(idx: int, item: dict[str, Any]) -> str:
    cards = _media_cards([(idx, item)], limit=4)
    if not cards:
        return ""
    return '<div class="media-grid inline-media-grid">\n' + "\n".join(cards) + "\n</div>"


def _media_section(indexed_items: list[tuple[int, dict[str, Any]]]) -> str:
    cards = _media_cards(indexed_items, limit=6)
    if not cards:
        return ""
    return '<div class="media-grid">\n' + "\n".join(cards) + "\n</div>"


def _media_cards(indexed_items: list[tuple[int, dict[str, Any]]], *, limit: int) -> list[str]:
    cards: list[str] = []
    seen: set[str] = set()
    for idx, item in indexed_items:
        source_url = str(item.get("url") or "")
        for media in _item_media(item):
            image_url = str(media.get("url") or media.get("preview_image_url") or "")
            if not image_url or image_url in seen:
                continue
            seen.add(image_url)
            caption = f"{_source_ref(idx)} {item.get('author') or item.get('source_name') or item.get('source_id') or ''}"
            alt = str(media.get("alt_text") or item.get("title") or "source image")
            cards.append(
                "\n".join(
                    [
                        f'<a class="media-card" href="{escape(source_url or image_url)}" target="_blank" rel="noreferrer">',
                        f'  <img src="{escape(image_url)}" alt="{escape(alt)}" loading="lazy">',
                        f"  <span>{escape(caption.strip())}</span>",
                        "</a>",
                    ]
                )
            )
            if len(cards) >= limit:
                return cards
    return cards


def _item_media(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("raw_json") if isinstance(item.get("raw_json"), dict) else item.get("raw")
    if isinstance(raw, dict) and isinstance(raw.get("media"), list):
        return [media for media in raw["media"] if isinstance(media, dict)]
    return []


def _item_text(item: dict[str, Any]) -> str:
    return " ".join(
        [
            str(item.get("title") or ""),
            str(item.get("content") or ""),
            " ".join(str(tag) for tag in item.get("tags", []) if tag),
        ]
    ).lower()


def _item_line(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "(untitled)")
    source = item.get("source_name") or item.get("author") or item.get("source_id") or "source"
    url = item.get("url")
    content = shorten(" ".join(str(item.get("content") or "").split()), width=160, placeholder="...")
    label = f"**{title}**"
    if url:
        label = f"**[{title}]({url})**"
    if content and content != title:
        return f"{label} - {content}（{source}）"
    return f"{label}（{source}）"


def _format_items(items: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, item in enumerate(items, start=1):
        content = shorten(" ".join(str(item.get("content") or "").split()), width=1400, placeholder="...")
        media_urls = ", ".join(str(media.get("url") or media.get("preview_image_url")) for media in _item_media(item))
        blocks.append(
            "\n".join(
                [
                    f"[S{idx}]",
                    f"category: {item.get('category')}",
                    f"source: {item.get('source_name') or item.get('source_id')}",
                    f"author: {item.get('author') or ''}",
                    f"ai_layer: {item.get('ai_layer') or ''}",
                    f"title: {item.get('title')}",
                    f"url: {item.get('url') or ''}",
                    f"media: {media_urls}",
                    f"content: {content}",
                ]
            )
        )
    return "\n\n".join(blocks)


def _first_section(markdown: str) -> str:
    lines: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("## ") and lines:
            break
        if line.strip() and not line.startswith("# "):
            lines.append(line.strip())
    return "\n".join(lines[:10])


def _overview_from_items(items: list[dict[str, Any]]) -> str:
    if not items:
        return "暂无信息。"
    return "\n".join(f"- {item.get('title') or '(untitled)'}" for item in items[:6])

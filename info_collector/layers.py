from __future__ import annotations

import math
from typing import Any


APPLICATION_LAYER = "application"
MODEL_LAYER = "model"
DEFAULT_MIN_LEARNING_VALUE = 1

APPLICATION_KEYWORDS = [
    "app",
    "apps",
    "application",
    "product",
    "workflow",
    "automation",
    "agent",
    "agents",
    "coding agent",
    "copilot",
    "cursor",
    "replit",
    "devin",
    "codex",
    "claude code",
    "claude design",
    "google ai studio",
    "ai studio",
    "openrouter",
    "perplexity",
    "browser",
    "extension",
    "tool",
    "tools",
    "design",
    "content",
    "marketing",
    "sales",
    "support",
    "customer",
    "enterprise",
    "startup",
    "builder",
    "shipping",
    "launch",
    "use case",
    "api",
    "sdk",
    "mcp",
    "rag",
    "notebook",
    "ide",
    "应用",
    "产品",
    "工具",
    "工作流",
    "自动化",
    "智能体",
    "编程",
    "代码",
    "设计",
    "内容",
    "营销",
    "销售",
    "客服",
    "企业",
    "落地",
    "创业",
    "上线",
    "插件",
    "浏览器",
    "提示词",
]

MODEL_KEYWORDS = [
    "paper",
    "papers",
    "arxiv",
    "model",
    "models",
    "architecture",
    "training",
    "pretraining",
    "post-training",
    "fine-tuning",
    "finetune",
    "inference",
    "reasoning",
    "benchmark",
    "eval",
    "evaluation",
    "dataset",
    "tokenizer",
    "transformer",
    "attention",
    "rlhf",
    "grpo",
    "reinforcement",
    "multimodal",
    "diffusion",
    "vla",
    "weights",
    "论文",
    "模型",
    "训练",
    "微调",
    "推理",
    "评测",
    "数据集",
    "架构",
    "注意力",
    "强化学习",
    "多模态",
    "权重",
]

MODEL_HEAVY_SOURCES = {"hf_papers"}

HIGH_VALUE_SIGNALS = [
    "launch",
    "released",
    "announced",
    "adds",
    "new feature",
    "workflow",
    "use case",
    "case study",
    "benchmark",
    "eval",
    "evaluation",
    "paper",
    "research",
    "guide",
    "how to",
    "why",
    "framework",
    "method",
    "architecture",
    "customer",
    "enterprise",
    "adoption",
    "revenue",
    "pricing",
    "chances are",
    "force multiplier",
    "human in the loop",
    "domain expertise",
    "business model",
    "competitive",
    "发布",
    "推出",
    "上线",
    "更新",
    "功能",
    "工作流",
    "案例",
    "复盘",
    "方法",
    "教程",
    "经验",
    "框架",
    "评测",
    "基准",
    "论文",
    "研究",
    "核心论点",
    "为什么",
    "如何",
    "怎么",
    "验证",
    "企业",
    "客户",
    "商业化",
    "生产力",
    "杠杆",
    "判断",
    "趋势",
    "领域知识",
    "竞争优势",
]

LOW_VALUE_SIGNALS = [
    "one-shot prompt",
    "build me a cool",
    "cool simulation thing",
    "just a demo",
    "quick demo",
    "showcase",
    "toy demo",
    "playing with",
    "vibe",
    "toast",
    "lol",
    "纯 demo",
    "纯演示",
    "随手试",
    "玩了一下",
    "整活",
    "段子",
    "梗",
    "你现在信吗",
    "预测2026",
]

DEMO_SIGNALS = [
    "demo",
    "demonstration",
    "simulation",
    "prototype",
    "video",
    "演示",
    "展示",
    "模拟",
    "原型",
    "视频",
]

ANALYSIS_SIGNALS = [
    "because",
    "why",
    "approach",
    "strategy",
    "tradeoff",
    "risk",
    "outcomes",
    "evidence",
    "method",
    "since",
    "requires",
    "requires a human",
    "it will own",
    "原因",
    "方法",
    "策略",
    "取舍",
    "风险",
    "结果",
    "证据",
    "判断",
    "观点",
]

IMPACT_SIGNALS = [
    "launch",
    "released",
    "announced",
    "new feature",
    "api",
    "sdk",
    "pricing",
    "customer",
    "enterprise",
    "adoption",
    "benchmark",
    "eval",
    "open-source",
    "发布",
    "推出",
    "上线",
    "功能",
    "接口",
    "定价",
    "客户",
    "企业",
    "采用",
    "评测",
    "开源",
]

TOPIC_KEYWORDS = {
    "agent-workflow": ["agent", "agents", "智能体", "工作流", "automation", "自动化"],
    "ai-apps": ["app", "product", "应用", "产品", "工具", "落地"],
    "coding-tools": ["cursor", "codex", "claude code", "devin", "replit", "代码", "编程"],
    "design-tools": ["claude design", "lovable", "design", "设计", "原型"],
    "model-eval": ["benchmark", "eval", "evaluation", "评测", "基准"],
    "open-source-ai": ["open-source", "open source", "开源"],
    "enterprise-ai": ["enterprise", "business", "customer", "企业", "商业化", "客户"],
    "google-ai-studio": ["googleaistudio", "google ai studio", "ai studio"],
    "anthropic": ["anthropic", "claude", "dario", "amodei"],
    "fable": ["fable"],
    "qwen": ["qwen"],
    "token-capital": ["token 资本", "token capital"],
}


def classify_ai_layer(item: dict[str, Any]) -> str:
    if str(item.get("category") or "").lower() != "ai":
        return "other"
    tags = [str(tag).lower() for tag in item.get("tags", []) if tag]
    if APPLICATION_LAYER in tags or "application-layer" in tags:
        return APPLICATION_LAYER
    if MODEL_LAYER in tags or "model-layer" in tags:
        return MODEL_LAYER

    text = _item_text(item)
    app_score = _keyword_score(text, APPLICATION_KEYWORDS)
    model_score = _keyword_score(text, MODEL_KEYWORDS)
    source_id = str(item.get("source_id") or "")
    if source_id in MODEL_HEAVY_SOURCES:
        model_score += 3
    if app_score >= model_score:
        return APPLICATION_LAYER
    return MODEL_LAYER


def annotate_layers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    annotated: list[dict[str, Any]] = []
    for item in items:
        copy = dict(item)
        copy["ai_layer"] = classify_ai_layer(copy)
        annotated.append(copy)
    return annotated


def score_report_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    annotated = annotate_layers(items)
    topic_stats = _topic_stats(annotated)
    scored: list[dict[str, Any]] = []
    for item in annotated:
        copy = dict(item)
        heat = _heat_score(copy)
        quality = _quality_score(copy)
        impact = _impact_score(copy)
        resonance = _resonance_score(copy, topic_stats)
        source = _source_score(copy)
        penalty = _low_value_penalty(copy)
        report_score = (
            0.28 * heat
            + 0.30 * quality
            + 0.24 * impact
            + 0.12 * resonance
            + 0.06 * source
            - penalty
        )
        copy["report_score"] = round(max(0.0, report_score), 4)
        copy["report_signals"] = {
            "heat": round(heat, 3),
            "quality": round(quality, 3),
            "impact": round(impact, 3),
            "resonance": round(resonance, 3),
            "source": round(source, 3),
            "penalty": round(penalty, 3),
            "learning_value": learning_value_score(copy),
            "topics": topic_keys(copy),
        }
        scored.append(copy)
    return sorted(scored, key=lambda item: (float(item.get("report_score") or 0), float(item.get("importance") or 0)), reverse=True)


def learning_value_score(item: dict[str, Any]) -> int:
    text = _item_text(item)
    score = 0

    if str(item.get("source_id") or "") in MODEL_HEAVY_SOURCES:
        score += 2
    if item.get("ai_layer") == MODEL_LAYER:
        score += 1
    if float(item.get("importance") or 0) >= 0.55:
        score += 1

    score += min(4, _keyword_score(text, HIGH_VALUE_SIGNALS))
    score += min(2, _keyword_score(text, ANALYSIS_SIGNALS))

    low_score = _keyword_score(text, LOW_VALUE_SIGNALS)
    demo_score = _keyword_score(text, DEMO_SIGNALS)
    score -= min(4, low_score * 2)

    if demo_score and not _keyword_score(text, HIGH_VALUE_SIGNALS + ANALYSIS_SIGNALS):
        score -= 2
    elif demo_score >= 2 and low_score:
        score -= 2

    return score


def has_learning_value(item: dict[str, Any], *, min_score: int = DEFAULT_MIN_LEARNING_VALUE) -> bool:
    return learning_value_score(item) >= min_score


def filter_learning_value(
    items: list[dict[str, Any]],
    *,
    min_score: int = DEFAULT_MIN_LEARNING_VALUE,
) -> list[dict[str, Any]]:
    return [item for item in items if has_learning_value(item, min_score=min_score)]


def select_report_items(
    items: list[dict[str, Any]],
    *,
    limit: int,
    application_ratio: float = 0.8,
) -> list[dict[str, Any]]:
    annotated = score_report_items(items)
    annotated = filter_learning_value(annotated)
    if limit <= 0:
        return []
    app_limit = max(0, round(limit * application_ratio))
    model_limit = max(0, limit - app_limit)

    application_items = [item for item in annotated if item.get("ai_layer") == APPLICATION_LAYER]
    model_items = [item for item in annotated if item.get("ai_layer") == MODEL_LAYER]
    other_items = [item for item in annotated if item.get("ai_layer") not in {APPLICATION_LAYER, MODEL_LAYER}]

    application_count = min(len(application_items), app_limit)
    dynamic_model_limit = int(application_count * (1 - application_ratio) / application_ratio + 1e-9)
    model_count = min(len(model_items), model_limit, dynamic_model_limit)
    application_count = min(len(application_items), limit - model_count)

    selected = _take(application_items, application_count) + _take(model_items, model_count)
    selected_keys = {_item_key(item) for item in selected}
    remainder = [
        item
        for item in [*application_items[application_count:], *other_items]
        if _item_key(item) not in selected_keys
    ]
    selected.extend(remainder[: max(0, limit - len(selected))])
    return selected[:limit]


def topic_keys(item: dict[str, Any]) -> list[str]:
    text = _item_text(item)
    keys: list[str] = []
    for key, keywords in TOPIC_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            keys.append(key)
    return keys


def layer_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {APPLICATION_LAYER: 0, MODEL_LAYER: 0, "other": 0}
    for item in items:
        layer = str(item.get("ai_layer") or classify_ai_layer(item))
        counts[layer if layer in counts else "other"] += 1
    return counts


def _keyword_score(text: str, keywords: list[str]) -> int:
    return sum(1 for keyword in keywords if keyword.lower() in text)


def _topic_stats(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for item in items:
        author = str(item.get("author") or item.get("source_name") or item.get("source_id") or "")
        for key in topic_keys(item):
            bucket = stats.setdefault(key, {"count": 0, "authors": set()})
            bucket["count"] += 1
            if author:
                bucket["authors"].add(author)
    return stats


def _heat_score(item: dict[str, Any]) -> float:
    raw = item.get("raw_json") if isinstance(item.get("raw_json"), dict) else item.get("raw")
    metrics = raw.get("public_metrics", {}) if isinstance(raw, dict) else {}
    collector = raw.get("collector", {}) if isinstance(raw, dict) else {}
    popularity = float(collector.get("popularity_score") or 0)
    if not popularity and isinstance(metrics, dict):
        popularity = (
            float(metrics.get("like_count") or 0)
            + float(metrics.get("retweet_count") or 0) * 2
            + float(metrics.get("quote_count") or 0) * 3
            + float(metrics.get("reply_count") or 0)
        )
    if popularity:
        return min(1.0, math.log1p(popularity) / math.log1p(2500))
    return min(1.0, max(0.0, float(item.get("importance") or 0)))


def _quality_score(item: dict[str, Any]) -> float:
    score = max(0, learning_value_score(item))
    return min(1.0, score / 8)


def _impact_score(item: dict[str, Any]) -> float:
    text = _item_text(item)
    signal_score = min(1.0, _keyword_score(text, IMPACT_SIGNALS) / 4)
    app_bonus = 0.12 if item.get("ai_layer") == APPLICATION_LAYER else 0
    model_bonus = 0.08 if item.get("ai_layer") == MODEL_LAYER and _keyword_score(text, ["benchmark", "eval", "评测"]) else 0
    return min(1.0, signal_score + app_bonus + model_bonus)


def _resonance_score(item: dict[str, Any], topic_stats: dict[str, dict[str, Any]]) -> float:
    scores: list[float] = []
    for key in topic_keys(item):
        bucket = topic_stats.get(key) or {}
        count = int(bucket.get("count") or 0)
        authors = bucket.get("authors") or set()
        author_count = len(authors) if isinstance(authors, set) else 0
        scores.append(min(1.0, max(0.0, (count - 1) * 0.15 + (author_count - 1) * 0.22)))
    return max(scores or [0.0])


def _source_score(item: dict[str, Any]) -> float:
    source_id = str(item.get("source_id") or "")
    if source_id == "x_ai":
        return 0.75
    if source_id in MODEL_HEAVY_SOURCES:
        return 0.55
    return 0.5


def _low_value_penalty(item: dict[str, Any]) -> float:
    text = _item_text(item)
    low_score = _keyword_score(text, LOW_VALUE_SIGNALS)
    demo_score = _keyword_score(text, DEMO_SIGNALS)
    if low_score and demo_score:
        return 0.25
    if low_score:
        return 0.15
    return 0.0


def _item_text(item: dict[str, Any]) -> str:
    return " ".join(
        [
            str(item.get("title") or ""),
            str(item.get("content") or ""),
            str(item.get("source_name") or ""),
            str(item.get("source_id") or ""),
            str(item.get("author") or ""),
            " ".join(str(tag) for tag in item.get("tags", []) if tag),
        ]
    ).lower()


def _take(items: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    return items[: max(0, count)]


def _item_key(item: dict[str, Any]) -> str:
    return str(item.get("unique_key") or item.get("external_id") or item.get("url") or item.get("title"))

from info_collector.agent_backend import _normalize_storyboard_response, _parse_model_json


def test_parse_model_json_accepts_fenced_json():
    parsed = _parse_model_json(
        """```json
{"summary_zh":"一句中文摘要","panels":[]}
```"""
    )

    assert parsed["summary_zh"] == "一句中文摘要"


def test_normalize_storyboard_response_fills_missing_panel_fields():
    fallback = [
        {"label": "01", "title": "发生了什么", "text": "默认画面", "dialogue": "默认对白"},
        {"label": "02", "title": "为什么重要", "text": "默认原因", "dialogue": "很重要"},
        {"label": "03", "title": "下一步观察", "text": "默认观察", "dialogue": "继续看"},
    ]

    normalized = _normalize_storyboard_response(
        {"summary_zh": "中文摘要", "panels": [{"text": "只给了画面说明"}]},
        {"title": "OpenAI signal", "content": "raw signal"},
        "OpenAI",
        "@source",
        fallback,
    )

    assert normalized["summary_zh"] == "中文摘要"
    assert normalized["panels"][0]["title"] == "发生了什么"
    assert normalized["panels"][0]["dialogue"] == "默认对白"
    assert normalized["panels"][1]["text"] == "默认原因"

from info_collector.layers import (
    APPLICATION_LAYER,
    MODEL_LAYER,
    classify_ai_layer,
    has_learning_value,
    learning_value_score,
    select_report_items,
    score_report_items,
)


def test_classify_ai_layer_prefers_application_tools():
    item = {
        "source_id": "x_ai",
        "category": "ai",
        "title": "Cursor adds a new coding agent workflow for enterprise teams",
        "content": "Developers can automate code review and release tasks.",
        "tags": ["x", "twitter", "ai"],
    }

    assert classify_ai_layer(item) == APPLICATION_LAYER


def test_hf_papers_are_model_layer_by_default():
    item = {
        "source_id": "hf_papers",
        "category": "ai",
        "title": "A new transformer benchmark paper",
        "content": "Training and evaluation results.",
        "tags": ["paper", "huggingface"],
    }

    assert classify_ai_layer(item) == MODEL_LAYER


def test_select_report_items_uses_application_model_ratio():
    application_items = [
        {"source_id": "x_ai", "category": "ai", "title": f"AI app product {index}", "content": "workflow"}
        for index in range(8)
    ]
    model_items = [
        {"source_id": "hf_papers", "category": "ai", "title": f"model paper {index}", "content": "training"}
        for index in range(8)
    ]

    selected = select_report_items([*application_items, *model_items], limit=10, application_ratio=0.8)
    layers = [item["ai_layer"] for item in selected]

    assert layers.count(APPLICATION_LAYER) == 8
    assert layers.count(MODEL_LAYER) == 2


def test_select_report_items_does_not_overfill_with_model_items():
    application_items = [
        {"source_id": "x_ai", "category": "ai", "title": f"AI app product {index}", "content": "workflow"}
        for index in range(2)
    ]
    model_items = [
        {"source_id": "hf_papers", "category": "ai", "title": f"model paper {index}", "content": "training"}
        for index in range(20)
    ]

    selected = select_report_items([*application_items, *model_items], limit=10, application_ratio=0.8)
    layers = [item["ai_layer"] for item in selected]

    assert len(selected) == 2
    assert layers.count(APPLICATION_LAYER) == 2
    assert layers.count(MODEL_LAYER) == 0


def test_low_value_demo_is_filtered_from_report_items():
    demo_item = {
        "source_id": "x_ai",
        "category": "ai",
        "title": 'Final one-shot prompt: "build me a cool simulation thing"',
        "content": "A quick demo video showing a toy simulation.",
        "author": "@demo",
        "importance": 0.8,
        "tags": ["prompt", "ai"],
    }
    workflow_item = {
        "source_id": "x_ai",
        "category": "ai",
        "title": "Cursor released a new coding agent workflow",
        "content": "The update adds verification for code review and release tasks.",
        "author": "@cursor",
        "importance": 0.6,
        "tags": ["workflow", "ai"],
    }

    selected = select_report_items([demo_item, workflow_item], limit=5, application_ratio=0.8)

    assert learning_value_score(demo_item) < learning_value_score(workflow_item)
    assert not has_learning_value(demo_item)
    assert has_learning_value(workflow_item)
    assert [item["title"] for item in selected] == [workflow_item["title"]]


def test_learning_filter_keeps_analytical_ai_viewpoints():
    viewpoint = {
        "source_id": "x_ai",
        "category": "ai",
        "title": 'If your company owned "software for X", chances are it will own "AI for X" as well',
        "content": "It has the domain expertise and human workflow needed to make the AI useful.",
        "author": "@fchollet",
        "importance": 0.5,
        "tags": ["ai"],
    }

    assert has_learning_value(viewpoint)


def test_report_scoring_combines_heat_quality_and_resonance():
    important = {
        "source_id": "x_ai",
        "category": "ai",
        "title": "Cursor released a new coding agent workflow for enterprise teams",
        "content": "The launch adds verification for code review and release tasks.",
        "author": "@builder",
        "importance": 0.5,
        "tags": ["ai", "workflow"],
        "raw_json": {
            "collector": {"popularity_score": 900},
            "public_metrics": {"like_count": 500, "retweet_count": 80, "quote_count": 20, "reply_count": 40},
        },
    }
    corroborating = {
        "source_id": "x_ai",
        "category": "ai",
        "title": "A second view on coding agent workflow adoption",
        "content": "Enterprise teams are adopting agent workflow verification.",
        "author": "@analyst",
        "importance": 0.4,
        "tags": ["ai", "workflow"],
    }
    weak_demo = {
        "source_id": "x_ai",
        "category": "ai",
        "title": 'Final one-shot prompt: "build me a cool simulation thing"',
        "content": "A quick demo video showing a toy simulation.",
        "author": "@demo",
        "importance": 0.9,
        "tags": ["prompt", "ai"],
        "raw_json": {"collector": {"popularity_score": 1500}},
    }

    scored = score_report_items([weak_demo, corroborating, important])
    by_title = {item["title"]: item for item in scored}

    assert scored[0]["title"] == important["title"]
    assert by_title[important["title"]]["report_signals"]["resonance"] > 0
    assert by_title[important["title"]]["report_score"] > by_title[weak_demo["title"]]["report_score"]

from datetime import date

from info_collector.summarizer import _build_offline


def test_offline_report_summarizes_by_topic_with_sources():
    report = _build_offline(
        date(2026, 6, 14),
        [
            {
                "source_id": "x_ai",
                "source_name": "X AI",
                "category": "ai",
                "title": "Cursor adds a new coding agent workflow",
                "content": "Developers can automate code review and release tasks.",
                "url": "https://example.com/cursor",
                "importance": 0.8,
                "raw_json": {
                    "media": [
                        {
                            "type": "photo",
                            "url": "https://example.com/chart.jpg",
                            "alt_text": "workflow chart",
                        }
                    ]
                },
            },
            {
                "source_id": "hf",
                "source_name": "HF",
                "category": "ai",
                "title": "TreeSeeker: Tree-Structured Trial, Error, and Return in Deep Search",
                "content": "Tree-structured search for agent reasoning paper.",
                "url": "https://example.com/tree",
                "importance": 0.7,
            },
        ],
    )

    assert "编程工具与开发者工作流" in report.body_markdown
    assert "今日结构" in report.body_markdown
    assert "overview-card" not in report.body_markdown
    assert "Cursor adds a new coding agent workflow" in report.body_markdown
    assert "Cursor 出现产品或功能更新" in report.body_markdown
    assert "降低真实工作流里的使用成本" in report.body_markdown
    assert "这条讲的是" in report.overview
    assert "Developers can automate code review and release tasks" in report.overview
    assert "media-grid" not in report.overview
    assert "长期任务、搜索或记忆能力" in report.body_markdown
    assert "代表线索包括" not in report.body_markdown
    assert "## 投资/市场" not in report.body_markdown
    assert "不构成投资建议" not in report.body_markdown
    assert "原始图表/图片" not in report.body_markdown
    assert "inline-media-grid" in report.body_markdown
    assert "https://example.com/chart.jpg" in report.body_markdown
    assert "[S1]" in report.body_markdown
    assert "[S2]" in report.body_markdown
    assert "来源索引" in report.body_markdown

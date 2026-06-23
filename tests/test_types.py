from info_collector.types import CollectedItem


def test_unique_key_prefers_external_id():
    item = CollectedItem(
        source_id="x_ai",
        kind="x_timeline",
        category="ai",
        title="hello",
        content="world",
        external_id="123",
    )

    assert item.unique_key == "x_ai:123"


def test_unique_key_uses_url_when_no_external_id():
    item = CollectedItem(
        source_id="manual",
        kind="manual",
        category="other",
        title="hello",
        content="world",
        url="https://example.com/a",
    )

    assert item.unique_key == "url:https://example.com/a"


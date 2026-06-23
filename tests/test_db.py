from datetime import datetime, timedelta, timezone

from info_collector.config import SourceConfig
from info_collector.db import Database
from info_collector.types import CollectedItem


def test_insert_item_deduplicates(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    item = CollectedItem(
        source_id="manual",
        kind="manual",
        category="ai",
        title="A title",
        content="A body",
        url="https://example.com",
    )

    assert db.insert_item(item) is True
    assert db.insert_item(item) is False
    assert db.stats()["total_items"] == 1


def test_update_item_metadata_refreshes_raw_json(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="x_ai", kind="x_timeline", name="X AI")])
    item = CollectedItem(
        source_id="x_ai",
        kind="x_timeline",
        category="ai",
        title="A tweet",
        content="AI app",
        external_id="tweet-1",
        raw={"media": []},
        tags=["x"],
    )
    updated = CollectedItem(
        source_id="x_ai",
        kind="x_timeline",
        category="ai",
        title="A tweet",
        content="AI app",
        external_id="tweet-1",
        raw={"media": [{"url": "https://example.com/chart.jpg"}]},
        tags=["x", "ai"],
        importance=0.9,
    )

    assert db.insert_item(item) is True
    db.update_item_metadata(updated)

    row = db.list_items(source_id="x_ai", limit=1)[0]
    assert row["raw_json"]["media"][0]["url"] == "https://example.com/chart.jpg"
    assert row["tags"] == ["x", "ai"]


def test_list_items_search(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="Vector database news",
            content="Embeddings and retrieval are improving.",
        )
    )

    rows = db.list_items(query="Embeddings")

    assert len(rows) == 1
    assert rows[0]["title"] == "Vector database news"


def test_list_items_since_filters_old_items(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    now = datetime(2026, 6, 14, 9, 0, tzinfo=timezone.utc)
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="Old item",
            content="older than the report window",
            collected_at=now - timedelta(hours=30),
        )
    )
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="Fresh item",
            content="inside the report window",
            collected_at=now - timedelta(hours=2),
        )
    )

    rows = db.list_items(since=now - timedelta(hours=24))

    assert [row["title"] for row in rows] == ["Fresh item"]

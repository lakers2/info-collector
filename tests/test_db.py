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


def test_swipe_cards_exclude_seen_items(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="OpenAI launches a product",
            content="new launch",
        )
    )
    item = db.list_items(limit=1)[0]

    assert [row["id"] for row in db.list_swipe_cards(limit=10)] == [item["id"]]

    db.record_item_swipe(item_id=item["id"], decision="skipped")

    assert db.list_swipe_cards(limit=10) == []


def test_company_match_upsert_tracks_updates_without_duplicate_company(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    for title in ["OpenAI ships first signal", "OpenAI ships second signal"]:
        db.insert_item(
            CollectedItem(
                source_id="manual",
                kind="manual",
                category="ai",
                title=title,
                content=title,
            )
        )
    first, second = list(reversed(db.list_items(limit=2)))

    assert db.upsert_company_match(
        company_key="openai",
        company_name="OpenAI",
        item_id=first["id"],
        summary="first",
    ) is True
    assert db.upsert_company_match(
        company_key="openai",
        company_name="OpenAI",
        item_id=second["id"],
        summary="second",
    ) is False

    matches = db.list_company_matches(limit=10)
    profile = db.get_company_profile("openai")

    assert len(matches) == 1
    assert matches[0]["item_count"] == 2
    assert profile is not None
    assert [item["title"] for item in profile["items"]] == [
        "OpenAI ships second signal",
        "OpenAI ships first signal",
    ]


def test_create_comic_image_job_records_pending_provider_task(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="OpenAI comic signal",
            content="A signal that should become a comic panel.",
        )
    )
    item = db.list_items(limit=1)[0]

    job = db.create_comic_image_job(
        item_id=item["id"],
        company_key="openai",
        prompt="three panel comic prompt",
        provider="pending_text_to_image_api",
    )
    latest = db.latest_comic_image_job(item["id"])

    assert job["status"] == "waiting_for_provider"
    assert job["provider"] == "pending_text_to_image_api"
    assert latest is not None
    assert latest["prompt"] == "three panel comic prompt"

    completed = db.update_comic_image_job(
        int(job["id"]),
        status="completed",
        result={"images": [{"url": "https://example.com/panel-1.png"}]},
    )

    assert completed["status"] == "completed"
    assert completed["result_json"]["images"][0]["url"] == "https://example.com/panel-1.png"


def test_company_chat_messages_and_profile_notes_are_returned_in_profile(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.init()
    db.sync_sources([SourceConfig(id="manual", kind="manual", name="Manual")])
    db.insert_item(
        CollectedItem(
            source_id="manual",
            kind="manual",
            category="ai",
            title="Mistral enterprise signal",
            content="Enterprise customers are adopting the model.",
        )
    )
    item = db.list_items(limit=1)[0]
    db.upsert_company_match(
        company_key="mistral-ai",
        company_name="Mistral AI",
        item_id=item["id"],
        summary="initial",
    )

    db.add_company_chat_message(
        company_key="mistral-ai",
        role="user",
        content="What changed?",
        provider="user",
    )
    db.add_company_chat_message(
        company_key="mistral-ai",
        role="assistant",
        content="Enterprise positioning became clearer.",
        provider="ark",
    )
    db.add_company_profile_note(
        company_key="mistral-ai",
        title="Enterprise positioning",
        body="Enterprise positioning became clearer.",
        source="ark",
    )

    profile = db.get_company_profile("mistral-ai")

    assert profile is not None
    assert [message["role"] for message in profile["messages"]] == ["user", "assistant"]
    assert profile["notes"][0]["title"] == "Enterprise positioning"
    assert profile["summary"] == "Enterprise positioning became clearer."

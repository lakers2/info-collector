from datetime import datetime, timezone

from info_collector.account_rotation import ensure_twitter_pool, run_weekly_twitter_rotation, with_rotation_accounts
from info_collector.config import AppConfig, Settings, SourceConfig, TwitterRotationConfig
from info_collector.db import Database
from info_collector.types import CollectedItem


def test_rotation_promotes_candidates_to_target(tmp_path):
    settings = _settings(tmp_path, active=["seed_a", "seed_b"], candidates=["cand_a", "cand_b", "cand_c"], target=4)
    db = Database(settings.app.database_path)

    result = run_weekly_twitter_rotation(settings, db)

    assert result.active_count == 4
    assert len(result.promoted) == 2
    assert set(db.active_twitter_accounts(limit=10)) == {"seed_a", "seed_b", "cand_a", "cand_b"}


def test_initial_fill_does_not_immediately_pause_new_accounts(tmp_path):
    settings = _settings(tmp_path, active=["seed_a"], candidates=["cand_a", "cand_b"], target=2)
    settings.twitter_rotation.weekly_swap_limit = 5
    db = Database(settings.app.database_path)

    result = run_weekly_twitter_rotation(settings, db)

    assert result.active_count == 2
    assert result.promoted == ["cand_a"]
    assert result.paused == []


def test_rotation_discovers_candidates_from_mentions(tmp_path):
    settings = _settings(tmp_path, active=["seed_a"], candidates=[], target=2)
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    db.insert_item(
        CollectedItem(
            source_id="x_ai",
            kind="x_timeline",
            category="ai",
            title="AI mention",
            content="cc @new_ai_person",
            author="@seed_a",
            external_id="1",
            published_at=datetime.now(timezone.utc),
            raw={
                "entities": {"mentions": [{"username": "new_ai_person"}]},
                "collector": {"popularity_score": 30},
            },
            tags=["x", "twitter", "ai"],
        )
    )

    result = run_weekly_twitter_rotation(settings, db)

    accounts = db.list_twitter_accounts(limit=10)
    assert result.discovered == 1
    assert any(account["username"] == "new_ai_person" for account in accounts)


def test_collection_source_uses_active_pool(tmp_path):
    settings = _settings(tmp_path, active=["seed_a"], candidates=["cand_a"], target=2)
    db = Database(settings.app.database_path)
    db.init()
    db.sync_sources(settings.sources)
    ensure_twitter_pool(db, settings)
    db.set_twitter_account_status("cand_a", "active", reason="test")

    source = with_rotation_accounts(db, settings, settings.sources[0])

    assert set(source.options["accounts"]) == {"seed_a", "cand_a"}


def _settings(tmp_path, *, active: list[str], candidates: list[str], target: int) -> Settings:
    return Settings(
        app=AppConfig(
            data_dir=tmp_path / "data",
            reports_dir=tmp_path / "reports",
            database_path=tmp_path / "data" / "test.sqlite3",
        ),
        twitter_rotation=TwitterRotationConfig(
            enabled=True,
            target_active=target,
            weekly_swap_limit=0,
            candidate_accounts=candidates,
        ),
        sources=[
            SourceConfig(
                id="x_ai",
                kind="x_timeline",
                name="X AI",
                category="ai",
                options={"accounts": active},
            )
        ],
    )

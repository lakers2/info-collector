from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import SourceConfig
from .types import CollectedItem, json_dumps


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for key in ("raw_json", "tags", "config_json", "result_json"):
        if key in data and data[key]:
            try:
                data[key] = json.loads(data[key])
            except json.JSONDecodeError:
                pass
    return data


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'other',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    last_success_at TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    unique_key TEXT NOT NULL UNIQUE,
                    source_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'other',
                    title TEXT NOT NULL,
                    author TEXT,
                    url TEXT,
                    external_id TEXT,
                    content TEXT NOT NULL,
                    summary TEXT,
                    importance REAL NOT NULL DEFAULT 0,
                    tags TEXT NOT NULL DEFAULT '[]',
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    content_hash TEXT NOT NULL,
                    published_at TEXT,
                    collected_at TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (source_id) REFERENCES sources(id)
                );

                CREATE INDEX IF NOT EXISTS idx_items_collected_at ON items(collected_at);
                CREATE INDEX IF NOT EXISTS idx_items_published_at ON items(published_at);
                CREATE INDEX IF NOT EXISTS idx_items_category ON items(category);
                CREATE INDEX IF NOT EXISTS idx_items_source_id ON items(source_id);

                CREATE TABLE IF NOT EXISTS daily_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_date TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    overview TEXT NOT NULL,
                    body_markdown TEXT NOT NULL,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    generated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS twitter_accounts (
                    username TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'candidate',
                    category TEXT NOT NULL DEFAULT 'ai',
                    language TEXT NOT NULL DEFAULT 'unknown',
                    score REAL NOT NULL DEFAULT 0,
                    discovery_count INTEGER NOT NULL DEFAULT 0,
                    post_count INTEGER NOT NULL DEFAULT 0,
                    last_seen_at TEXT,
                    last_score_at TEXT,
                    promoted_at TEXT,
                    paused_at TEXT,
                    source TEXT NOT NULL DEFAULT 'seed',
                    reason TEXT,
                    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_twitter_accounts_status ON twitter_accounts(status);
                CREATE INDEX IF NOT EXISTS idx_twitter_accounts_score ON twitter_accounts(score);

                CREATE TABLE IF NOT EXISTS item_swipes (
                    item_id INTEGER PRIMARY KEY,
                    decision TEXT NOT NULL CHECK (decision IN ('interested', 'skipped')),
                    company_key TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (item_id) REFERENCES items(id)
                );

                CREATE TABLE IF NOT EXISTS company_matches (
                    company_key TEXT PRIMARY KEY,
                    company_name TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    first_item_id INTEGER,
                    latest_item_id INTEGER,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (first_item_id) REFERENCES items(id),
                    FOREIGN KEY (latest_item_id) REFERENCES items(id)
                );

                CREATE TABLE IF NOT EXISTS company_match_items (
                    company_key TEXT NOT NULL,
                    item_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (company_key, item_id),
                    FOREIGN KEY (company_key) REFERENCES company_matches(company_key),
                    FOREIGN KEY (item_id) REFERENCES items(id)
                );

                CREATE TABLE IF NOT EXISTS comic_image_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id INTEGER NOT NULL,
                    company_key TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT 'pending',
                    status TEXT NOT NULL DEFAULT 'waiting_for_provider',
                    prompt TEXT NOT NULL,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (item_id) REFERENCES items(id)
                );
                CREATE INDEX IF NOT EXISTS idx_comic_image_jobs_item_id ON comic_image_jobs(item_id);
                CREATE INDEX IF NOT EXISTS idx_comic_image_jobs_company_key ON comic_image_jobs(company_key);

                CREATE TABLE IF NOT EXISTS company_chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_key TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
                    content TEXT NOT NULL,
                    provider TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (company_key) REFERENCES company_matches(company_key)
                );
                CREATE INDEX IF NOT EXISTS idx_company_chat_messages_company_key
                    ON company_chat_messages(company_key, created_at);

                CREATE TABLE IF NOT EXISTS company_profile_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'agent',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (company_key) REFERENCES company_matches(company_key)
                );
                CREATE INDEX IF NOT EXISTS idx_company_profile_notes_company_key
                    ON company_profile_notes(company_key, created_at);
                """
            )

    def sync_sources(self, sources: list[SourceConfig]) -> None:
        with self.connect() as conn:
            for source in sources:
                conn.execute(
                    """
                    INSERT INTO sources (id, kind, name, category, enabled, config_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET
                        kind = excluded.kind,
                        name = excluded.name,
                        category = excluded.category,
                        enabled = excluded.enabled,
                        config_json = excluded.config_json,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        source.id,
                        source.kind,
                        source.name,
                        source.category,
                        1 if source.enabled else 0,
                        json_dumps(source.options),
                    ),
                )
            conn.execute(
                """
                INSERT INTO sources (id, kind, name, category, enabled, config_json, updated_at)
                VALUES ('manual', 'manual', 'Manual Inbox', 'other', 1, '{}', CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO NOTHING
                """
            )

    def record_source_success(self, source_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE sources SET last_success_at = ?, last_error = NULL WHERE id = ?",
                (_dt(datetime.now(timezone.utc)), source_id),
            )

    def record_source_error(self, source_id: str, error: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE sources SET last_error = ? WHERE id = ?", (error[:1000], source_id))

    def insert_item(self, item: CollectedItem) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO items (
                    unique_key, source_id, kind, category, title, author, url, external_id,
                    content, importance, tags, raw_json, content_hash, published_at, collected_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.unique_key,
                    item.source_id,
                    item.kind,
                    item.category,
                    item.title.strip() or "(untitled)",
                    item.author,
                    item.url,
                    item.external_id,
                    item.content.strip(),
                    item.importance,
                    json_dumps(item.tags),
                    json_dumps(item.raw),
                    item.hash,
                    _dt(item.published_at),
                    _dt(item.collected_at) or _dt(datetime.now(timezone.utc)),
                ),
            )
            return cursor.rowcount > 0

    def update_item_metadata(self, item: CollectedItem) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE items
                SET author = COALESCE(?, author),
                    url = COALESCE(?, url),
                    importance = ?,
                    tags = ?,
                    raw_json = ?,
                    published_at = COALESCE(?, published_at)
                WHERE unique_key = ?
                """,
                (
                    item.author,
                    item.url,
                    item.importance,
                    json_dumps(item.tags),
                    json_dumps(item.raw),
                    _dt(item.published_at),
                    item.unique_key,
                ),
            )

    def list_sources(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY enabled DESC, category, name").fetchall()
        return [_row_to_dict(row) for row in rows]

    def list_items(
        self,
        *,
        limit: int = 100,
        category: str | None = None,
        source_id: str | None = None,
        query: str | None = None,
        report_date: date | None = None,
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        params: list[Any] = []
        where: list[str] = []
        order = "ORDER BY COALESCE(i.published_at, i.collected_at) DESC"

        if category:
            where.append("i.category = ?")
            params.append(category)
        if source_id:
            where.append("i.source_id = ?")
            params.append(source_id)
        if report_date:
            where.append("date(COALESCE(i.published_at, i.collected_at)) = ?")
            params.append(report_date.isoformat())
        if since:
            where.append("COALESCE(i.published_at, i.collected_at) >= ?")
            params.append(_dt(since))
        if query:
            like = f"%{query}%"
            where.append("(i.title LIKE ? OR i.author LIKE ? OR i.content LIKE ?)")
            params.extend([like, like, like])

        where_sql = "WHERE " + " AND ".join(where) if where else ""
        sql = f"""
            SELECT i.*, s.name AS source_name
            FROM items i
            LEFT JOIN sources s ON s.id = i.source_id
            {where_sql}
            {order}
            LIMIT ?
        """
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_dict(row) for row in rows]

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT i.*, s.name AS source_name
                FROM items i
                LEFT JOIN sources s ON s.id = i.source_id
                WHERE i.id = ?
                """,
                (item_id,),
            ).fetchone()
        return _row_to_dict(row) if row else None

    def list_swipe_cards(self, *, limit: int = 80) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT i.*, s.name AS source_name
                FROM items i
                LEFT JOIN sources s ON s.id = i.source_id
                LEFT JOIN item_swipes sw ON sw.item_id = i.id
                WHERE sw.item_id IS NULL
                ORDER BY COALESCE(i.published_at, i.collected_at) DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def record_item_swipe(
        self,
        *,
        item_id: int,
        decision: str,
        company_key: str | None = None,
    ) -> None:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO item_swipes (item_id, decision, company_key, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    decision = excluded.decision,
                    company_key = excluded.company_key
                """,
                (item_id, decision, company_key, now),
            )

    def upsert_company_match(
        self,
        *,
        company_key: str,
        company_name: str,
        item_id: int,
        summary: str,
    ) -> bool:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM company_matches WHERE company_key = ?",
                (company_key,),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO company_matches (
                    company_key, company_name, summary, first_item_id, latest_item_id,
                    item_count, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(company_key) DO UPDATE SET
                    company_name = excluded.company_name,
                    summary = excluded.summary,
                    latest_item_id = excluded.latest_item_id,
                    updated_at = excluded.updated_at
                """,
                (company_key, company_name, summary, item_id, item_id, now, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO company_match_items (company_key, item_id, created_at)
                VALUES (?, ?, ?)
                """,
                (company_key, item_id, now),
            )
            conn.execute(
                """
                UPDATE company_matches
                SET item_count = (
                    SELECT COUNT(*) FROM company_match_items WHERE company_key = ?
                )
                WHERE company_key = ?
                """,
                (company_key, company_key),
            )
        return exists is None

    def list_company_matches(self, *, limit: int = 80) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT cm.*, i.title AS latest_title, i.author AS latest_author,
                       i.url AS latest_url, i.published_at AS latest_published_at,
                       i.collected_at AS latest_collected_at
                FROM company_matches cm
                LEFT JOIN items i ON i.id = cm.latest_item_id
                ORDER BY cm.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def get_company_profile(self, company_key: str, *, limit: int = 40) -> dict[str, Any] | None:
        with self.connect() as conn:
            profile_row = conn.execute(
                "SELECT * FROM company_matches WHERE company_key = ?",
                (company_key,),
            ).fetchone()
            if not profile_row:
                return None
            item_rows = conn.execute(
                """
                SELECT i.*, s.name AS source_name
                FROM company_match_items cmi
                JOIN items i ON i.id = cmi.item_id
                LEFT JOIN sources s ON s.id = i.source_id
                WHERE cmi.company_key = ?
                ORDER BY COALESCE(i.published_at, i.collected_at) DESC
                LIMIT ?
                """,
                (company_key, limit),
            ).fetchall()
            note_rows = conn.execute(
                """
                SELECT *
                FROM company_profile_notes
                WHERE company_key = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (company_key, limit),
            ).fetchall()
            message_rows = conn.execute(
                """
                SELECT *
                FROM company_chat_messages
                WHERE company_key = ?
                ORDER BY created_at ASC
                LIMIT 80
                """,
                (company_key,),
            ).fetchall()
        profile = _row_to_dict(profile_row)
        profile["items"] = [_row_to_dict(row) for row in item_rows]
        profile["notes"] = [_row_to_dict(row) for row in note_rows]
        profile["messages"] = [_row_to_dict(row) for row in message_rows]
        return profile

    def add_company_chat_message(
        self,
        *,
        company_key: str,
        role: str,
        content: str,
        provider: str | None = None,
    ) -> dict[str, Any]:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO company_chat_messages (company_key, role, content, provider, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (company_key, role, content, provider, now),
            )
            row = conn.execute(
                "SELECT * FROM company_chat_messages WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return _row_to_dict(row)

    def add_company_profile_note(
        self,
        *,
        company_key: str,
        title: str,
        body: str,
        source: str = "agent",
    ) -> dict[str, Any]:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO company_profile_notes (company_key, title, body, source, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (company_key, title[:160], body, source, now),
            )
            conn.execute(
                """
                UPDATE company_matches
                SET summary = ?,
                    updated_at = ?
                WHERE company_key = ?
                """,
                (body[:320], now, company_key),
            )
            row = conn.execute(
                "SELECT * FROM company_profile_notes WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return _row_to_dict(row)

    def create_comic_image_job(
        self,
        *,
        item_id: int,
        company_key: str,
        prompt: str,
        provider: str = "pending",
        status: str = "waiting_for_provider",
    ) -> dict[str, Any]:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO comic_image_jobs (
                    item_id, company_key, provider, status, prompt, result_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, '{}', ?, ?)
                """,
                (item_id, company_key, provider, status, prompt, now, now),
            )
            row = conn.execute(
                "SELECT * FROM comic_image_jobs WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return _row_to_dict(row)

    def update_comic_image_job(
        self,
        job_id: int,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE comic_image_jobs
                SET status = ?,
                    result_json = COALESCE(?, result_json),
                    error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    json_dumps(result) if result is not None else None,
                    error[:1000] if error else None,
                    now,
                    job_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM comic_image_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _row_to_dict(row)

    def latest_comic_image_job(self, item_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM comic_image_jobs
                WHERE item_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (item_id,),
            ).fetchone()
        return _row_to_dict(row) if row else None

    def recent_items_for_report(
        self,
        report_date: date,
        limit: int,
        *,
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        if since:
            return self.list_items(limit=limit, since=since)
        items = self.list_items(report_date=report_date, limit=limit)
        if items:
            return items
        return self.list_items(limit=limit)

    def upsert_daily_report(
        self,
        *,
        report_date: date,
        title: str,
        overview: str,
        body_markdown: str,
        item_count: int,
        raw: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_reports (
                    report_date, title, overview, body_markdown, item_count, raw_json, generated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    title = excluded.title,
                    overview = excluded.overview,
                    body_markdown = excluded.body_markdown,
                    item_count = excluded.item_count,
                    raw_json = excluded.raw_json,
                    generated_at = excluded.generated_at
                """,
                (
                    report_date.isoformat(),
                    title,
                    overview,
                    body_markdown,
                    item_count,
                    json_dumps(raw or {}),
                    _dt(datetime.now(timezone.utc)),
                ),
            )

    def list_reports(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def get_report(self, report_date: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM daily_reports WHERE report_date = ?", (report_date,)).fetchone()
        return _row_to_dict(row) if row else None

    def latest_report(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT 1").fetchone()
        return _row_to_dict(row) if row else None

    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            total_items = conn.execute("SELECT COUNT(*) AS count FROM items").fetchone()["count"]
            total_reports = conn.execute("SELECT COUNT(*) AS count FROM daily_reports").fetchone()["count"]
            by_category = conn.execute(
                "SELECT category, COUNT(*) AS count FROM items GROUP BY category ORDER BY count DESC"
            ).fetchall()
            last_item = conn.execute(
                "SELECT MAX(collected_at) AS collected_at FROM items"
            ).fetchone()["collected_at"]
        return {
            "total_items": total_items,
            "total_reports": total_reports,
            "by_category": [_row_to_dict(row) for row in by_category],
            "last_item_at": last_item,
        }

    def seed_twitter_accounts(
        self,
        *,
        active_accounts: list[str],
        candidate_accounts: list[str],
        category: str = "ai",
    ) -> None:
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            for username in _normalize_usernames(active_accounts):
                conn.execute(
                    """
                    INSERT INTO twitter_accounts (
                        username, status, category, source, reason, promoted_at, updated_at
                    )
                    VALUES (?, 'active', ?, 'config', 'initial active seed', ?, ?)
                    ON CONFLICT(username) DO NOTHING
                    """,
                    (username, category, now, now),
                )
            for username in _normalize_usernames(candidate_accounts):
                conn.execute(
                    """
                    INSERT INTO twitter_accounts (
                        username, status, category, source, reason, updated_at
                    )
                    VALUES (?, 'candidate', ?, 'seed', 'curated candidate seed', ?)
                    ON CONFLICT(username) DO NOTHING
                    """,
                    (username, category, now),
                )

    def list_twitter_accounts(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if status:
            where = "WHERE status = ?"
            params.append(status)
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM twitter_accounts
                {where}
                ORDER BY
                    CASE status WHEN 'active' THEN 0 WHEN 'candidate' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END,
                    score DESC,
                    discovery_count DESC,
                    username COLLATE NOCASE ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def twitter_account_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS count FROM twitter_accounts GROUP BY status"
            ).fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def active_twitter_accounts(self, limit: int = 50) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT username
                FROM twitter_accounts
                WHERE status = 'active'
                ORDER BY score DESC, promoted_at ASC, username COLLATE NOCASE ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [str(row["username"]) for row in rows]

    def upsert_twitter_candidate(self, username: str, *, source: str, reason: str) -> None:
        username = _normalize_username(username)
        if not username:
            return
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO twitter_accounts (
                    username, status, source, reason, discovery_count, updated_at
                )
                VALUES (?, 'candidate', ?, ?, 1, ?)
                ON CONFLICT(username) DO UPDATE SET
                    discovery_count = twitter_accounts.discovery_count + 1,
                    reason = excluded.reason,
                    updated_at = excluded.updated_at
                """,
                (username, source, reason[:500], now),
            )

    def update_twitter_account_stats(
        self,
        username: str,
        *,
        score: float,
        post_count: int,
        last_seen_at: datetime | None,
    ) -> None:
        username = _normalize_username(username)
        if not username:
            return
        now = _dt(datetime.now(timezone.utc))
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE twitter_accounts
                SET score = ?,
                    post_count = ?,
                    last_seen_at = ?,
                    last_score_at = ?,
                    updated_at = ?
                WHERE username = ?
                """,
                (score, post_count, _dt(last_seen_at), now, now, username),
            )

    def set_twitter_account_status(self, username: str, status: str, *, reason: str) -> None:
        username = _normalize_username(username)
        if not username:
            return
        now = _dt(datetime.now(timezone.utc))
        promoted_at = now if status == "active" else None
        paused_at = now if status == "paused" else None
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE twitter_accounts
                SET status = ?,
                    reason = ?,
                    promoted_at = COALESCE(?, promoted_at),
                    paused_at = COALESCE(?, paused_at),
                    updated_at = ?
                WHERE username = ?
                """,
                (status, reason[:500], promoted_at, paused_at, now, username),
            )

    def recent_x_items_for_account_scores(self, *, source_id: str, since: datetime) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT author, raw_json, published_at, collected_at
                FROM items
                WHERE source_id = ?
                  AND COALESCE(published_at, collected_at) >= ?
                  AND author IS NOT NULL
                """,
                (source_id, _dt(since)),
            ).fetchall()
        return [_row_to_dict(row) for row in rows]


def _normalize_username(value: str | None) -> str:
    if not value:
        return ""
    username = str(value).strip().lstrip("@")
    return username


def _normalize_usernames(values: list[str]) -> list[str]:
    seen: set[str] = set()
    usernames: list[str] = []
    for value in values:
        username = _normalize_username(value)
        key = username.lower()
        if username and key not in seen:
            seen.add(key)
            usernames.append(username)
    return usernames

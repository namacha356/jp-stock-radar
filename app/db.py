"""SQLite persistence layer for JP Stock Radar."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

JST = timezone(timedelta(hours=9))

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("STOCK_RADAR_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "stock_radar.db"

DEFAULT_SETTINGS: dict[str, Any] = {
    "ai_provider": "auto",  # auto | gemini | ollama | rule_only
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "",
    "edinet_api_key": "",
    "auto_refresh_minutes": 10,
    "enabled_sources": {
        "tdnet": True,
        "news": True,
        "edinet": True,
        "prtimes": True,
    },
}


def now_jst() -> datetime:
    return datetime.now(JST)


def now_jst_iso() -> str:
    return now_jst().isoformat(timespec="seconds")


def make_item_id(category: str, source_id: str, unique_key: str) -> str:
    raw = f"{category}|{source_id}|{unique_key.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL,
                published_at TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                stock_code TEXT NOT NULL DEFAULT '',
                company_name TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                sentiment TEXT NOT NULL DEFAULT 'neutral',
                importance INTEGER NOT NULL DEFAULT 2,
                rule_reason TEXT NOT NULL DEFAULT '',
                ai_summary TEXT,
                ai_sentiment TEXT,
                ai_importance INTEGER,
                ai_impact_reason TEXT,
                ai_model TEXT,
                ai_analyzed_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_items_published ON items (published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_items_category ON items (category, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_items_importance ON items (importance DESC, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_items_stock_code ON items (stock_code);

            CREATE TABLE IF NOT EXISTS source_status (
                source_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                source_name TEXT NOT NULL,
                status TEXT NOT NULL,
                item_count INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                last_fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_settings() -> dict[str, Any]:
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            try:
                merged[row["key"]] = json.loads(row["value"])
            except Exception:
                merged[row["key"]] = row["value"]

    # Environment variable fallbacks (helpful for cloud deployment like Render/Fly)
    if not merged.get("gemini_api_key") and os.environ.get("GEMINI_API_KEY"):
        merged["gemini_api_key"] = os.environ["GEMINI_API_KEY"]
    if not merged.get("edinet_api_key") and os.environ.get("EDINET_API_KEY"):
        merged["edinet_api_key"] = os.environ["EDINET_API_KEY"]
    return merged


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = get_settings()
    for key, val in updates.items():
        if key not in DEFAULT_SETTINGS:
            continue
        # Don't overwrite stored API keys with masked placeholder
        if key in ("gemini_api_key", "edinet_api_key") and val == "********":
            continue
        current[key] = val

    with get_conn() as conn:
        for key, val in current.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(val, ensure_ascii=False)),
            )
    return current


def upsert_items(items: list[dict[str, Any]]) -> int:
    if not items:
        return 0
    fetched_at = now_jst_iso()
    with get_conn() as conn:
        for item in items:
            conn.execute(
                """
                INSERT INTO items (
                    id, category, source_id, source_name, title, summary, url,
                    published_at, fetched_at, stock_code, company_name, tags,
                    sentiment, importance, rule_reason
                ) VALUES (
                    :id, :category, :source_id, :source_name, :title, :summary, :url,
                    :published_at, :fetched_at, :stock_code, :company_name, :tags,
                    :sentiment, :importance, :rule_reason
                )
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE items.summary END,
                    url = excluded.url,
                    published_at = excluded.published_at,
                    fetched_at = excluded.fetched_at,
                    stock_code = CASE WHEN excluded.stock_code != '' THEN excluded.stock_code ELSE items.stock_code END,
                    company_name = CASE WHEN excluded.company_name != '' THEN excluded.company_name ELSE items.company_name END,
                    tags = excluded.tags,
                    sentiment = excluded.sentiment,
                    importance = excluded.importance,
                    rule_reason = excluded.rule_reason
                """,
                {
                    "id": item["id"],
                    "category": item["category"],
                    "source_id": item["source_id"],
                    "source_name": item["source_name"],
                    "title": item["title"],
                    "summary": item.get("summary", ""),
                    "url": item["url"],
                    "published_at": item["published_at"],
                    "fetched_at": fetched_at,
                    "stock_code": item.get("stock_code", ""),
                    "company_name": item.get("company_name", ""),
                    "tags": json.dumps(item.get("tags", []), ensure_ascii=False),
                    "sentiment": item.get("sentiment", "neutral"),
                    "importance": int(item.get("importance", 2)),
                    "rule_reason": item.get("rule_reason", ""),
                },
            )
    return len(items)


def update_source_status(
    source_id: str,
    category: str,
    source_name: str,
    status: str,
    item_count: int,
    message: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO source_status (
                source_id, category, source_name, status, item_count, message, last_fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                category = excluded.category,
                source_name = excluded.source_name,
                status = excluded.status,
                item_count = excluded.item_count,
                message = excluded.message,
                last_fetched_at = excluded.last_fetched_at
            """,
            (source_id, category, source_name, status, item_count, message, now_jst_iso()),
        )


def get_source_statuses() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM source_status ORDER BY category, source_id"
        ).fetchall()
    return [dict(r) for r in rows]


def _serialize_item(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
    except Exception:
        d["tags"] = []
    d["effective_sentiment"] = d.get("ai_sentiment") or d.get("sentiment") or "neutral"
    d["effective_importance"] = int(d.get("ai_importance") or d.get("importance") or 2)
    d["effective_summary"] = d.get("ai_summary") or d.get("rule_reason") or d.get("summary") or ""
    d["is_ai_analyzed"] = bool(d.get("ai_summary"))
    return d


def get_item_by_id(item_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _serialize_item(row) if row else None


def save_ai_analysis(
    item_id: str,
    ai_summary: str,
    ai_sentiment: str,
    ai_importance: int,
    ai_impact_reason: str,
    ai_model: str,
) -> dict[str, Any] | None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE items
            SET ai_summary = ?,
                ai_sentiment = ?,
                ai_importance = ?,
                ai_impact_reason = ?,
                ai_model = ?,
                ai_analyzed_at = ?
            WHERE id = ?
            """,
            (
                ai_summary,
                ai_sentiment,
                max(1, min(5, int(ai_importance))),
                ai_impact_reason,
                ai_model,
                now_jst_iso(),
                item_id,
            ),
        )
    return get_item_by_id(item_id)


def query_items(
    *,
    category: str = "all",
    sentiment: str = "all",
    min_importance: int = 1,
    tag: str = "",
    q: str = "",
    codes: list[str] | None = None,
    ids: list[str] | None = None,
    sort: str = "latest",
    limit: int = 120,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []

    if category and category != "all":
        where.append("category = ?")
        params.append(category)

    if sentiment and sentiment != "all":
        where.append("COALESCE(ai_sentiment, sentiment) = ?")
        params.append(sentiment)

    if min_importance and min_importance > 1:
        where.append("COALESCE(ai_importance, importance) >= ?")
        params.append(int(min_importance))

    if tag:
        where.append("tags LIKE ?")
        params.append(f'%"{tag}"%')

    if q:
        q_like = f"%{q.strip()}%"
        where.append(
            "(title LIKE ? OR company_name LIKE ? OR stock_code LIKE ? OR summary LIKE ? OR rule_reason LIKE ? OR COALESCE(ai_summary, '') LIKE ?)"
        )
        params.extend([q_like] * 6)

    if codes:
        cleaned = [c.strip().upper() for c in codes if c.strip()]
        if cleaned:
            code_clauses = []
            for c in cleaned:
                code_clauses.append("(UPPER(stock_code) = ? OR title LIKE ? OR company_name LIKE ?)")
                params.extend([c, f"%{c}%", f"%{c}%"])
            where.append("(" + " OR ".join(code_clauses) + ")")

    if ids is not None:
        if not ids:
            return [], 0
        placeholders = ",".join("?" for _ in ids)
        where.append(f"id IN ({placeholders})")
        params.extend(ids)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    if sort == "importance":
        order_sql = "ORDER BY COALESCE(ai_importance, importance) DESC, published_at DESC"
    else:
        order_sql = "ORDER BY published_at DESC, COALESCE(ai_importance, importance) DESC"

    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM items {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM items {where_sql} {order_sql} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return [_serialize_item(r) for r in rows], int(total)


def get_stats() -> dict[str, Any]:
    today_prefix = now_jst().strftime("%Y-%m-%d")
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        today_count = conn.execute(
            "SELECT COUNT(*) FROM items WHERE published_at LIKE ?", (f"{today_prefix}%",)
        ).fetchone()[0]
        high_impact = conn.execute(
            "SELECT COUNT(*) FROM items WHERE COALESCE(ai_importance, importance) >= 4"
        ).fetchone()[0]
        positive = conn.execute(
            "SELECT COUNT(*) FROM items WHERE COALESCE(ai_sentiment, sentiment) = 'positive'"
        ).fetchone()[0]
        negative = conn.execute(
            "SELECT COUNT(*) FROM items WHERE COALESCE(ai_sentiment, sentiment) = 'negative'"
        ).fetchone()[0]
        ai_count = conn.execute(
            "SELECT COUNT(*) FROM items WHERE ai_summary IS NOT NULL AND ai_summary != ''"
        ).fetchone()[0]
        by_cat_rows = conn.execute(
            "SELECT category, COUNT(*) AS cnt FROM items GROUP BY category"
        ).fetchall()
        last_fetch_row = conn.execute(
            "SELECT MAX(last_fetched_at) AS ts FROM source_status"
        ).fetchone()

    by_category = {r["category"]: r["cnt"] for r in by_cat_rows}
    return {
        "total": total,
        "today_count": today_count,
        "high_impact": high_impact,
        "positive": positive,
        "negative": negative,
        "ai_analyzed": ai_count,
        "by_category": by_category,
        "last_updated": last_fetch_row["ts"] if last_fetch_row and last_fetch_row["ts"] else None,
    }


def prune_old_items(days: int = 14) -> int:
    cutoff = (now_jst() - timedelta(days=days)).isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM items WHERE published_at < ?", (cutoff,))
        return cur.rowcount

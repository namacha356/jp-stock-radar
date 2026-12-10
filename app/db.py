"""SQLite persistence layer for Newsre (ニュースレ)."""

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
DB_PATH = DATA_DIR / "newsre.db"

DEFAULT_SETTINGS: dict[str, Any] = {
    "ai_provider": "auto",  # auto | gemini | ollama | extractive
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "",
    "auto_refresh_minutes": 20,
    "show_thumbnails": True,
    "manga_daily_count": 2,
}


def now_jst() -> datetime:
    return datetime.now(JST)


def now_jst_iso() -> str:
    return now_jst().isoformat(timespec="seconds")


def today_jst_str() -> str:
    return now_jst().strftime("%Y-%m-%d")


def make_article_id(category: str, source_id: str, unique_key: str) -> str:
    raw = f"{category}|{source_id}|{unique_key.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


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


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS articles (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                image_url TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                raw_summary TEXT NOT NULL DEFAULT '',
                article_summary TEXT NOT NULL DEFAULT '',
                ai_summary TEXT NOT NULL DEFAULT '',
                ai_model TEXT NOT NULL DEFAULT '',
                topic_bucket TEXT NOT NULL DEFAULT 'general',
                buzz_score REAL NOT NULL DEFAULT 0.0,
                enriched INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_articles_cat_pub
                ON articles (category, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_articles_cat_buzz
                ON articles (category, buzz_score DESC, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_articles_enriched
                ON articles (enriched, published_at DESC);

            CREATE TABLE IF NOT EXISTS manga_pool (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                author TEXT NOT NULL DEFAULT '',
                magazine TEXT NOT NULL DEFAULT '',
                demographic TEXT NOT NULL,
                genres TEXT NOT NULL DEFAULT '[]',
                synopsis TEXT NOT NULL DEFAULT '',
                highlight TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                score INTEGER NOT NULL DEFAULT 0,
                trending_score INTEGER NOT NULL DEFAULT 0,
                taste_score REAL NOT NULL DEFAULT 0.0,
                start_year INTEGER NOT NULL DEFAULT 0,
                status_label TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_digest (
                date_jst TEXT PRIMARY KEY,
                bullets TEXT NOT NULL DEFAULT '[]',
                mode TEXT NOT NULL DEFAULT 'extractive',
                updated_at TEXT NOT NULL
            );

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


def get_settings() -> dict[str, Any]:
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            try:
                merged[row["key"]] = json.loads(row["value"])
            except Exception:
                merged[row["key"]] = row["value"]

    if not merged.get("gemini_api_key") and os.environ.get("GEMINI_API_KEY"):
        merged["gemini_api_key"] = os.environ["GEMINI_API_KEY"]
    return merged


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = get_settings()
    for key, val in updates.items():
        if key not in DEFAULT_SETTINGS:
            continue
        if key == "gemini_api_key" and val == "********":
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


def upsert_articles(items: list[dict[str, Any]]) -> int:
    if not items:
        return 0
    fetched_at = now_jst_iso()
    with get_conn() as conn:
        for item in items:
            conn.execute(
                """
                INSERT INTO articles (
                    id, category, source_id, source_name, title, url, image_url,
                    published_at, fetched_at, raw_summary, article_summary,
                    topic_bucket, buzz_score, enriched
                ) VALUES (
                    :id, :category, :source_id, :source_name, :title, :url, :image_url,
                    :published_at, :fetched_at, :raw_summary, :article_summary,
                    :topic_bucket, :buzz_score, :enriched
                )
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    image_url = CASE
                        WHEN excluded.image_url != '' THEN excluded.image_url
                        ELSE articles.image_url
                    END,
                    published_at = excluded.published_at,
                    fetched_at = excluded.fetched_at,
                    raw_summary = CASE
                        WHEN excluded.raw_summary != '' THEN excluded.raw_summary
                        ELSE articles.raw_summary
                    END,
                    article_summary = CASE
                        WHEN excluded.article_summary != '' THEN excluded.article_summary
                        ELSE articles.article_summary
                    END,
                    topic_bucket = CASE
                        WHEN excluded.topic_bucket != 'general' THEN excluded.topic_bucket
                        ELSE articles.topic_bucket
                    END,
                    buzz_score = CASE
                        WHEN excluded.buzz_score > articles.buzz_score THEN excluded.buzz_score
                        ELSE articles.buzz_score
                    END
                """,
                {
                    "id": item["id"],
                    "category": item["category"],
                    "source_id": item["source_id"],
                    "source_name": item["source_name"],
                    "title": item["title"],
                    "url": item["url"],
                    "image_url": item.get("image_url", ""),
                    "published_at": item["published_at"],
                    "fetched_at": fetched_at,
                    "raw_summary": item.get("raw_summary", ""),
                    "article_summary": item.get("article_summary", ""),
                    "topic_bucket": item.get("topic_bucket", "general"),
                    "buzz_score": float(item.get("buzz_score", 0.0)),
                    "enriched": int(item.get("enriched", 0)),
                },
            )
    return len(items)


def update_article_enrichment(
    article_id: str,
    *,
    article_summary: str = "",
    image_url: str = "",
    published_at: str = "",
    ai_summary: str = "",
    ai_model: str = "",
    enriched: int = 1,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE articles
            SET article_summary = CASE WHEN ? != '' THEN ? ELSE article_summary END,
                image_url = CASE WHEN ? != '' THEN ? ELSE image_url END,
                published_at = CASE WHEN ? != '' THEN ? ELSE published_at END,
                ai_summary = CASE WHEN ? != '' THEN ? ELSE ai_summary END,
                ai_model = CASE WHEN ? != '' THEN ? ELSE ai_model END,
                enriched = ?
            WHERE id = ?
            """,
            (
                article_summary,
                article_summary,
                image_url,
                image_url,
                published_at,
                published_at,
                ai_summary,
                ai_summary,
                ai_model,
                ai_model,
                int(enriched),
                article_id,
            ),
        )


def get_articles_needing_enrichment(limit: int = 64) -> list[dict[str, Any]]:
    """Prioritize both curated game stories (by buzz) and freshest politics/economy stories."""
    game_quota = min(28, max(12, limit // 2))
    pol_quota = max(12, limit - game_quota)
    with get_conn() as conn:
        game_rows = conn.execute(
            """
            SELECT * FROM articles
            WHERE enriched = 0 AND category = 'game'
            ORDER BY buzz_score DESC, published_at DESC
            LIMIT ?
            """,
            (game_quota,),
        ).fetchall()
        pol_rows = conn.execute(
            """
            SELECT * FROM articles
            WHERE enriched = 0 AND category = 'politics_economy'
            ORDER BY published_at DESC
            LIMIT ?
            """,
            (pol_quota,),
        ).fetchall()
    # Interleave so both tabs get summaries & thumbnails promptly
    out: list[dict[str, Any]] = []
    pol_list = [_serialize_article(r) for r in pol_rows]
    game_list = [_serialize_article(r) for r in game_rows]
    max_len = max(len(pol_list), len(game_list))
    for i in range(max_len):
        if i < len(pol_list):
            out.append(pol_list[i])
        if i < len(game_list):
            out.append(game_list[i])
    return out[:limit]


def _serialize_article(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    summary = d.get("ai_summary") or d.get("article_summary") or d.get("raw_summary") or ""
    d["display_summary"] = summary
    d["has_summary"] = bool(summary)
    return d


def query_articles(
    *,
    category: str = "politics_economy",
    q: str = "",
    ids: list[str] | None = None,
    limit: int = 60,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []

    if ids is not None:
        if not ids:
            return [], 0
        placeholders = ",".join("?" for _ in ids)
        where.append(f"id IN ({placeholders})")
        params.extend(ids)
    elif category and category != "all":
        where.append("category = ?")
        params.append(category)

    if q:
        q_like = f"%{q.strip()}%"
        where.append(
            "(title LIKE ? OR source_name LIKE ? OR article_summary LIKE ? OR raw_summary LIKE ? OR ai_summary LIKE ?)"
        )
        params.extend([q_like] * 5)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    if category == "game" and ids is None:
        # Recent high-attention game articles first
        order_sql = "ORDER BY buzz_score DESC, published_at DESC"
    else:
        order_sql = "ORDER BY published_at DESC"

    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM articles {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM articles {where_sql} {order_sql} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return [_serialize_article(r) for r in rows], int(total)


def get_article_counts() -> dict[str, int]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT category, COUNT(*) AS cnt FROM articles GROUP BY category"
        ).fetchall()
    counts = {r["category"]: int(r["cnt"]) for r in rows}
    counts.setdefault("politics_economy", 0)
    counts.setdefault("game", 0)
    return counts


def prune_old_articles(days: int = 7) -> int:
    cutoff = (now_jst() - timedelta(days=days)).isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM articles WHERE published_at < ?", (cutoff,))
        return cur.rowcount


def replace_game_articles(items: list[dict[str, Any]]) -> int:
    """Replace game articles with the newly curated new-release/announcement set."""
    if not items:
        return 0
    keep_ids = [it["id"] for it in items]
    with get_conn() as conn:
        placeholders = ",".join("?" for _ in keep_ids)
        conn.execute(
            f"DELETE FROM articles WHERE category = 'game' AND id NOT IN ({placeholders})",
            keep_ids,
        )
    return upsert_articles(items)


def trim_game_articles(keep_top: int = 45) -> int:
    """Keep only the highest-attention recent game articles so the game tab stays focused."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id FROM articles
            WHERE category = 'game'
            ORDER BY buzz_score DESC, published_at DESC
            LIMIT ?
            """,
            (keep_top,),
        ).fetchall()
        keep_ids = [r["id"] for r in rows]
        if not keep_ids:
            return 0
        placeholders = ",".join("?" for _ in keep_ids)
        cur = conn.execute(
            f"DELETE FROM articles WHERE category = 'game' AND id NOT IN ({placeholders})",
            keep_ids,
        )
        return cur.rowcount


def upsert_manga_pool(items: list[dict[str, Any]]) -> int:
    if not items:
        return 0
    now = now_jst_iso()
    with get_conn() as conn:
        for item in items:
            conn.execute(
                """
                INSERT INTO manga_pool (
                    id, title, author, magazine, demographic, genres, synopsis,
                    highlight, cover_url, score, trending_score, taste_score,
                    start_year, status_label, source_url, updated_at
                ) VALUES (
                    :id, :title, :author, :magazine, :demographic, :genres, :synopsis,
                    :highlight, :cover_url, :score, :trending_score, :taste_score,
                    :start_year, :status_label, :source_url, :updated_at
                )
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    author = CASE WHEN excluded.author != '' THEN excluded.author ELSE manga_pool.author END,
                    magazine = CASE WHEN excluded.magazine != '' THEN excluded.magazine ELSE manga_pool.magazine END,
                    demographic = excluded.demographic,
                    genres = excluded.genres,
                    synopsis = CASE WHEN excluded.synopsis != '' THEN excluded.synopsis ELSE manga_pool.synopsis END,
                    highlight = CASE WHEN excluded.highlight != '' THEN excluded.highlight ELSE manga_pool.highlight END,
                    cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE manga_pool.cover_url END,
                    score = CASE WHEN excluded.score > 0 THEN excluded.score ELSE manga_pool.score END,
                    trending_score = CASE WHEN excluded.trending_score > 0 THEN excluded.trending_score ELSE manga_pool.trending_score END,
                    taste_score = excluded.taste_score,
                    start_year = CASE WHEN excluded.start_year > 0 THEN excluded.start_year ELSE manga_pool.start_year END,
                    status_label = CASE WHEN excluded.status_label != '' THEN excluded.status_label ELSE manga_pool.status_label END,
                    source_url = CASE WHEN excluded.source_url != '' THEN excluded.source_url ELSE manga_pool.source_url END,
                    updated_at = excluded.updated_at
                """,
                {
                    "id": item["id"],
                    "title": item["title"],
                    "author": item.get("author", ""),
                    "magazine": item.get("magazine", ""),
                    "demographic": item["demographic"],
                    "genres": json.dumps(item.get("genres", []), ensure_ascii=False),
                    "synopsis": item.get("synopsis", ""),
                    "highlight": item.get("highlight", ""),
                    "cover_url": item.get("cover_url", ""),
                    "score": int(item.get("score", 0)),
                    "trending_score": int(item.get("trending_score", 0)),
                    "taste_score": float(item.get("taste_score", 0.0)),
                    "start_year": int(item.get("start_year", 0)),
                    "status_label": item.get("status_label", ""),
                    "source_url": item.get("source_url", ""),
                    "updated_at": now,
                },
            )
    return len(items)


def replace_manga_pool(items: list[dict[str, Any]]) -> int:
    """Sync manga_pool with current rising list, removing obsolete/retired entries."""
    if not items:
        return 0
    keep_ids = [it["id"] for it in items]
    with get_conn() as conn:
        placeholders = ",".join("?" for _ in keep_ids)
        conn.execute(f"DELETE FROM manga_pool WHERE id NOT IN ({placeholders})", keep_ids)
    return upsert_manga_pool(items)


def get_all_manga_pool() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM manga_pool
            WHERE demographic IN ('少年', '青年')
            ORDER BY taste_score DESC, trending_score DESC, score DESC, id ASC
            """
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["genres"] = json.loads(d["genres"]) if d.get("genres") else []
        except Exception:
            d["genres"] = []
        out.append(d)
    return out


def save_daily_digest(date_jst: str, bullets: list[dict[str, Any]], mode: str = "extractive") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO daily_digest (date_jst, bullets, mode, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date_jst) DO UPDATE SET
                bullets = excluded.bullets,
                mode = excluded.mode,
                updated_at = excluded.updated_at
            """,
            (date_jst, json.dumps(bullets, ensure_ascii=False), mode, now_jst_iso()),
        )


def get_daily_digest(date_jst: str | None = None) -> dict[str, Any] | None:
    target = date_jst or today_jst_str()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM daily_digest WHERE date_jst = ?", (target,)
        ).fetchone()
        if not row:
            row = conn.execute(
                "SELECT * FROM daily_digest ORDER BY date_jst DESC LIMIT 1"
            ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["bullets"] = json.loads(d["bullets"]) if d.get("bullets") else []
    except Exception:
        d["bullets"] = []
    return d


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


def get_last_updated() -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT MAX(last_fetched_at) AS ts FROM source_status").fetchone()
    return row["ts"] if row and row["ts"] else None

"""Collector exports for Newsre."""

from app.collectors.article_extractor import fetch_and_extract_article
from app.collectors.game_news import fetch_game_feeds
from app.collectors.manga_spotlight import fetch_manga_spotlight_pool, select_daily_manga
from app.collectors.politics_economy import fetch_politics_economy_feeds

__all__ = [
    "fetch_and_extract_article",
    "fetch_game_feeds",
    "fetch_manga_spotlight_pool",
    "fetch_politics_economy_feeds",
    "select_daily_manga",
]

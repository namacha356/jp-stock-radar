"""Newspaper & financial news RSS collector (official feeds & Google News headlines)."""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx

from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    parse_datetime_to_jst_iso,
)
from app.db import make_item_id


@dataclass(frozen=True)
class NewsFeedConfig:
    source_id: str
    source_name: str
    url: str
    max_items: int = 25
    is_google_news: bool = False


def _gnews_url(query: str) -> str:
    return (
        f"https://news.google.com/rss/search?q={quote_plus(query)}"
        "&hl=ja&gl=JP&ceid=JP:ja"
    )


NEWS_FEEDS: list[NewsFeedConfig] = [
    NewsFeedConfig(
        source_id="nikkei_gnews",
        source_name="日本経済新聞 (見出し)",
        url=_gnews_url("site:nikkei.com (株価 OR 決算 OR 上方修正 OR 自社株買い OR 業績 OR TOB OR 日経平均)"),
        max_items=25,
        is_google_news=True,
    ),
    NewsFeedConfig(
        source_id="reuters_gnews",
        source_name="ロイター経済",
        url=_gnews_url("site:jp.reuters.com (日本株 OR 日経平均 OR 決算 OR 日銀 OR 為替 OR 業績)"),
        max_items=20,
        is_google_news=True,
    ),
    NewsFeedConfig(
        source_id="kabutan_gnews",
        source_name="株探・みんかぶ",
        url=_gnews_url("(site:kabutan.jp OR site:minkabu.jp) (上方修正 OR 決算 OR 自社株買い OR 材料 OR 増配)"),
        max_items=25,
        is_google_news=True,
    ),
    NewsFeedConfig(
        source_id="bloomberg_gnews",
        source_name="Bloomberg日本版",
        url=_gnews_url("site:bloomberg.co.jp (日本株 OR 決算 OR 日銀 OR 金利 OR 東証)"),
        max_items=18,
        is_google_news=True,
    ),
    NewsFeedConfig(
        source_id="nhk_economy",
        source_name="NHK 経済",
        url="https://www3.nhk.or.jp/rss/news/cat5.xml",
        max_items=20,
    ),
    NewsFeedConfig(
        source_id="yahoo_business",
        source_name="Yahoo!ニュース 経済",
        url="https://news.yahoo.co.jp/rss/topics/business.xml",
        max_items=20,
    ),
    NewsFeedConfig(
        source_id="toyokeizai",
        source_name="東洋経済オンライン",
        url="https://toyokeizai.net/list/feed/rss",
        max_items=18,
    ),
]


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _parse_feed_xml(xml_text: str, cfg: NewsFeedConfig) -> list[dict]:
    root = ET.fromstring(xml_text)
    entries: list[ET.Element] = []

    for elem in root.iter():
        lname = _local_name(elem.tag)
        if lname in ("item", "entry"):
            entries.append(elem)

    items: list[dict] = []
    for entry in entries[: cfg.max_items]:
        raw_title = _child_text(entry, "title")
        title = clean_text(raw_title, 260)
        if not title:
            continue

        # Remove trailing Google News publisher label like " - 日本経済新聞"
        if cfg.is_google_news:
            title = re.sub(r"\s*[-–—]\s*[^-–—]{2,30}$", "", title).strip()

        link = _child_text(entry, "link")
        if not link:
            for child in entry:
                if _local_name(child.tag) == "link" and child.attrib.get("href"):
                    link = child.attrib["href"].strip()
                    break
        if not link:
            continue

        pub_raw = _child_text(entry, "pubdate", "published", "updated", "date")
        published_at = parse_datetime_to_jst_iso(pub_raw)

        desc_raw = _child_text(entry, "description", "summary", "content")
        summary = clean_text(desc_raw, 260)
        # Google News descriptions often just repeat the title + publisher name
        if cfg.is_google_news and (not summary or summary.startswith(title[:20])):
            summary = ""

        items.append(
            {
                "id": make_item_id("news", cfg.source_id, link),
                "category": "news",
                "source_id": cfg.source_id,
                "source_name": cfg.source_name,
                "title": title,
                "summary": summary,
                "url": link,
                "published_at": published_at,
                "stock_code": "",
                "company_name": "",
            }
        )

    return items


async def _fetch_single_feed(
    client: httpx.AsyncClient, cfg: NewsFeedConfig
) -> SourceFetchResult:
    try:
        resp = await client.get(
            cfg.url,
            headers=DEFAULT_HEADERS,
            timeout=12.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
        items = _parse_feed_xml(resp.text, cfg)
        return SourceFetchResult(
            source_id=cfg.source_id,
            category="news",
            source_name=cfg.source_name,
            status="ok" if items else "partial",
            items=items,
            message=f"{len(items)}件取得" if items else "記事0件",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id=cfg.source_id,
            category="news",
            source_name=cfg.source_name,
            status="error",
            items=[],
            message=f"取得失敗: {type(exc).__name__}",
        )


async def fetch_news_feeds(client: httpx.AsyncClient) -> list[SourceFetchResult]:
    tasks = [_fetch_single_feed(client, cfg) for cfg in NEWS_FEEDS]
    return list(await asyncio.gather(*tasks))

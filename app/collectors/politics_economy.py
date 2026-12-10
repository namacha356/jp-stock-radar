"""Politics & Economy news collector (日経・Bloomberg・ロイター・読売・朝日・産経・Yahoo!主要)."""

from __future__ import annotations

import asyncio
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import httpx
from bs4 import BeautifulSoup

from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    extract_first_img_from_html,
    is_valid_image_url,
    normalize_title_key,
    parse_datetime_to_jst_iso,
)
from datetime import timedelta

from app.db import make_article_id, now_jst, now_jst_iso

# Filter out obvious sports / entertainment / weather fluff if it sneaks into general feeds
NON_POL_ECO_NOISE_RE = re.compile(
    r"プロ野球|大リーグ|MLB|NBA|Jリーグ|フィギュア|スケート|卓球|相撲|高校野球|"
    r"サッカー|テニス|ゴルフ|競馬|ボクシング|芸能|結婚を発表|熱愛|ドラマ|映画公開|"
    r"紅白|アイドル|占い|レシピ|天気予報|甲子園"
)


@dataclass(frozen=True)
class RssFeedSpec:
    source_id: str
    source_name: str
    url: str
    topic_bucket: str  # politics | economy | world
    max_items: int = 12


RSS_FEEDS: list[RssFeedSpec] = [
    RssFeedSpec(
        source_id="nikkei_eco",
        source_name="日本経済新聞",
        url="https://assets.wor.jp/rss/rdf/nikkei/economy.rdf",
        topic_bucket="economy",
        max_items=12,
    ),
    RssFeedSpec(
        source_id="nikkei_mkt",
        source_name="日本経済新聞",
        url="https://assets.wor.jp/rss/rdf/nikkei/markets.rdf",
        topic_bucket="economy",
        max_items=10,
    ),
    RssFeedSpec(
        source_id="yomiuri_pol",
        source_name="読売新聞",
        url="https://assets.wor.jp/rss/rdf/yomiuri/politics.rdf",
        topic_bucket="politics",
        max_items=10,
    ),
    RssFeedSpec(
        source_id="yomiuri_eco",
        source_name="読売新聞",
        url="https://assets.wor.jp/rss/rdf/yomiuri/economy.rdf",
        topic_bucket="economy",
        max_items=10,
    ),
    RssFeedSpec(
        source_id="yomiuri_world",
        source_name="読売新聞",
        url="https://assets.wor.jp/rss/rdf/yomiuri/world.rdf",
        topic_bucket="world",
        max_items=10,
    ),
    RssFeedSpec(
        source_id="asahi_pol",
        source_name="朝日新聞",
        url="https://www.asahi.com/rss/asahi/politics.rdf",
        topic_bucket="politics",
        max_items=8,
    ),
    RssFeedSpec(
        source_id="asahi_eco",
        source_name="朝日新聞",
        url="https://www.asahi.com/rss/asahi/business.rdf",
        topic_bucket="economy",
        max_items=8,
    ),
    RssFeedSpec(
        source_id="sankei_pol",
        source_name="産経新聞",
        url="https://assets.wor.jp/rss/rdf/sankei/politics.rdf",
        topic_bucket="politics",
        max_items=8,
    ),
    RssFeedSpec(
        source_id="yahoo_biz",
        source_name="Yahoo!ニュース",
        url="https://news.yahoo.co.jp/rss/topics/business.xml",
        topic_bucket="economy",
        max_items=8,
    ),
    RssFeedSpec(
        source_id="yahoo_world",
        source_name="Yahoo!ニュース",
        url="https://news.yahoo.co.jp/rss/topics/world.xml",
        topic_bucket="world",
        max_items=8,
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


def _infer_bucket(title: str, default_bucket: str) -> str:
    if re.search(r"米|トランプ|ウクライナ|ロシア|中国|EU|欧州|中東|イラン|北朝鮮|韓国|台湾|国連|首脳会談|FRB|ECB", title):
        if re.search(r"FRB|利上げ|利下げ|株価|為替|円安|円高|原油|GDP|インフレ|関税|市場|決算", title):
            return "economy"
        return "world"
    if re.search(r"日銀|利上げ|利下げ|株価|日経平均|為替|金融庁|決算|純利益|物価|GDP|賃上げ|企業|減税|増税|予算", title):
        return "economy"
    if re.search(r"首相|内閣|国会|法案|自民|立憲|与党|野党|防衛|選挙|政府|外相|防衛省|厚労省", title):
        return "politics"
    return default_bucket


def _parse_rss_xml(xml_text: str, spec: RssFeedSpec) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    entries = [e for e in root.iter() if _local_name(e.tag) in ("item", "entry")]

    items: list[dict[str, Any]] = []
    for entry in entries[: spec.max_items]:
        title = clean_text(_child_text(entry, "title"), 220)
        if not title or NON_POL_ECO_NOISE_RE.search(title):
            continue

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
        img = extract_first_img_from_html(desc_raw)
        raw_summary = clean_text(desc_raw, 220)
        if raw_summary and normalize_title_key(raw_summary) == normalize_title_key(title):
            raw_summary = ""

        items.append(
            {
                "id": make_article_id("politics_economy", spec.source_id, link),
                "category": "politics_economy",
                "source_id": spec.source_id,
                "source_name": spec.source_name,
                "title": title,
                "url": link,
                "image_url": img,
                "published_at": published_at,
                "raw_summary": raw_summary,
                "article_summary": "",
                "topic_bucket": _infer_bucket(title, spec.topic_bucket),
                "buzz_score": 0.0,
                "enriched": 0,
            }
        )
    return items


async def _fetch_rss_feed(client: httpx.AsyncClient, spec: RssFeedSpec) -> SourceFetchResult:
    try:
        resp = await client.get(
            spec.url,
            headers=DEFAULT_HEADERS,
            timeout=11.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
        items = _parse_rss_xml(resp.text, spec)
        return SourceFetchResult(
            source_id=spec.source_id,
            category="politics_economy",
            source_name=spec.source_name,
            status="ok" if items else "partial",
            items=items,
            message=f"{len(items)}件取得",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id=spec.source_id,
            category="politics_economy",
            source_name=spec.source_name,
            status="error",
            items=[],
            message=f"取得失敗: {type(exc).__name__}",
        )


async def _fetch_reuters_via_yahoo(client: httpx.AsyncClient) -> SourceFetchResult:
    """Fetch Japanese Reuters articles via Yahoo! News Reuters media listing."""
    url = "https://news.yahoo.co.jp/media/reut"
    try:
        resp = await client.get(url, headers=DEFAULT_HEADERS, timeout=12.0, follow_redirects=True)
        resp.raise_for_status()
        m = re.search(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\})\s*</script>", resp.text, re.S)
        if not m:
            return SourceFetchResult(
                source_id="reuters_jp",
                category="politics_economy",
                source_name="ロイター",
                status="partial",
                items=[],
                message="一覧データを解析できませんでした",
            )
        state = json.loads(m.group(1))
        raw_list = (state.get("mediaArticleList") or {}).get("list") or []
        items: list[dict[str, Any]] = []
        for entry in raw_list[:16]:
            title = clean_text(entry.get("headline", ""), 220)
            link = (entry.get("newsLink") or "").strip()
            if not title or not link or NON_POL_ECO_NOISE_RE.search(title):
                continue
            dt_str = f"{entry.get('dateString', '')} {entry.get('timeString', '')}".strip()
            pub_iso = parse_datetime_to_jst_iso(dt_str)
            thumb = entry.get("thumbUrl") or ""
            image_url = thumb if is_valid_image_url(thumb) else ""
            items.append(
                {
                    "id": make_article_id("politics_economy", "reuters_jp", link),
                    "category": "politics_economy",
                    "source_id": "reuters_jp",
                    "source_name": "ロイター",
                    "title": title,
                    "url": link,
                    "image_url": image_url,
                    "published_at": pub_iso,
                    "raw_summary": "",
                    "article_summary": "",
                    "topic_bucket": _infer_bucket(title, "economy"),
                    "buzz_score": 0.0,
                    "enriched": 0,
                }
            )
        return SourceFetchResult(
            source_id="reuters_jp",
            category="politics_economy",
            source_name="ロイター",
            status="ok" if items else "partial",
            items=items,
            message=f"{len(items)}件取得",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id="reuters_jp",
            category="politics_economy",
            source_name="ロイター",
            status="error",
            items=[],
            message=f"取得失敗: {type(exc).__name__}",
        )


async def _fetch_bloomberg_jp(client: httpx.AsyncClient) -> SourceFetchResult:
    """Fetch Japanese Bloomberg headlines from Bloomberg Japan homepage."""
    url = "https://www.bloomberg.com/jp"
    try:
        resp = await client.get(url, headers=DEFAULT_HEADERS, timeout=12.0, follow_redirects=True)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        now_dt = now_jst()
        now_date = now_dt.strftime("%Y-%m-%d")

        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "/jp/news/articles/" not in href:
                continue
            clean_url = (
                "https://www.bloomberg.com" + href.split("?")[0]
                if href.startswith("/")
                else href.split("?")[0]
            )
            if clean_url in seen:
                continue

            # Extract headline cleanly without appended sub-deck or "あわせて読みたい" prefix
            heading_el = a.find(["h1", "h2", "h3", "h4"])
            raw_title = heading_el.get_text(" ", strip=True) if heading_el else a.get_text(" ", strip=True)
            title = clean_text(raw_title, 220)
            title = re.sub(r"^(?:あわせて読みたい|関連記事|速報)\s+", "", title).strip()
            deck = ""
            # If Bloomberg anchor bundled "Headline Sentence。" into one string, separate them
            if not heading_el and len(title) > 55 and " " in title and title.endswith("。"):
                first_part, rest = title.split(" ", 1)
                if 16 <= len(first_part) <= 68 and len(rest) >= 24:
                    title = first_part.strip()
                    deck = rest.strip()

            # Skip photo credits like "Al Drago/Bloomberg" or too-short labels
            if (
                len(title) < 14
                or "/Bloomberg" in title
                or "/Getty" in title
                or not re.search(r"[ぁ-んァ-ヶ一-龥]", title)
                or NON_POL_ECO_NOISE_RE.search(title)
            ):
                continue
            seen.add(clean_url)

            # Give staggered initial timestamps; exact publish time is filled during enrichment
            dm = re.search(r"/articles/(\d{4}-\d{2}-\d{2})/", clean_url)
            pub_iso = (now_dt - timedelta(minutes=15 + len(items) * 18)).isoformat(timespec="seconds")
            if dm and dm.group(1) != now_date:
                pub_iso = f"{dm.group(1)}T15:00:00+09:00"

            items.append(
                {
                    "id": make_article_id("politics_economy", "bloomberg_jp", clean_url),
                    "category": "politics_economy",
                    "source_id": "bloomberg_jp",
                    "source_name": "Bloomberg",
                    "title": title,
                    "url": clean_url,
                    "image_url": "",
                    "published_at": pub_iso,
                    "raw_summary": deck,
                    "article_summary": "",
                    "topic_bucket": _infer_bucket(title, "economy"),
                    "buzz_score": 0.0,
                    "enriched": 0,
                }
            )
            if len(items) >= 12:
                break

        return SourceFetchResult(
            source_id="bloomberg_jp",
            category="politics_economy",
            source_name="Bloomberg",
            status="ok" if items else "partial",
            items=items,
            message=f"{len(items)}件取得",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id="bloomberg_jp",
            category="politics_economy",
            source_name="Bloomberg",
            status="error",
            items=[],
            message=f"取得失敗: {type(exc).__name__}",
        )


def _deduplicate_results(results: list[SourceFetchResult]) -> list[SourceFetchResult]:
    seen_titles: set[str] = set()
    for res in results:
        deduped: list[dict[str, Any]] = []
        for item in res.items:
            key = normalize_title_key(item["title"])[:32]
            if key and key in seen_titles:
                continue
            if key:
                seen_titles.add(key)
            deduped.append(item)
        res.items = deduped
    return results


async def fetch_politics_economy_feeds(client: httpx.AsyncClient) -> list[SourceFetchResult]:
    tasks: list[asyncio.Future[SourceFetchResult] | Any] = [
        _fetch_reuters_via_yahoo(client),
        _fetch_bloomberg_jp(client),
        *(_fetch_rss_feed(client, spec) for spec in RSS_FEEDS),
    ]
    results = list(await asyncio.gather(*tasks))
    return _deduplicate_results(results)

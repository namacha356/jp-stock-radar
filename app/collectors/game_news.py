"""Game software & hardware new-announcement / new-release collector."""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    extract_first_img_from_html,
    normalize_title_key,
    parse_datetime_to_jst_iso,
)
from app.db import make_article_id

HATENA_COUNT_API = "https://bookmark.hatenaapis.com/count/entries"
HATENA_GAME_HOT_RSS = "https://b.hatena.ne.jp/hotentry/game.rss"

# Exclude non-release / non-announcement articles (updates, DLC, merch, sales, gossip, sales milestones, columns)
NON_RELEASE_EXCLUDE_RE = re.compile(
    r"アップデート|アプデ|パッチ|システムバージョン|ファームウェア|本体更新|動作の安定性向上|"
    r"メンテナンス|メンテ|サーバー移行|サービス再開|サービス終了|サ終|"
    r"コラボカフェ|一番くじ|プライズ|フィギュア|ぬいぐるみ|アパレル|ポップアップストア|"
    r"アクリルスタンド|グッズ|サウンドトラック|サントラ|設定資料集|画集|小説|絶版|単行本|コミック|"
    r"TVアニメ|テレビアニメ|全話無料|無料一挙配信|ABEMA|劇場版アニメ|事前登録者数|事前登録.{0,6}突破|"
    r"ガチャ|ピックアップ召喚|ログインボーナス|抽選で|プレゼントキャンペーン|書き下ろし楽曲|"
    r"セール|割引|最大\d+%オフ|最大\d+%OFF|無料配布|フリープレイ|プレイレポート|フォトレビュー|"
    r"商標|訴訟|基本給|決算|買収|炎上|GOTY|アワード|ランキング|ネタバレ|コラム|振り返り|インタビュー|"
    r"DLC|追加コンテンツ|追加ストーリー|シーズン\d|新キャラ|新衣装|新スキン|VRChatイベント|"
    r"販売本数.{0,6}突破|売上.{0,6}突破|万本突破|同接.{0,6}突破|ミリオン達成|イベント「[^」]+」(?:が|を)開催"
)

# Positive signals for NEW software or hardware announcements & releases
NEW_ANNOUNCE_RELEASE_RE = re.compile(
    r"完全新作|新作(?:ゲーム|タイトル|RPG|ACT|アクション|ADV|SLG|FPS|STG|ホラー|インディー|発表|情報)?|"
    r"最新作.{0,12}(?:発表|発売|リリース|配信|決定|初公開)|"
    r"(?:制作|製作|開発|発売|配信|リリース|移植|リメイク|リマスター).{0,6}(?:決定|発表)|"
    r"発売日が?決定|発売時期.{0,4}(?:決定|発表)|"
    r"(?:本日|今日|\d{1,2}月\d{1,2}日|\d{4}年(?:\d{1,2}月)?).{0,8}(?:発売|配信|リリース)|"
    r"(?:発売|配信|リリース)(?:開始|スタート|へ|される|された|を予定|予定)|"
    r"正式リリース|正式版.{0,6}(?:配信|リリース|発売)|"
    r"(?:アーリーアクセス|早期アクセス)(?:開始|配信|版.{0,4}発売)|"
    r"(?:Steam|PC|Switch\s*2?|PS5|PS4|Xbox|コンソール|家庭用|iOS|Android)版.{0,16}(?:発売|配信|リリース|決定|発表)|"
    r"ストアページ.{0,6}(?:公開|オープン)|"
    r"(?:初公開|お披露目|発表トレーラー|アナウンスメント)|"
    r"予約(?:受付)?開始|"
    r"(?:新型|新モデル|次世代|新製品).{0,10}(?:ハード|本体|ゲーム機|GPU|グラボ|GeForce|RTX|Radeon|"
    r"ゲーミングPC|携帯ゲーミングPC|Steam\s*Deck|Switch\s*2|PS5|PS6|Xbox|コントローラー|"
    r"モニター|ヘッドセット|VR|マウス|キーボード|デバイス)|"
    r"(?:Switch\s*2|PS5|PS6|Xbox|Steam\s*Deck|GeForce|RTX|Radeon|ゲーミングモニター|ゲーミングPC|"
    r"コントローラー|アーケードコントローラー|アケコン|VRヘッドセット).{0,18}(?:発売|発表|予約|登場)"
)

# Extra buzz weight for notable software/hardware launches & reveals
LAUNCH_IMPACT_RE = re.compile(
    r"完全新作|リメイク|リマスター|次世代|Switch\s*2|PS5|Steam|正式リリース|本日発売|発売開始|"
    r"Nintendo Direct|State of Play|任天堂|カプコン|スクエニ|フロム|セガ|コナミ|バンナム|ソニー|Valve|NVIDIA|AMD"
)

TRUSTED_GAME_DOMAINS = (
    "automaton-media.com",
    "news.denfaminicogamer.jp",
    "4gamer.net",
    "game.watch.impress.co.jp",
    "gamespark.jp",
    "jp.ign.com",
    "famitsu.com",
    "inside-games.jp",
    "dengekionline.com",
)


@dataclass(frozen=True)
class GameFeedSpec:
    source_id: str
    source_name: str
    url: str
    max_items: int = 40
    editorial_weight: float = 1.0


GAME_FEEDS: list[GameFeedSpec] = [
    GameFeedSpec(
        source_id="automaton",
        source_name="AUTOMATON",
        url="https://automaton-media.com/feed/",
        max_items=45,
        editorial_weight=3.0,
    ),
    GameFeedSpec(
        source_id="denfami",
        source_name="電ファミニコゲーマー",
        url="https://news.denfaminicogamer.jp/feed",
        max_items=45,
        editorial_weight=2.8,
    ),
    GameFeedSpec(
        source_id="gamewatch",
        source_name="GAME Watch",
        url="https://game.watch.impress.co.jp/data/rss/1.0/gmw/feed.rdf",
        max_items=35,
        editorial_weight=2.6,
    ),
    GameFeedSpec(
        source_id="4gamer",
        source_name="4Gamer.net",
        url="https://www.4gamer.net/rss/index.xml",
        max_items=60,
        editorial_weight=2.2,
    ),
    GameFeedSpec(
        source_id="gamespark",
        source_name="Game*Spark",
        url="https://www.gamespark.jp/rss/index.rdf",
        max_items=45,
        editorial_weight=2.2,
    ),
    GameFeedSpec(
        source_id="ign_japan",
        source_name="IGN Japan",
        url="https://jp.ign.com/games.xml",
        max_items=35,
        editorial_weight=2.4,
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


def _canonical_url(url: str) -> str:
    u = url.strip()
    if u.startswith("http://www.gamespark.jp/"):
        u = "https://" + u[len("http://") :]
    return u


def _extract_quoted_topics(title: str) -> list[str]:
    topics = re.findall(r"[『「]([^』」]{2,26})[』」]", title)
    return [normalize_title_key(t) for t in topics if len(normalize_title_key(t)) >= 2]


def is_new_game_or_hardware_release(title: str) -> bool:
    """Return True only when headline is about a new game/hardware announcement or release."""
    if not title:
        return False
    if NON_RELEASE_EXCLUDE_RE.search(title):
        return False
    return bool(NEW_ANNOUNCE_RELEASE_RE.search(title))


def _parse_game_rss(xml_text: str, spec: GameFeedSpec) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    entries = [e for e in root.iter() if _local_name(e.tag) in ("item", "entry")]

    items: list[dict[str, Any]] = []
    for entry in entries[: spec.max_items]:
        title = clean_text(_child_text(entry, "title"), 220)
        if not title:
            continue

        link = _child_text(entry, "link")
        if not link:
            for child in entry:
                if _local_name(child.tag) == "link" and child.attrib.get("href"):
                    link = child.attrib["href"].strip()
                    break
        if not link:
            continue
        link = _canonical_url(link)

        pub_raw = _child_text(entry, "pubdate", "published", "updated", "date")
        published_at = parse_datetime_to_jst_iso(pub_raw)

        desc_raw = _child_text(entry, "description", "summary", "content")
        img = extract_first_img_from_html(desc_raw)
        raw_summary = clean_text(desc_raw, 220)
        if raw_summary and normalize_title_key(raw_summary) == normalize_title_key(title):
            raw_summary = ""

        items.append(
            {
                "id": make_article_id("game", spec.source_id, link),
                "category": "game",
                "source_id": spec.source_id,
                "source_name": spec.source_name,
                "title": title,
                "url": link,
                "image_url": img,
                "published_at": published_at,
                "raw_summary": raw_summary,
                "article_summary": "",
                "topic_bucket": "game",
                "buzz_score": spec.editorial_weight,
                "enriched": 0,
            }
        )
    return items


async def _fetch_single_game_feed(
    client: httpx.AsyncClient, spec: GameFeedSpec
) -> SourceFetchResult:
    try:
        resp = await client.get(
            spec.url,
            headers=DEFAULT_HEADERS,
            timeout=11.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
        items = _parse_game_rss(resp.text, spec)
        return SourceFetchResult(
            source_id=spec.source_id,
            category="game",
            source_name=spec.source_name,
            status="ok" if items else "partial",
            items=items,
            message=f"{len(items)}件取得",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id=spec.source_id,
            category="game",
            source_name=spec.source_name,
            status="error",
            items=[],
            message=f"取得失敗: {type(exc).__name__}",
        )


def _domain_to_source_name(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    mapping = {
        "automaton-media.com": "AUTOMATON",
        "news.denfaminicogamer.jp": "電ファミニコゲーマー",
        "4gamer.net": "4Gamer.net",
        "game.watch.impress.co.jp": "GAME Watch",
        "gamespark.jp": "Game*Spark",
        "jp.ign.com": "IGN Japan",
        "famitsu.com": "ファミ通.com",
        "inside-games.jp": "インサイド",
        "dengekionline.com": "電撃オンライン",
    }
    for dom, label in mapping.items():
        if dom in host:
            return label
    return "ゲーム新作ニュース"


async def _fetch_hatena_game_hotentry(client: httpx.AsyncClient) -> tuple[set[str], list[dict[str, Any]]]:
    """Fetch Hatena Bookmark game hotentry RSS (restricted to trusted game domains & new releases)."""
    hot_urls: set[str] = set()
    extra_items: list[dict[str, Any]] = []
    try:
        resp = await client.get(
            HATENA_GAME_HOT_RSS,
            headers=DEFAULT_HEADERS,
            timeout=10.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for elem in root.iter():
            if _local_name(elem.tag) != "item":
                continue
            link = _canonical_url(_child_text(elem, "link"))
            title = clean_text(_child_text(elem, "title"), 220)
            title = re.sub(
                r"\s*[-–—|｜]\s*(?:AUTOMATON|電ファミニコゲーマー|4Gamer\.net|GAME Watch|Game\*Spark|IGN Japan|ファミ通\.com)\s*$",
                "",
                title,
                flags=re.I,
            ).strip()
            if not link or not title:
                continue
            host = (urlparse(link).hostname or "").lower()
            if not any(dom in host for dom in TRUSTED_GAME_DOMAINS):
                continue
            if not is_new_game_or_hardware_release(title):
                continue
            hot_urls.add(link)
            bm_count = 0
            for child in elem:
                if _local_name(child.tag) == "bookmarkcount" and child.text:
                    try:
                        bm_count = int(child.text.strip())
                    except ValueError:
                        pass
            pub_raw = _child_text(elem, "date", "pubdate")
            desc_raw = _child_text(elem, "description")
            extra_items.append(
                {
                    "id": make_article_id("game", "hatena_game", link),
                    "category": "game",
                    "source_id": "hatena_game",
                    "source_name": _domain_to_source_name(link),
                    "title": title,
                    "url": link,
                    "image_url": "",
                    "published_at": parse_datetime_to_jst_iso(pub_raw),
                    "raw_summary": clean_text(desc_raw, 220),
                    "article_summary": "",
                    "topic_bucket": "game",
                    "buzz_score": 12.0 + min(30.0, bm_count * 0.25),
                    "enriched": 0,
                }
            )
    except Exception:
        pass
    return hot_urls, extra_items


async def _fetch_hatena_counts(client: httpx.AsyncClient, urls: list[str]) -> dict[str, int]:
    """Batch-fetch Hatena Bookmark counts (<=45 URLs per request)."""
    counts: dict[str, int] = {}
    unique_urls = list(dict.fromkeys(urls))
    for i in range(0, len(unique_urls), 45):
        batch = unique_urls[i : i + 45]
        try:
            resp = await client.get(
                HATENA_COUNT_API,
                params=[("url", u) for u in batch],
                headers=DEFAULT_HEADERS,
                timeout=8.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    for k, v in data.items():
                        counts[k] = max(counts.get(k, 0), int(v or 0))
        except Exception:
            continue
    return counts


def select_high_attention_game_articles(
    candidates: list[dict[str, Any]],
    *,
    hatena_counts: dict[str, int],
    hatena_hot_urls: set[str],
    max_total: int = 24,
    max_per_source: int = 6,
) -> list[dict[str, Any]]:
    """Keep ONLY software/hardware new announcements & releases, ranked by attention."""
    # Pre-filter strictly to new announcements & releases
    release_candidates = [
        item for item in candidates if is_new_game_or_hardware_release(item.get("title", ""))
    ]

    # Count cross-media topic mentions across matching release announcements
    topic_sources: dict[str, set[str]] = {}
    for item in release_candidates:
        for topic in _extract_quoted_topics(item["title"]):
            topic_sources.setdefault(topic, set()).add(item["source_name"])

    scored: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()

    for item in release_candidates:
        url = _canonical_url(item["url"])
        tkey = normalize_title_key(item["title"])[:28]
        if url in seen_urls or (tkey and tkey in seen_titles):
            continue

        seen_urls.add(url)
        if tkey:
            seen_titles.add(tkey)

        bm = hatena_counts.get(url, 0)
        is_hot = url in hatena_hot_urls

        score = float(item.get("buzz_score", 2.0))
        if is_hot:
            score += 14.0
        if bm > 0:
            score += min(28.0, bm * 0.45)

        topics = _extract_quoted_topics(item["title"])
        cross_media = max((len(topic_sources.get(t, set())) for t in topics), default=1)
        if cross_media >= 2:
            score += (cross_media - 1) * 5.0

        matches = LAUNCH_IMPACT_RE.findall(item["title"])
        if matches:
            score += min(8.0, len(set(matches)) * 2.2)

        copied = dict(item)
        copied["url"] = url
        copied["buzz_score"] = round(score, 2)
        scored.append(copied)

    scored.sort(key=lambda x: (x["buzz_score"], x["published_at"]), reverse=True)

    # Enforce source diversity & deduplicate identical release stories covered by multiple outlets
    selected: list[dict[str, Any]] = []
    per_source: Counter[str] = Counter()
    seen_topic_clusters: list[set[str]] = []
    for item in scored:
        src = item["source_name"]
        if per_source[src] >= max_per_source:
            continue
        q_topics = set(_extract_quoted_topics(item["title"]))
        nouns = set(re.findall(r"[一-龥]{2,}|[ァ-ヶー]{3,}|[A-Za-z0-9]{3,}", item["title"]))
        cluster_sig = q_topics | nouns
        if any(
            len(cluster_sig & prev) >= 3
            or (q_topics and len(q_topics & prev) >= 1 and len(cluster_sig & prev) >= 2)
            for prev in seen_topic_clusters
        ):
            continue
        selected.append(item)
        per_source[src] += 1
        if cluster_sig:
            seen_topic_clusters.append(cluster_sig)
        if len(selected) >= max_total:
            break

    return selected


async def fetch_game_feeds(client: httpx.AsyncClient) -> list[SourceFetchResult]:
    feed_results, (hot_urls, hatena_extras) = await asyncio.gather(
        asyncio.gather(*(_fetch_single_game_feed(client, spec) for spec in GAME_FEEDS)),
        _fetch_hatena_game_hotentry(client),
    )
    results = list(feed_results)

    all_candidates: list[dict[str, Any]] = []
    for res in results:
        all_candidates.extend(res.items)
    all_candidates.extend(hatena_extras)

    # Only query Hatena counts for articles that pass the release/announcement filter
    filtered_urls = [
        c["url"] for c in all_candidates if is_new_game_or_hardware_release(c.get("title", ""))
    ]
    hatena_counts = await _fetch_hatena_counts(client, filtered_urls)

    curated = select_high_attention_game_articles(
        all_candidates,
        hatena_counts=hatena_counts,
        hatena_hot_urls=hot_urls,
        max_total=24,
        max_per_source=6,
    )

    by_source: dict[str, list[dict[str, Any]]] = {}
    for item in curated:
        by_source.setdefault(item["source_id"], []).append(item)

    for res in results:
        kept = by_source.pop(res.source_id, [])
        raw_cnt = len(res.items)
        res.items = kept
        if res.status == "ok":
            res.message = f"{raw_cnt}件中 新作発表・新発売 {len(kept)}件を厳選"

    if "hatena_game" in by_source:
        hot_kept = by_source["hatena_game"]
        results.append(
            SourceFetchResult(
                source_id="hatena_game",
                category="game",
                source_name="はてブ ゲーム注目",
                status="ok",
                items=hot_kept,
                message=f"話題の新作・新発売 {len(hot_kept)}件を採用",
            )
        )

    return results

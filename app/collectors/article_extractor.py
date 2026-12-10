"""Article HTML fetcher, thumbnail extractor, and Japanese extractive summarizer."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.collectors.common import (
    DEFAULT_HEADERS,
    clean_text,
    is_valid_image_url,
    normalize_title_key,
    parse_datetime_to_jst_iso,
)

# Boilerplate phrases that must never appear in an article summary
BOILERPLATE_RE = re.compile(
    r"JavaScriptの設定を有効|朝夕刊や電子版ではお伝えしきれない|有料会員|無料会員|会員登録|"
    r"ログインして|この記事は会員限定|残り\d+文字|著作権は|無断転載|ご利用にあたって|"
    r"Cookie|プライバシーポリシー|おすすめ記事|関連記事|あわせて読みたい|ランキング|"
    r"Google ニュースが世界中の|記事の全文を読む|サブスクリプション|購読のお申し込み|"
    r"フォローしてください|メールマガジン|コメントを投稿|アプリで読む|Yahoo!ニュースのすべての機能"
)

# Leading media dateline tags like "【読売新聞】", "[北京 10日 ロイター] - ", "Julia Payne［ブリュッセル 10日 ロイター］ - "
PREFIX_STRIP_RE = re.compile(
    r"^(?:[A-Za-z .'\-]{2,40}\s*)?(?:【[^】]{1,24}】\s*|[\[\［][^\]\］]{2,36}[\]\］]\s*[-－—:：]?\s*|（[^）]{1,16}）\s*)+"
)

# Site-specific preferred CSS selectors for clean article body paragraphs
SITE_BODY_SELECTORS: dict[str, list[str]] = {
    "yomiuri.co.jp": [".p-main-contents p", "article p", ".article-body p"],
    "asahi.com": [".nfyQp p", "article .ArticleText p", "article p"],
    "sankei.com": [".article-body p", "article p"],
    "news.yahoo.co.jp": [".article_body p", "article p"],
    "automaton-media.com": [".entry-content p", "article p"],
    "news.denfaminicogamer.jp": [".entryContent p", ".entry-content p", "article p"],
    "4gamer.net": [".maintxt p", "#news_body p", ".V2_article_container p"],
    "game.watch.impress.co.jp": [".main-contents p", "#main p", "article p"],
    "gamespark.jp": [".arti-body p", ".article-body p", "article p"],
    "jp.ign.com": [".article-content p", "#id_text p", "article p"],
    "inside-games.jp": [".arti-body p", "article p"],
}

# Paywalled domains where og:description is reliably cleaner than scraped body <p>
PREFER_META_DESC_DOMAINS = (
    "nikkei.com",
    "bloomberg.com",
    "bloomberg.co.jp",
    "news.yahoo.co.jp",  # Yahoo pickup/article og:description is a clean lead summary
)


def _strip_leading_tags(text: str) -> str:
    cleaned = PREFIX_STRIP_RE.sub("", text).strip()
    return cleaned if len(cleaned) >= 20 else text.strip()


def _is_good_paragraph(text: str, title_norm: str) -> bool:
    if not text or len(text) < 28:
        return False
    if BOILERPLATE_RE.search(text):
        return False
    # Must contain Japanese hiragana/katakana/kanji so we skip English footer/credit lines
    if not re.search(r"[ぁ-んァ-ヶ一-龥]", text):
        return False
    norm = normalize_title_key(text)
    if title_norm and norm == title_norm:
        return False
    # Skip photo credits / captions
    if text.endswith("提供") or text.startswith("写真：") or text.startswith("撮影："):
        return False
    return True


def _split_japanese_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？])", text)
    out: list[str] = []
    for p in parts:
        s = p.strip()
        if len(s) >= 12 and not BOILERPLATE_RE.search(s):
            out.append(s)
    return out


def build_extractive_summary(
    paragraphs: list[str],
    meta_desc: str,
    title: str,
    *,
    prefer_meta: bool = False,
    max_chars: int = 165,
) -> str:
    """Create a crisp 2-3 sentence Japanese summary directly readable on a card."""
    title_norm = normalize_title_key(title)
    clean_meta = _strip_leading_tags(clean_text(meta_desc, 360))
    if clean_meta and BOILERPLATE_RE.search(clean_meta):
        clean_meta = ""

    candidates: list[str] = []
    if prefer_meta and clean_meta:
        candidates.append(clean_meta)

    for p in paragraphs:
        cp = _strip_leading_tags(clean_text(p, 420))
        if _is_good_paragraph(cp, title_norm):
            candidates.append(cp)

    if not prefer_meta and clean_meta and _is_good_paragraph(clean_meta, title_norm):
        candidates.append(clean_meta)

    if not candidates:
        return clean_meta[:max_chars] if clean_meta else ""

    # Combine lead sentences cleanly up to max_chars without mid-sentence cutoff if possible
    chosen: list[str] = []
    seen_norms: set[str] = set()
    total_len = 0

    for block in candidates[:5]:
        sentences = _split_japanese_sentences(block) or [block]
        for idx_s, sent in enumerate(sentences):
            # Drop truncated trailing fragment from og:description when more blocks exist
            if idx_s > 0 and not re.search(r"[。！？!?…」』]$", sent) and len(candidates) > 1:
                continue
            snorm = normalize_title_key(sent)
            if not snorm or snorm in seen_norms:
                continue
            if any(snorm[:22] in prev or prev[:22] in snorm for prev in seen_norms if len(snorm) >= 22 and len(prev) >= 22):
                continue
            if title_norm and (snorm == title_norm or (len(snorm) < 40 and snorm in title_norm)):
                continue
            seen_norms.add(snorm)

            if total_len + len(sent) <= max_chars:
                chosen.append(sent)
                total_len += len(sent)
                if total_len >= 105 or len(chosen) >= 3:
                    break
            elif not chosen:
                # First sentence itself is longer than max_chars: truncate cleanly
                chosen.append(sent[: max_chars - 1].rstrip("、, ") + "…")
                total_len = max_chars
                break
            else:
                break
        if total_len >= 105 or len(chosen) >= 3:
            break

    result = "".join(chosen).strip()
    # If meta_desc was truncated mid-word without punctuation and we got a short string, tidy ending
    if result and len(result) > max_chars:
        result = result[: max_chars - 1].rstrip("、, ") + "…"
    return result


def _extract_json_ld_meta(soup: BeautifulSoup) -> tuple[str, str, str]:
    body_text = ""
    img_url = ""
    pub_raw = ""
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        objs = data if isinstance(data, list) else [data]
        for obj in objs:
            if not isinstance(obj, dict):
                continue
            if "@graph" in obj and isinstance(obj["@graph"], list):
                objs.extend(o for o in obj["@graph"] if isinstance(o, dict))
                continue
            if not body_text and isinstance(obj.get("articleBody"), str):
                body_text = obj["articleBody"]
            if not pub_raw and isinstance(obj.get("datePublished"), str):
                pub_raw = obj["datePublished"]
            if not img_url and obj.get("image"):
                im = obj["image"]
                if isinstance(im, str):
                    img_url = im
                elif isinstance(im, list) and im:
                    first = im[0]
                    img_url = first if isinstance(first, str) else (first.get("url", "") if isinstance(first, dict) else "")
                elif isinstance(im, dict):
                    img_url = im.get("url", "")
    return body_text, img_url, pub_raw


def extract_from_html(html_text: str, url: str, title: str) -> dict[str, str]:
    """Extract thumbnail image URL, concise Japanese summary, and publish timestamp from HTML."""
    soup = BeautifulSoup(html_text, "lxml")
    host = (urlparse(url).hostname or "").lower()

    # 1. Thumbnail extraction (og:image -> twitter:image -> JSON-LD image)
    image_url = ""
    for attrs in (
        {"property": "og:image"},
        {"name": "twitter:image"},
        {"name": "twitter:image:src"},
        {"property": "og:image:secure_url"},
    ):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            cand = urljoin(url, tag["content"].strip())
            if is_valid_image_url(cand):
                image_url = cand
                break

    ld_body, ld_img, ld_pub = _extract_json_ld_meta(soup)
    if not image_url and ld_img:
        cand = urljoin(url, ld_img.strip())
        if is_valid_image_url(cand):
            image_url = cand

    # Publish time (useful for Bloomberg homepage articles)
    published_at = ""
    for attrs in (
        {"property": "article:published_time"},
        {"name": "parsely-pub-date"},
        {"name": "pubdate"},
    ):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            published_at = parse_datetime_to_jst_iso(tag["content"].strip())
            break
    if not published_at and ld_pub:
        published_at = parse_datetime_to_jst_iso(ld_pub)

    # 2. Meta description
    meta_desc = ""
    for attrs in (
        {"property": "og:description"},
        {"name": "description"},
        {"name": "twitter:description"},
    ):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            meta_desc = tag["content"].strip()
            if len(meta_desc) >= 24:
                break

    # 3. Body paragraphs (site-specific selectors first, then generic <article>)
    paragraphs: list[str] = []
    if ld_body and len(ld_body) >= 40:
        paragraphs.append(ld_body)

    selectors: list[str] = []
    for dom, sels in SITE_BODY_SELECTORS.items():
        if dom in host:
            selectors = sels
            break
    if not selectors:
        selectors = ["article p", "main p", ".entry-content p", ".article-body p"]

    for sel in selectors:
        nodes = soup.select(sel)
        if nodes:
            for node in nodes[:12]:
                txt = node.get_text(" ", strip=True)
                if len(txt) >= 25:
                    paragraphs.append(txt)
            if len(paragraphs) >= 3:
                break

    # 4Gamer sometimes puts lead text directly inside div.maintxt without <p>
    if "4gamer.net" in host and len(paragraphs) < 2:
        main_div = soup.select_one(".maintxt") or soup.select_one("#news_body")
        if main_div:
            raw_txt = main_div.get_text(" ", strip=True)
            if len(raw_txt) >= 40:
                paragraphs.append(raw_txt)

    prefer_meta = any(dom in host for dom in PREFER_META_DESC_DOMAINS)
    summary = build_extractive_summary(
        paragraphs=paragraphs,
        meta_desc=meta_desc,
        title=title,
        prefer_meta=prefer_meta,
    )

    return {
        "article_summary": summary,
        "image_url": image_url,
        "published_at": published_at if "bloomberg.com" in host else "",
    }


async def fetch_and_extract_article(
    client: httpx.AsyncClient,
    article: dict[str, Any],
    semaphore: asyncio.Semaphore,
) -> dict[str, str]:
    url = article.get("url", "")
    title = article.get("title", "")
    if not url or "news.google.com" in url:
        return {"article_summary": "", "image_url": ""}

    async with semaphore:
        try:
            resp = await client.get(
                url,
                headers=DEFAULT_HEADERS,
                timeout=9.0,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                return {"article_summary": "", "image_url": ""}
            ctype = (resp.headers.get("content-type") or "").lower()
            if "html" not in ctype and "xml" not in ctype:
                return {"article_summary": "", "image_url": ""}
            # Fix Shift-JIS / EUC-JP encoding (e.g. 4Gamer / GAME Watch older pages)
            if resp.encoding and resp.encoding.lower() in ("iso-8859-1", "latin-1"):
                resp.encoding = resp.apparent_encoding or "utf-8"
            return extract_from_html(resp.text, str(resp.url), title)
        except Exception:
            return {"article_summary": "", "image_url": ""}

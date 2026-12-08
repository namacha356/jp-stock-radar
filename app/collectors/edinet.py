"""EDINET API v2 collector (大量保有報告書・TOB・臨時報告書・有価証券報告書等) + fallback RSS."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from urllib.parse import quote_plus

import httpx

from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    normalize_tse_code,
    parse_datetime_to_jst_iso,
)
from app.db import make_item_id, now_jst

EDINET_LIST_URL = "https://api.edinet-fsa.go.jp/api/v2/documents.json"

# Stock-moving EDINET docTypeCode mapping
IMPORTANT_DOC_TYPES: dict[str, str] = {
    "350": "大量保有報告書",
    "360": "変更報告書(大量保有)",
    "240": "公開買付届出書(TOB)",
    "250": "公開買付報告書",
    "270": "意見表明報告書(TOB)",
    "180": "臨時報告書",
    "120": "有価証券報告書",
    "140": "四半期報告書",
    "160": "半期報告書",
    "030": "有価証券届出書",
}


async def _fetch_edinet_api(
    client: httpx.AsyncClient, api_key: str
) -> SourceFetchResult:
    today = now_jst()
    collected: list[dict] = []
    used_date = ""

    for offset in range(0, 5):
        day = today - timedelta(days=offset)
        date_str = day.strftime("%Y-%m-%d")
        try:
            resp = await client.get(
                EDINET_LIST_URL,
                params={"date": date_str, "type": 2, "Subscription-Key": api_key},
                headers=DEFAULT_HEADERS,
                timeout=15.0,
            )
            if resp.status_code in (401, 403):
                return SourceFetchResult(
                    source_id="edinet",
                    category="edinet",
                    source_name="EDINET (金融庁)",
                    status="error",
                    items=[],
                    message="EDINET APIキーが無効または期限切れです。設定から確認してください。",
                )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return SourceFetchResult(
                source_id="edinet",
                category="edinet",
                source_name="EDINET (金融庁)",
                status="error",
                items=[],
                message=f"EDINET API取得エラー: {type(exc).__name__}",
            )

        results = payload.get("results") or []
        day_items: list[dict] = []
        for doc in results:
            doc_type = str(doc.get("docTypeCode") or "")
            if doc_type not in IMPORTANT_DOC_TYPES:
                continue
            if doc.get("withdrawalStatus") == "1":
                continue

            doc_id = doc.get("docID", "")
            filer = clean_text(doc.get("filerName", ""), 120)
            desc = clean_text(doc.get("docDescription", ""), 200)
            if not doc_id or not desc:
                continue

            stock_code = normalize_tse_code(doc.get("secCode", ""))
            # For 大量保有報告書, secCode is sometimes on issuerEdinetCode or empty; keep filer clearly shown
            type_label = IMPORTANT_DOC_TYPES[doc_type]
            title = f"【{type_label}】{filer} — {desc}" if filer else desc
            submitted = parse_datetime_to_jst_iso(doc.get("submitDateTime", date_str))
            doc_url = f"https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?{doc_id}"

            summary_parts = [f"提出者: {filer}"] if filer else []
            if stock_code:
                summary_parts.append(f"証券コード: {stock_code}")
            if doc.get("periodStart") and doc.get("periodEnd"):
                summary_parts.append(f"対象期間: {doc['periodStart']}〜{doc['periodEnd']}")

            day_items.append(
                {
                    "id": make_item_id("edinet", "edinet", doc_id),
                    "category": "edinet",
                    "source_id": "edinet",
                    "source_name": "EDINET (金融庁)",
                    "title": title,
                    "summary": " / ".join(summary_parts),
                    "url": doc_url,
                    "published_at": submitted,
                    "stock_code": stock_code,
                    "company_name": filer,
                }
            )

        if day_items:
            collected.extend(day_items)
            used_date = date_str
            if offset == 0 and len(collected) < 10:
                continue
            break

    return SourceFetchResult(
        source_id="edinet",
        category="edinet",
        source_name="EDINET (金融庁)",
        status="ok" if collected else "partial",
        items=collected[:100],
        message=f"EDINET API v2より取得（{used_date}）" if collected else "直近の重要提出書類なし",
    )


async def _fetch_edinet_news_fallback(client: httpx.AsyncClient) -> SourceFetchResult:
    """When EDINET API key is not set yet, fetch 大量保有報告書 & TOB news headlines."""
    query = quote_plus("(大量保有報告書 OR 変更報告書 OR 公開買付 OR EDINET) 5% 株")
    url = f"https://news.google.com/rss/search?q={query}&hl=ja&gl=JP&ceid=JP:ja"
    try:
        resp = await client.get(url, headers=DEFAULT_HEADERS, timeout=12.0, follow_redirects=True)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items: list[dict] = []
        for entry in list(root.iter("item"))[:20]:
            title_el = entry.find("title")
            link_el = entry.find("link")
            pub_el = entry.find("pubDate")
            title = clean_text(title_el.text if title_el is not None else "", 260)
            link = (link_el.text or "").strip() if link_el is not None else ""
            if not title or not link:
                continue
            title = re.sub(r"\s*[-–—]\s*[^-–—]{2,30}$", "", title).strip()
            items.append(
                {
                    "id": make_item_id("edinet", "edinet_rss", link),
                    "category": "edinet",
                    "source_id": "edinet",
                    "source_name": "EDINET関連 (速報RSS)",
                    "title": title,
                    "summary": "※設定画面で無料の金融庁EDINET APIキーを登録すると一次提出書類を直接取得できます。",
                    "url": link,
                    "published_at": parse_datetime_to_jst_iso(pub_el.text if pub_el is not None else ""),
                    "stock_code": "",
                    "company_name": "",
                }
            )
        return SourceFetchResult(
            source_id="edinet",
            category="edinet",
            source_name="EDINET (金融庁)",
            status="needs_key",
            items=items,
            message="EDINET APIキー未設定のため大量保有・TOB関連ニュースで補完中（設定から無料キー登録可能）",
        )
    except Exception as exc:
        return SourceFetchResult(
            source_id="edinet",
            category="edinet",
            source_name="EDINET (金融庁)",
            status="needs_key",
            items=[],
            message=f"EDINET APIキー未設定（補完取得も失敗: {type(exc).__name__}）",
        )


async def fetch_edinet(client: httpx.AsyncClient, api_key: str) -> SourceFetchResult:
    if api_key and api_key.strip():
        return await _fetch_edinet_api(client, api_key.strip())
    return await _fetch_edinet_news_fallback(client)

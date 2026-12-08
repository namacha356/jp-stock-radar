"""TDnet (適時開示) collector — TSE direct HTML + Yanoshin API fallback."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.analyzer import is_buyback_status_only
from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    normalize_tse_code,
    parse_datetime_to_jst_iso,
)
from app.db import JST, make_item_id, now_jst

TDNET_BASE = "https://www.release.tdnet.info/inbs/"
YANOSHIN_URL = "https://webapi.yanoshin.jp/webapi/tdnet/list/recent.json?limit=80"


async def _fetch_tdnet_day(
    client: httpx.AsyncClient, date_str: str, max_pages: int = 4
) -> list[dict]:
    items: list[dict] = []
    seen_urls: set[str] = set()

    for page in range(1, max_pages + 1):
        url = f"{TDNET_BASE}I_list_{page:03d}_{date_str}.html"
        try:
            resp = await client.get(url, headers=DEFAULT_HEADERS, timeout=12.0)
        except Exception:
            break

        if resp.status_code == 404:
            break
        if resp.status_code != 200:
            break

        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "lxml")
        table = soup.find("table", id="main-list-table")
        if not table:
            break

        rows = table.find_all("tr")
        if not rows:
            break

        for tr in rows:
            tds = tr.find_all("td")
            if len(tds) < 4:
                continue

            time_txt = clean_text(tds[0].get_text(), 20)
            code_raw = clean_text(tds[1].get_text(), 10)
            company = clean_text(tds[2].get_text(), 120)
            title_td = tds[3]
            link_tag = title_td.find("a")
            title = clean_text(link_tag.get_text() if link_tag else title_td.get_text(), 280)
            href = link_tag.get("href", "") if link_tag else ""
            pdf_url = urljoin(TDNET_BASE, href) if href else f"{TDNET_BASE}I_main_00.html"

            if not title or pdf_url in seen_urls or is_buyback_status_only(title):
                continue
            seen_urls.add(pdf_url)

            stock_code = normalize_tse_code(code_raw)
            time_match = re.search(r"(\d{1,2}):(\d{2})", time_txt)
            hhmm = f"{int(time_match.group(1)):02d}:{time_match.group(2)}" if time_match else "15:00"
            iso_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]} {hhmm}:00"
            published_at = parse_datetime_to_jst_iso(iso_date)

            exchange = clean_text(tds[5].get_text(), 40) if len(tds) > 5 else ""
            summary_parts = []
            if company:
                summary_parts.append(f"企業: {company}")
            if stock_code:
                summary_parts.append(f"証券コード: {stock_code}")
            if exchange:
                summary_parts.append(f"市場: {exchange}")

            items.append(
                {
                    "id": make_item_id("tdnet", "tdnet", pdf_url or f"{date_str}_{stock_code}_{title}"),
                    "category": "tdnet",
                    "source_id": "tdnet",
                    "source_name": "適時開示 (TDnet)",
                    "title": title,
                    "summary": " / ".join(summary_parts),
                    "url": pdf_url,
                    "published_at": published_at,
                    "stock_code": stock_code,
                    "company_name": company,
                }
            )

    return items


async def _fetch_yanoshin_fallback(client: httpx.AsyncClient) -> list[dict]:
    resp = await client.get(YANOSHIN_URL, headers=DEFAULT_HEADERS, timeout=12.0)
    resp.raise_for_status()
    data = resp.json()
    raw_items = data.get("items", []) if isinstance(data, dict) else []
    results: list[dict] = []

    for entry in raw_items:
        td = entry.get("Tdnet", entry) if isinstance(entry, dict) else {}
        title = clean_text(td.get("title", ""), 280)
        if not title or is_buyback_status_only(title):
            continue
        company = clean_text(td.get("company_name", ""), 120)
        stock_code = normalize_tse_code(td.get("company_code", ""))
        doc_url = td.get("document_url") or f"{TDNET_BASE}I_main_00.html"
        pubdate = parse_datetime_to_jst_iso(td.get("pubdate", ""))
        markets = clean_text(td.get("markets_string", ""), 40)
        summary = " / ".join(
            part
            for part in [
                f"企業: {company}" if company else "",
                f"証券コード: {stock_code}" if stock_code else "",
                f"市場: {markets}" if markets else "",
            ]
            if part
        )
        results.append(
            {
                "id": make_item_id("tdnet", "tdnet", doc_url or f"{pubdate}_{stock_code}_{title}"),
                "category": "tdnet",
                "source_id": "tdnet",
                "source_name": "適時開示 (TDnet)",
                "title": title,
                "summary": summary,
                "url": doc_url,
                "published_at": pubdate,
                "stock_code": stock_code,
                "company_name": company,
            }
        )
    return results


async def fetch_tdnet(client: httpx.AsyncClient) -> SourceFetchResult:
    today = now_jst()
    collected: list[dict] = []
    used_date = ""

    # Try today and up to 4 prior days (handles weekends, holidays, early morning)
    for offset in range(0, 5):
        target_day = today - timedelta(days=offset)
        date_str = target_day.strftime("%Y%m%d")
        day_items = await _fetch_tdnet_day(client, date_str, max_pages=3)
        if day_items:
            collected.extend(day_items)
            used_date = target_day.strftime("%Y/%m/%d")
            # If today had very few morning items, also grab the previous trading day
            if offset == 0 and len(collected) < 15:
                continue
            break

    if collected:
        return SourceFetchResult(
            source_id="tdnet",
            category="tdnet",
            source_name="適時開示 (TDnet)",
            status="ok",
            items=collected[:180],
            message=f"東証TDnetより取得（直近開示日: {used_date}）",
        )

    # Fallback to Yanoshin TDnet JSON API
    try:
        fallback_items = await _fetch_yanoshin_fallback(client)
        if fallback_items:
            return SourceFetchResult(
                source_id="tdnet",
                category="tdnet",
                source_name="適時開示 (TDnet)",
                status="ok",
                items=fallback_items,
                message="TDnet補完APIより取得",
            )
    except Exception as exc:
        return SourceFetchResult(
            source_id="tdnet",
            category="tdnet",
            source_name="適時開示 (TDnet)",
            status="error",
            items=[],
            message=f"取得失敗: {exc}",
        )

    return SourceFetchResult(
        source_id="tdnet",
        category="tdnet",
        source_name="適時開示 (TDnet)",
        status="partial",
        items=[],
        message="直近の適時開示が見つかりませんでした（休場日など）",
    )

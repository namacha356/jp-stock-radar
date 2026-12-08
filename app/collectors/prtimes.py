"""PR TIMES press release collector (corporate announcements & product catalysts)."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx

from app.collectors.common import (
    DEFAULT_HEADERS,
    SourceFetchResult,
    clean_text,
    parse_datetime_to_jst_iso,
)
from app.db import make_item_id

PRTIMES_URLS = [
    "https://prtimes.jp/index.rdf",
    "https://prtimes.jp/companyrdf.php?company_id=all",
]


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


async def fetch_prtimes(client: httpx.AsyncClient) -> SourceFetchResult:
    last_error = ""
    for feed_url in PRTIMES_URLS:
        try:
            resp = await client.get(
                feed_url,
                headers=DEFAULT_HEADERS,
                timeout=12.0,
                follow_redirects=True,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.text)

            items: list[dict] = []
            for elem in root.iter():
                if _local_name(elem.tag) not in ("item", "entry"):
                    continue
                title = clean_text(_child_text(elem, "title"), 260)
                link = _child_text(elem, "link")
                if not title or not link:
                    continue

                pub_raw = _child_text(elem, "date", "pubdate", "published", "updated")
                creator = clean_text(_child_text(elem, "creator", "author"), 100)
                desc = clean_text(_child_text(elem, "description", "summary"), 240)

                items.append(
                    {
                        "id": make_item_id("prtimes", "prtimes", link),
                        "category": "prtimes",
                        "source_id": "prtimes",
                        "source_name": "PR TIMES",
                        "title": title,
                        "summary": desc,
                        "url": link,
                        "published_at": parse_datetime_to_jst_iso(pub_raw),
                        "stock_code": "",
                        "company_name": creator,
                    }
                )
                if len(items) >= 40:
                    break

            if items:
                return SourceFetchResult(
                    source_id="prtimes",
                    category="prtimes",
                    source_name="PR TIMES",
                    status="ok",
                    items=items,
                    message=f"{len(items)}件取得",
                )
        except Exception as exc:
            last_error = f"{type(exc).__name__}"
            continue

    return SourceFetchResult(
        source_id="prtimes",
        category="prtimes",
        source_name="PR TIMES",
        status="error",
        items=[],
        message=f"PR TIMES RSS取得失敗: {last_error or '空のフィード'}",
    )

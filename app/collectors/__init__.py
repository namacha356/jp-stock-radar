"""Collector orchestrator."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.collectors.common import SourceFetchResult
from app.collectors.edinet import fetch_edinet
from app.collectors.news_rss import fetch_news_feeds
from app.collectors.prtimes import fetch_prtimes
from app.collectors.tdnet import fetch_tdnet


async def collect_all_sources(settings: dict[str, Any]) -> list[SourceFetchResult]:
    enabled = settings.get("enabled_sources") or {}
    edinet_key = settings.get("edinet_api_key", "")

    async with httpx.AsyncClient(http2=False) as client:
        coros = []
        if enabled.get("tdnet", True):
            coros.append(fetch_tdnet(client))
        if enabled.get("news", True):
            coros.append(fetch_news_feeds(client))
        if enabled.get("edinet", True):
            coros.append(fetch_edinet(client, edinet_key))
        if enabled.get("prtimes", True):
            coros.append(fetch_prtimes(client))

        raw_results = await asyncio.gather(*coros, return_exceptions=True)

    results: list[SourceFetchResult] = []
    for res in raw_results:
        if isinstance(res, list):
            results.extend(res)
        elif isinstance(res, SourceFetchResult):
            results.append(res)
    return results

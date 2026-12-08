"""Shared helpers for async data collectors."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

from app.db import JST, now_jst

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36 JPStockRadar/1.0"
    ),
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


@dataclass
class SourceFetchResult:
    source_id: str
    category: str
    source_name: str
    status: str  # ok | partial | error | needs_key
    items: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""


def clean_text(text: str | None, max_len: int = 400) -> str:
    if not text:
        return ""
    unescaped = html.unescape(text)
    stripped = TAG_RE.sub(" ", unescaped)
    normalized = WS_RE.sub(" ", stripped).strip()
    if len(normalized) > max_len:
        return normalized[: max_len - 1] + "…"
    return normalized


def parse_datetime_to_jst_iso(raw: str | None) -> str:
    if not raw:
        return now_jst().isoformat(timespec="seconds")
    raw = raw.strip()

    # 1. RFC 2822 (standard RSS pubDate)
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST).isoformat(timespec="seconds")
    except Exception:
        pass

    # 2. ISO 8601 (Atom, RDF dc:date, EDINET)
    try:
        iso_candidate = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST).isoformat(timespec="seconds")
    except Exception:
        pass

    # 3. Common Japanese / SQL formats: YYYY-MM-DD HH:MM(:SS) or YYYY/MM/DD HH:MM
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
    ):
        try:
            dt = datetime.strptime(raw, fmt).replace(tzinfo=JST)
            return dt.isoformat(timespec="seconds")
        except Exception:
            continue

    return now_jst().isoformat(timespec="seconds")


def normalize_tse_code(raw_code: str | None) -> str:
    """Normalize TSE 5-char code like '72030' or '285A0' to standard 4-char code."""
    if not raw_code:
        return ""
    c = raw_code.strip().upper()
    if len(c) == 5 and c.endswith("0"):
        return c[:4]
    if re.fullmatch(r"[0-9][0-9A-Z]{2}[0-9A-Z]", c):
        return c
    return ""

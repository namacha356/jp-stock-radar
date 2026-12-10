"""Shared collector helpers for Newsre."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

from app.db import JST, now_jst

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
NON_WORD_RE = re.compile(r"[\s　・、。,.!！?？「」『』（）()\[\]【】\-ー—_:：/／]+")

BAD_IMAGE_PATTERNS = (
    "default.jpg",
    "noimage",
    "no_image",
    "placeholder",
    "favicon",
    "logo_ogp",
    "ogp_default",
    "common/img/ogp",
    "google.com/images",
    "googleusercontent.com/proxy",
    "1x1",
)


@dataclass
class SourceFetchResult:
    source_id: str
    category: str
    source_name: str
    status: str  # ok | partial | error
    items: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""


def clean_text(raw: str | None, max_len: int = 400) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = TAG_RE.sub(" ", text)
    text = text.replace("\u3000", " ").replace("\u200b", "").replace("\u200c", "").replace("\u2060", "")
    text = WS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def normalize_title_key(title: str) -> str:
    t = unicodedata.normalize("NFKC", title or "").lower()
    t = NON_WORD_RE.sub("", t)
    return t


def is_valid_image_url(url: str | None) -> bool:
    if not url:
        return False
    u = url.strip()
    if not (u.startswith("https://") or u.startswith("http://")):
        return False
    lower = u.lower()
    if any(bad in lower for bad in BAD_IMAGE_PATTERNS):
        return False
    return True


def parse_datetime_to_jst_iso(raw: str | None) -> str:
    if not raw or not raw.strip():
        return now_jst().isoformat(timespec="seconds")
    text = raw.strip()

    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST).isoformat(timespec="seconds")
    except Exception:
        pass

    try:
        iso = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST).isoformat(timespec="seconds")
    except Exception:
        pass

    for fmt in (
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y年%m月%d日 %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
    ):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=JST)
            return dt.isoformat(timespec="seconds")
        except Exception:
            continue

    # Yahoo media dateString + timeString like "12/10(木) 21:31"
    m = re.search(r"(\d{1,2})/(\d{1,2})(?:\([^)]+\))?\s+(\d{1,2}):(\d{2})", text)
    if m:
        now = now_jst()
        month, day, hour, minute = map(int, m.groups())
        year = now.year
        # Handle year rollover around Jan 1
        if month == 12 and now.month == 1:
            year -= 1
        try:
            dt = datetime(year, month, day, hour, minute, tzinfo=JST)
            return dt.isoformat(timespec="seconds")
        except Exception:
            pass

    return now_jst().isoformat(timespec="seconds")


def extract_first_img_from_html(snippet: str | None) -> str:
    if not snippet:
        return ""
    m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', snippet, re.I)
    if m and is_valid_image_url(m.group(1)):
        return html.unescape(m.group(1))
    return ""

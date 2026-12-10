"""Daily 3-line digest builder & optional AI summary enhancer (works with zero API key)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.collectors.common import clean_text, normalize_title_key

BUCKET_LABELS: dict[str, str] = {
    "politics": "政治・国内",
    "economy": "経済・市場",
    "world": "国際・外交",
    "general": "主要",
}

# Preferred editorial order when picking a representative story per bucket
SOURCE_PRIORITY: dict[str, int] = {
    "日本経済新聞": 5,
    "読売新聞": 5,
    "ロイター": 5,
    "Bloomberg": 5,
    "朝日新聞": 4,
    "Yahoo!ニュース": 4,
    "産経新聞": 3,
}


def _extract_topic_tokens(title: str) -> set[str]:
    # Extract 2+ char kanji/katakana/latin terms to avoid picking duplicate stories
    tokens = re.findall(r"[一-龥]{2,}|[ァ-ヶー]{3,}|[A-Za-z0-9]{2,}", title)
    stopwords = {"発表", "決定", "方針", "政府", "日本", "国内", "世界", "今年", "来年", "前年", "見通し", "可能性"}
    return {t for t in tokens if t not in stopwords}


def _overlap_ratio(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / max(1, min(len(a), len(b)))


def _compress_to_one_line(article: dict[str, Any], max_chars: int = 86) -> str:
    """Produce a crisp 1-line digest takeaway combining headline and lead if helpful."""
    title = clean_text(article.get("title", ""), 100)
    summary = clean_text(
        article.get("ai_summary") or article.get("article_summary") or article.get("raw_summary") or "",
        160,
    )
    # Use the first complete sentence of summary if it adds clear context and fits nicely
    first_sent = ""
    if summary:
        parts = re.split(r"(?<=[。！？])", summary)
        if parts and len(parts[0].strip()) >= 18:
            first_sent = parts[0].strip()

    # Prefer crisp summary first sentence if it's informative and self-contained; otherwise title
    if first_sent and 28 <= len(first_sent) <= max_chars and not first_sent.endswith("…"):
        return first_sent
    if len(title) <= max_chars:
        return title
    return title[: max_chars - 1].rstrip("、・ ") + "…"


def build_extractive_daily_digest(
    articles: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Build a crisp 3-bullet daily summary covering distinct major topics (no API key needed)."""
    if not articles:
        return []

    # Consider freshest ~45 political/economic articles
    pool = articles[:45]

    def rank_item(a: dict[str, Any]) -> tuple[int, int, str]:
        has_rich = 1 if (a.get("article_summary") or a.get("ai_summary")) else 0
        prio = SOURCE_PRIORITY.get(a.get("source_name", ""), 2)
        return (has_rich, prio, a.get("published_at", ""))

    chosen: list[dict[str, Any]] = []
    chosen_token_sets: list[set[str]] = []
    used_sources: set[str] = set()

    # Pass 1: pick 1 top distinct story from each core bucket (politics, economy, world)
    for bucket in ("politics", "economy", "world"):
        bucket_items = [a for a in pool if a.get("topic_bucket") == bucket]
        bucket_items.sort(key=rank_item, reverse=True)
        for cand in bucket_items:
            toks = _extract_topic_tokens(cand["title"])
            if any(_overlap_ratio(toks, prev) >= 0.45 for prev in chosen_token_sets):
                continue
            # Prefer varied media when possible
            if cand["source_name"] in used_sources and len(bucket_items) > 3:
                continue
            chosen.append(cand)
            chosen_token_sets.append(toks)
            used_sources.add(cand["source_name"])
            break

    # Pass 2: fill up to 3 bullets from remaining freshest distinct stories
    if len(chosen) < 3:
        remaining = sorted(pool, key=rank_item, reverse=True)
        chosen_ids = {c["id"] for c in chosen}
        for cand in remaining:
            if cand["id"] in chosen_ids:
                continue
            toks = _extract_topic_tokens(cand["title"])
            if any(_overlap_ratio(toks, prev) >= 0.45 for prev in chosen_token_sets):
                continue
            chosen.append(cand)
            chosen_token_sets.append(toks)
            chosen_ids.add(cand["id"])
            if len(chosen) >= 3:
                break

    bullets: list[dict[str, str]] = []
    for item in chosen[:3]:
        bucket = item.get("topic_bucket", "general")
        bullets.append(
            {
                "label": BUCKET_LABELS.get(bucket, "主要"),
                "text": _compress_to_one_line(item),
                "url": item.get("url", ""),
                "source_name": item.get("source_name", ""),
                "article_id": item.get("id", ""),
            }
        )
    return bullets


async def detect_ollama_models(ollama_url: str) -> list[str]:
    base = (ollama_url or "http://127.0.0.1:11434").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            data = resp.json()
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def _parse_json_response(raw_text: str) -> Any:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*([\{\[].*?[\}\]])\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    else:
        m = re.search(r"[\{\[].*[\}\]]", text, re.S)
        if m:
            text = m.group(0)
    return json.loads(text)


async def _call_gemini(prompt: str, api_key: str, model: str) -> str:
    model_name = (model or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=22.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        resp.raise_for_status()
        body = resp.json()
    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError("No Gemini response")
    parts = candidates[0].get("content", {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts)


async def maybe_build_ai_daily_digest(
    articles: list[dict[str, Any]], settings: dict[str, Any]
) -> tuple[list[dict[str, str]], str]:
    """Use Gemini API if configured to polish the 3-line summary, otherwise extractive."""
    fallback = build_extractive_daily_digest(articles)
    provider = settings.get("ai_provider", "auto")
    gemini_key = (settings.get("gemini_api_key") or "").strip()

    if provider == "extractive" or not gemini_key or len(articles) < 3:
        return fallback, "extractive"

    top_lines = []
    for idx, a in enumerate(articles[:18]):
        lead = a.get("article_summary") or a.get("raw_summary") or ""
        top_lines.append(f"[{idx}] ({a['source_name']}) {a['title']} | {lead[:110]}")

    prompt = (
        "あなたは簡潔なニュース編集者です。以下の最新の政治・経済・国際ニュース一覧から、"
        "今日押さえるべき異なる3大トピックを選び、忙しい人が5秒で読める「今日のざっくり3行まとめ」を作成してください。\n\n"
        + "\n".join(top_lines)
        + "\n\n必ず次のJSON形式のみで出力してください：\n"
        '{"bullets": [{"label": "政治・国内 or 経済・市場 or 国際・外交", "text": "1行45〜70文字の日本語要約", "index": 0}]}'
    )
    try:
        raw = await _call_gemini(prompt, gemini_key, settings.get("gemini_model") or "gemini-2.5-flash")
        parsed = _parse_json_response(raw)
        items = parsed.get("bullets") if isinstance(parsed, dict) else None
        if not isinstance(items, list) or len(items) < 2:
            return fallback, "extractive"
        bullets: list[dict[str, str]] = []
        for b in items[:3]:
            idx = int(b.get("index", 0))
            ref = articles[idx] if 0 <= idx < len(articles[:18]) else articles[0]
            txt = clean_text(str(b.get("text", "")), 100)
            if not txt:
                continue
            bullets.append(
                {
                    "label": clean_text(str(b.get("label", "主要")), 12) or "主要",
                    "text": txt,
                    "url": ref.get("url", ""),
                    "source_name": ref.get("source_name", ""),
                    "article_id": ref.get("id", ""),
                }
            )
        if bullets:
            return bullets, "ai"
    except Exception:
        pass
    return fallback, "extractive"


async def maybe_summarize_article_with_ai(
    article: dict[str, Any], settings: dict[str, Any]
) -> tuple[str, str]:
    """Optionally polish a single article summary with Gemini if API key is configured."""
    provider = settings.get("ai_provider", "auto")
    gemini_key = (settings.get("gemini_api_key") or "").strip()
    if provider == "extractive" or not gemini_key:
        return "", ""

    body_hint = article.get("article_summary") or article.get("raw_summary") or ""
    if not body_hint:
        return "", ""

    prompt = (
        "以下の記事の見出しと本文抜粋を、スマホでパッと読める簡潔な日本語2文（80〜130文字）に要約してください。\n"
        f"見出し: {article.get('title', '')}\n"
        f"本文抜粋: {body_hint}\n\n"
        '必ずJSONのみで出力してください: {"summary": "要約文"}'
    )
    try:
        model = settings.get("gemini_model") or "gemini-2.5-flash"
        raw = await _call_gemini(prompt, gemini_key, model)
        parsed = _parse_json_response(raw)
        s = clean_text(str(parsed.get("summary", "")), 180)
        if s and normalize_title_key(s) != normalize_title_key(article.get("title", "")):
            return s, f"gemini:{model}"
    except Exception:
        pass
    return "", ""

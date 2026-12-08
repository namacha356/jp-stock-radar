"""Japanese stock catalyst tagging, stock-code extraction, and AI impact analysis."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

# Regex to extract TSE 4-char stock codes wrapped in typical Japanese market brackets
CODE_BRACKET_RE = re.compile(
    r"(?:[（(\[【＜<]\s*(?:東証[^0-9A-Z]{0,6})?|証券コード[:：]?\s*)([1-9][0-9]{2}[0-9A-Z])(?:\s*[）)\]】＞>]|(?:\s|$))"
)

# Exclude years like 2024, 2025, 2026, 2027, 2028, 2030 when not explicitly marked
YEAR_BLACKLIST = {str(y) for y in range(2015, 2036)}


@dataclass(frozen=True)
class CatalystRule:
    tag: str
    pattern: re.Pattern[str]
    sentiment: str  # positive | negative | neutral
    importance: int
    reason: str


CATALYST_RULES: list[CatalystRule] = [
    CatalystRule(
        tag="下方修正",
        pattern=re.compile(r"下方修正|業績予想.*下方|赤字転落|赤字拡大|最終赤字|営業赤字|特別損失|減損損失"),
        sentiment="negative",
        importance=5,
        reason="業績の下方修正・赤字・特損計上など強い悪材料。",
    ),
    CatalystRule(
        tag="上方修正",
        pattern=re.compile(r"上方修正|業績予想.*上方|最高益|過去最高|黒字転換|黒字浮上|大幅増益|上振れ"),
        sentiment="positive",
        importance=5,
        reason="業績の上方修正・最高益・黒字転換など強い好材料。",
    ),
    CatalystRule(
        tag="自社株買い",
        pattern=re.compile(r"自己株式.{0,4}取得|自社株買い|自己株式.{0,4}消却|自社株消却"),
        sentiment="positive",
        importance=5,
        reason="自社株買い・消却による1株価値向上と需給改善期待。",
    ),
    CatalystRule(
        tag="TOB・M&A",
        pattern=re.compile(r"公開買付|TOB|MBO|完全子会社化|経営統合|株式交換|資本業務提携|買収(?:を発表|へ|で合意)"),
        sentiment="positive",
        importance=5,
        reason="TOB・M&A・資本提携によるプレミアム付与や再編思惑。",
    ),
    CatalystRule(
        tag="希薄化・増資",
        pattern=re.compile(r"新株予約権|第三者割当|公募増資|株式(?:の)?売出|MSワラント|転換社債|希薄化"),
        sentiment="negative",
        importance=5,
        reason="増資・新株予約権発行・売出しに伴う株式希薄化・需給悪化懸念。",
    ),
    CatalystRule(
        tag="不祥事・リスク",
        pattern=re.compile(r"不正会計|品質不正|粉飾|行政処分|業務停止|上場廃止|監理銘柄|整理銘柄|大規模リコール|課徴金"),
        sentiment="negative",
        importance=5,
        reason="ガバナンス・法令違反・上場維持リスクに関わる重大悪材料。",
    ),
    CatalystRule(
        tag="減配・無配",
        pattern=re.compile(r"減配|無配|配当.{0,6}引き下げ|株主優待.{0,4}廃止"),
        sentiment="negative",
        importance=5,
        reason="株主還元の縮小・廃止による売り材料。",
    ),
    CatalystRule(
        tag="増配・特別配当",
        pattern=re.compile(r"増配|特別配当|記念配当|復配|初配|配当性向.{0,6}引き上げ|累進配当"),
        sentiment="positive",
        importance=4,
        reason="配当引き上げ・株主還元強化によるポジティブ評価。",
    ),
    CatalystRule(
        tag="株式分割",
        pattern=re.compile(r"株式(?:の)?分割"),
        sentiment="positive",
        importance=4,
        reason="株式分割による投資単位引き下げ・流動性向上期待。",
    ),
    CatalystRule(
        tag="株主優待",
        pattern=re.compile(r"株主優待.{0,6}(?:新設|拡充|再開|導入)"),
        sentiment="positive",
        importance=4,
        reason="株主優待の新設・拡充による個人投資家の買い需要期待。",
    ),
    CatalystRule(
        tag="大量保有",
        pattern=re.compile(r"大量保有報告書|変更報告書|5%ルール|保有割合|アクティビスト|買い増し|大量取得"),
        sentiment="neutral",
        importance=4,
        reason="大口投資家の保有比率変動。買い増しなら需給・再編思惑。",
    ),
    CatalystRule(
        tag="決算",
        pattern=re.compile(r"決算短信|四半期決算|通期決算|決算発表|営業利益|経常利益|純利益|最終益|営業益|経常益"),
        sentiment="neutral",
        importance=3,
        reason="決算・業績数値の発表。市場コンセンサスとの比較が焦点。",
    ),
    CatalystRule(
        tag="提携・受注",
        pattern=re.compile(r"業務提携|資本提携|大型受注|受注(?:獲得|を発表)|共同開発|基本合意|戦略的パートナー"),
        sentiment="positive",
        importance=4,
        reason="事業提携・大型受注による中長期の業績寄与期待。",
    ),
    CatalystRule(
        tag="新製品・承認",
        pattern=re.compile(r"薬事承認|製造販売承認|特許取得|治験|臨床試験|生成AI|次世代半導体|データセンター|量産開始"),
        sentiment="positive",
        importance=3,
        reason="成長テーマ・新製品・許認可に関わる事業進捗材料。",
    ),
    CatalystRule(
        tag="マクロ・日銀",
        pattern=re.compile(r"日銀|日本銀行|利上げ|利下げ|FOMC|FRB|政策金利|消費者物価|CPI|雇用統計|為替介入|円安|円高|関税|日経平均|TOPIX"),
        sentiment="neutral",
        importance=3,
        reason="日本株全体・セクター動向に影響するマクロ・金融政策ニュース。",
    ),
]

POSITIVE_BOOST_RE = re.compile(r"増益|増収|好決算|大幅高|ストップ高|急伸|急騰|上振れ|買い増し|新規取得|目標株価.{0,4}引き上げ|格上げ")
NEGATIVE_BOOST_RE = re.compile(r"減益|減収|悪化|大幅安|ストップ安|急落|急反落|下振れ|売却|保有割合.{0,4}減少|目標株価.{0,4}引き下げ|格下げ")
LOW_NOISE_RE = re.compile(
    r"人事異動|組織変更|役員の異動|支配株主等に関する事項|定款一部変更|譲渡制限付株式報酬|ストックオプション|"
    r"公認会計士等の異動|コーポレート・ガバナンスに関する報告書|決算説明会資料|サステナビリティ|キャンペーン開催|イベント開催|"
    r"上場[EＥ][TＴ][FＦ].{0,30}日々の開示事項|上場投資信託.{0,30}日々の開示事項"
)
BUYBACK_STATUS_RE = re.compile(
    r"自己株式.{0,14}(?:取得状況|進捗状況|取得結果|取得終了|取得完了)|自己株券買付状況報告書"
)
NEW_BUYBACK_RE = re.compile(
    r"取得に係る事項の決定|取得枠.{0,6}(?:拡大|増額|引き上げ)|新たな自己株式|自己株式.{0,4}消却"
)


def is_buyback_status_only(text: str) -> bool:
    """Return True if text is only a routine buyback progress/status/result report."""
    return bool(BUYBACK_STATUS_RE.search(text) and not NEW_BUYBACK_RE.search(text))


def extract_stock_code(text: str) -> str:
    for match in CODE_BRACKET_RE.finditer(text):
        code = match.group(1).upper()
        if code not in YEAR_BLACKLIST:
            return code
    return ""


def enrich_item_with_rules(item: dict[str, Any]) -> dict[str, Any]:
    title = item.get("title", "")
    summary = item.get("summary", "")
    category = item.get("category", "")
    combined = f"{title} {summary}"

    if not item.get("stock_code"):
        extracted = extract_stock_code(combined)
        if extracted:
            item["stock_code"] = extracted

    tags: list[str] = []
    reasons: list[str] = []
    pos_score = 0
    neg_score = 0
    max_importance = 2 if category in ("tdnet", "edinet") else 1

    # Give news a sensible default baseline of 2
    if category == "news":
        max_importance = 2

    is_buyback_status_only = bool(
        BUYBACK_STATUS_RE.search(combined) and not NEW_BUYBACK_RE.search(combined)
    )

    for rule in CATALYST_RULES:
        if rule.tag == "自社株買い" and is_buyback_status_only:
            continue
        if rule.pattern.search(combined):
            tags.append(rule.tag)
            reasons.append(rule.reason)
            if rule.importance > max_importance:
                max_importance = rule.importance
            if rule.sentiment == "positive":
                pos_score += rule.importance
            elif rule.sentiment == "negative":
                neg_score += rule.importance

    # Refine sentiment from directional financial keywords
    if POSITIVE_BOOST_RE.search(combined):
        pos_score += 3
        if "決算" in tags or "大量保有" in tags:
            max_importance = max(max_importance, 4)
    if NEGATIVE_BOOST_RE.search(combined):
        neg_score += 3
        if "決算" in tags or "大量保有" in tags:
            max_importance = max(max_importance, 4)

    # Down-rank buyback progress/status/result reports unless paired with another major catalyst
    if is_buyback_status_only and not tags:
        max_importance = 1
        reasons.append("自社株買いの進捗・取得結果報告（新規枠設定ではないため低優先度）。")

    # Down-rank routine disclosures / promotional PRs unless a strong catalyst matched
    if LOW_NOISE_RE.search(title) and max_importance <= 3 and not (pos_score >= 4 or neg_score >= 4):
        max_importance = 1
        if not reasons:
            reasons.append("定例開示・一般的なお知らせ（株価への直接影響は限定的と推定）。")

    if pos_score > neg_score and pos_score >= 3:
        sentiment = "positive"
    elif neg_score > pos_score and neg_score >= 3:
        sentiment = "negative"
    else:
        sentiment = "neutral"

    # Special case: PR TIMES without strong tags stays low priority so signal stays clean
    if category == "prtimes" and not tags:
        max_importance = 1

    item["tags"] = tags[:5]
    item["sentiment"] = sentiment
    item["importance"] = max(1, min(5, max_importance))
    if reasons:
        item["rule_reason"] = reasons[0]
    elif category == "tdnet":
        item["rule_reason"] = "東証適時開示。必要に応じて開示PDFで詳細を確認。"
    elif category == "edinet":
        item["rule_reason"] = "金融庁EDINET関連情報。提出書類の内容・比率変化を確認。"
    elif category == "prtimes":
        item["rule_reason"] = "企業プレスリリース。上場企業の新規事業・提携有無を確認。"
    else:
        item["rule_reason"] = "経済・市場ニュース。関連セクターや個別銘柄への波及を確認。"

    return item


def _build_ai_prompt(item: dict[str, Any]) -> str:
    return (
        "あなたは日本株のアナリストです。以下のニュースまたは適時開示について、"
        "個人投資家がスマホで一目で判断できるよう、株価への影響を簡潔に評価してください。\n\n"
        f"ソース: {item.get('source_name', '')}\n"
        f"カテゴリ: {item.get('category', '')}\n"
        f"証券コード: {item.get('stock_code') or '不明'}\n"
        f"企業名: {item.get('company_name') or '不明'}\n"
        f"タイトル: {item.get('title', '')}\n"
        f"補足: {item.get('summary', '')}\n"
        f"検出タグ: {', '.join(item.get('tags') or []) or 'なし'}\n\n"
        "必ず次のJSONオブジェクトのみを出力してください（余計な説明文やコードブロック不要）：\n"
        "{\n"
        '  "summary": "ニュース内容の一言要約（40〜70文字の日本語）",\n'
        '  "sentiment": "positive" または "negative" または "neutral",\n'
        '  "importance": 1から5の整数（5=株価急変級の重要材料, 4=重要材料, 3=注目, 2=参考, 1=影響小）,\n'
        '  "impact_reason": "株価への影響ポイント（40〜80文字の日本語）"\n'
        "}"
    )


def _parse_ai_json(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    # Strip markdown code fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence_match:
        text = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", text, re.S)
        if brace_match:
            text = brace_match.group(0)

    data = json.loads(text)
    sentiment = str(data.get("sentiment", "neutral")).strip().lower()
    if sentiment not in ("positive", "negative", "neutral"):
        sentiment = "neutral"

    try:
        importance = int(data.get("importance", 3))
    except Exception:
        importance = 3
    importance = max(1, min(5, importance))

    return {
        "ai_summary": str(data.get("summary", "")).strip()[:200],
        "ai_sentiment": sentiment,
        "ai_importance": importance,
        "ai_impact_reason": str(data.get("impact_reason", "")).strip()[:220],
    }


async def _analyze_with_gemini(
    item: dict[str, Any], api_key: str, model: str
) -> tuple[dict[str, Any], str]:
    model_name = (model or "gemini-2.5-flash").strip()
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    payload = {
        "contents": [{"parts": [{"text": _build_ai_prompt(item)}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        resp.raise_for_status()
        body = resp.json()

    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini APIから応答が得られませんでした。")
    parts = candidates[0].get("content", {}).get("parts") or []
    raw_text = "".join(p.get("text", "") for p in parts)
    parsed = _parse_ai_json(raw_text)
    return parsed, f"gemini:{model_name}"


async def detect_ollama_models(ollama_url: str) -> list[str]:
    base = (ollama_url or "http://127.0.0.1:11434").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            data = resp.json()
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


async def _analyze_with_ollama(
    item: dict[str, Any], ollama_url: str, preferred_model: str
) -> tuple[dict[str, Any], str]:
    base = (ollama_url or "http://127.0.0.1:11434").rstrip("/")
    model = (preferred_model or "").strip()
    if not model:
        models = await detect_ollama_models(base)
        if not models:
            raise ValueError("ローカルOllamaに接続できないか、モデルが未導入です。")
        model = models[0]

    payload = {
        "model": model,
        "prompt": _build_ai_prompt(item),
        "format": "json",
        "stream": False,
        "options": {"temperature": 0.2},
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{base}/api/generate", json=payload)
        resp.raise_for_status()
        body = resp.json()

    raw_text = body.get("response", "")
    parsed = _parse_ai_json(raw_text)
    return parsed, f"ollama:{model}"


async def analyze_item_with_ai(
    item: dict[str, Any], settings: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    provider = settings.get("ai_provider", "auto")
    gemini_key = (settings.get("gemini_api_key") or "").strip()
    gemini_model = settings.get("gemini_model") or "gemini-2.5-flash"
    ollama_url = settings.get("ollama_url") or "http://127.0.0.1:11434"
    ollama_model = settings.get("ollama_model") or ""

    if provider == "rule_only":
        raise ValueError("AI分析は現在オフ（ルール判定のみ）になっています。設定から切り替えてください。")

    if provider == "gemini":
        if not gemini_key:
            raise ValueError("Gemini APIキーが未設定です。設定画面から入力してください。")
        return await _analyze_with_gemini(item, gemini_key, gemini_model)

    if provider == "ollama":
        return await _analyze_with_ollama(item, ollama_url, ollama_model)

    # auto: prefer Gemini if API key set, otherwise try local Ollama
    if gemini_key:
        return await _analyze_with_gemini(item, gemini_key, gemini_model)

    models = await detect_ollama_models(ollama_url)
    if models:
        return await _analyze_with_ollama(item, ollama_url, ollama_model or models[0])

    raise ValueError(
        "AI分析を利用するには、設定画面で Gemini APIキー（無料枠あり）を入力するか、ローカルOllamaを起動してください。"
    )

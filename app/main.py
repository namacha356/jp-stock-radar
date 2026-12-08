"""FastAPI server & background scheduler for JP Stock Radar PWA."""

from __future__ import annotations

import asyncio
import io
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import auth, db
from app.analyzer import analyze_item_with_ai, detect_ollama_models, enrich_item_with_rules
from app.collectors import collect_all_sources

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

_refresh_lock = asyncio.Lock()
_bg_task: asyncio.Task | None = None


async def refresh_all_feeds() -> dict[str, Any]:
    """Fetch all enabled sources, score catalysts, and persist to SQLite."""
    async with _refresh_lock:
        settings = db.get_settings()
        results = await collect_all_sources(settings)

        total_saved = 0
        summary: list[dict[str, Any]] = []

        for res in results:
            enriched = [enrich_item_with_rules(item) for item in res.items]
            saved = db.upsert_items(enriched)
            total_saved += saved
            db.update_source_status(
                source_id=res.source_id,
                category=res.category,
                source_name=res.source_name,
                status=res.status,
                item_count=saved,
                message=res.message,
            )
            summary.append(
                {
                    "source_id": res.source_id,
                    "source_name": res.source_name,
                    "category": res.category,
                    "status": res.status,
                    "count": saved,
                    "message": res.message,
                }
            )

        db.prune_old_items(days=14)
        return {
            "ok": True,
            "total_saved": total_saved,
            "sources": summary,
            "updated_at": db.now_jst_iso(),
        }


async def _background_refresh_loop() -> None:
    # Initial startup fetch (non-blocking)
    try:
        await refresh_all_feeds()
    except Exception:
        pass

    while True:
        settings = db.get_settings()
        interval = max(2, min(120, int(settings.get("auto_refresh_minutes") or 10)))
        await asyncio.sleep(interval * 60)
        try:
            await refresh_all_feeds()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _bg_task
    db.init_db()
    if os.environ.get("STOCK_RADAR_DISABLE_BG", "0") != "1":
        _bg_task = asyncio.create_task(_background_refresh_loop())
    try:
        yield
    finally:
        if _bg_task:
            _bg_task.cancel()


app = FastAPI(
    title="株レーダー JP — 日本株情報収集PWA",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PUBLIC_API_PATHS = {
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/logout",
}


@app.middleware("http")
async def passcode_auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
        if auth.is_auth_enabled() and not auth.is_request_authenticated(request):
            return JSONResponse(
                status_code=401,
                content={"detail": "パスコード認証が必要です。", "auth_required": True},
            )
    return await call_next(request)


class LoginPayload(BaseModel):
    passcode: str


class SettingsPayload(BaseModel):
    ai_provider: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    ollama_url: str | None = None
    ollama_model: str | None = None
    edinet_api_key: str | None = None
    auto_refresh_minutes: int | None = None
    enabled_sources: dict[str, bool] | None = None


class BatchAnalyzePayload(BaseModel):
    limit: int = 5
    min_importance: int = 4


def _mask_settings(settings: dict[str, Any]) -> dict[str, Any]:
    out = dict(settings)
    out["has_gemini_key"] = bool(settings.get("gemini_api_key"))
    out["has_edinet_key"] = bool(settings.get("edinet_api_key"))
    out["gemini_api_key"] = "********" if settings.get("gemini_api_key") else ""
    out["edinet_api_key"] = "********" if settings.get("edinet_api_key") else ""
    return out


def _get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
        finally:
            s.close()
    except Exception:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def _make_qr_svg(url: str) -> str:
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "time_jst": db.now_jst_iso()}


@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    enabled = auth.is_auth_enabled()
    return {
        "auth_enabled": enabled,
        "authenticated": auth.is_request_authenticated(request),
    }


@app.post("/api/auth/login")
async def auth_login(payload: LoginPayload, request: Request, response: Response) -> dict[str, Any]:
    if not auth.is_auth_enabled():
        return {"ok": True, "auth_enabled": False}

    wait_sec = auth.check_rate_limit(request)
    if wait_sec > 0:
        raise HTTPException(
            status_code=429,
            detail=f"試行回数が上限に達しました。約{wait_sec}秒後にもう一度お試しください。",
        )

    if not auth.verify_passcode_input(payload.passcode):
        auth.record_failed_attempt(request)
        raise HTTPException(status_code=401, detail="パスコードが正しくありません。")

    auth.clear_failed_attempts(request)
    auth.set_auth_cookie(response, request)
    return {"ok": True, "auth_enabled": True}


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> dict[str, Any]:
    auth.clear_auth_cookie(response)
    return {"ok": True}


@app.get("/api/items")
async def list_items(
    category: str = Query("all"),
    sentiment: str = Query("all"),
    min_importance: int = Query(1, ge=1, le=5),
    tag: str = Query(""),
    q: str = Query(""),
    codes: str = Query(""),
    ids: str = Query(""),
    sort: str = Query("latest"),
    limit: int = Query(120, ge=1, le=300),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    code_list = [c.strip() for c in codes.split(",") if c.strip()] if codes else None
    id_list = [i.strip() for i in ids.split(",") if i.strip()] if ids else None

    items, total = db.query_items(
        category=category,
        sentiment=sentiment,
        min_importance=min_importance,
        tag=tag,
        q=q,
        codes=code_list,
        ids=id_list,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return {
        "items": items,
        "total": total,
        "stats": db.get_stats(),
    }


@app.get("/api/stats")
async def get_stats() -> dict[str, Any]:
    return db.get_stats()


@app.get("/api/sources")
async def get_sources() -> dict[str, Any]:
    return {"sources": db.get_source_statuses()}


@app.post("/api/refresh")
async def trigger_refresh() -> dict[str, Any]:
    return await refresh_all_feeds()


@app.post("/api/items/{item_id}/analyze")
async def analyze_single_item(item_id: str) -> dict[str, Any]:
    item = db.get_item_by_id(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="対象アイテムが見つかりません。")

    settings = db.get_settings()
    try:
        result, model_label = await analyze_item_with_ai(item, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI分析エラー: {exc}") from exc

    updated = db.save_ai_analysis(
        item_id=item_id,
        ai_summary=result["ai_summary"],
        ai_sentiment=result["ai_sentiment"],
        ai_importance=result["ai_importance"],
        ai_impact_reason=result["ai_impact_reason"],
        ai_model=model_label,
    )
    return {"ok": True, "item": updated}


@app.post("/api/analyze-batch")
async def analyze_batch(payload: BatchAnalyzePayload) -> dict[str, Any]:
    settings = db.get_settings()
    limit = max(1, min(12, payload.limit))
    candidates, _ = db.query_items(
        min_importance=payload.min_importance,
        sort="latest",
        limit=80,
    )
    targets = [c for c in candidates if not c.get("is_ai_analyzed")][:limit]
    if not targets:
        return {"ok": True, "analyzed": 0, "message": "未分析の重要ニュースはありません。"}

    analyzed_items: list[dict[str, Any]] = []
    errors: list[str] = []

    for item in targets:
        try:
            res, model_label = await analyze_item_with_ai(item, settings)
            updated = db.save_ai_analysis(
                item_id=item["id"],
                ai_summary=res["ai_summary"],
                ai_sentiment=res["ai_sentiment"],
                ai_importance=res["ai_importance"],
                ai_impact_reason=res["ai_impact_reason"],
                ai_model=model_label,
            )
            if updated:
                analyzed_items.append(updated)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            errors.append(f"{item['title'][:20]}: {exc}")

    return {
        "ok": True,
        "analyzed": len(analyzed_items),
        "errors": errors,
        "items": analyzed_items,
    }


@app.get("/api/settings")
async def read_settings() -> dict[str, Any]:
    settings = db.get_settings()
    ollama_models = await detect_ollama_models(settings.get("ollama_url", ""))
    return {
        "settings": _mask_settings(settings),
        "ollama_available": bool(ollama_models),
        "ollama_models": ollama_models,
    }


@app.put("/api/settings")
async def update_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    saved = db.save_settings(updates)
    ollama_models = await detect_ollama_models(saved.get("ollama_url", ""))
    return {
        "ok": True,
        "settings": _mask_settings(saved),
        "ollama_available": bool(ollama_models),
        "ollama_models": ollama_models,
    }


@app.get("/api/mobile-info")
async def mobile_info(request: Request) -> dict[str, Any]:
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    port = request.url.port or (443 if scheme == "https" else 80)
    host_header = request.headers.get("host", f"localhost:{port}")

    lan_ips = _get_lan_ips()
    urls = [f"http://{ip}:{port}" for ip in lan_ips]
    primary_url = urls[0] if urls else f"{scheme}://{host_header}"
    # If already hosted on a public domain (e.g. Render/Fly/Cloudflare), use that URL for QR!
    if not any(h in host_header for h in ("localhost", "127.0.0.1")):
        primary_url = f"{scheme}://{host_header}"

    return {
        "primary_url": primary_url,
        "lan_urls": urls,
        "qr_svg": _make_qr_svg(primary_url),
        "is_https": scheme == "https",
    }


# --- Root-scope PWA files ---
@app.get("/manifest.webmanifest")
async def pwa_manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
async def service_worker() -> Response:
    content = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    return Response(
        content=content,
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# Mount static assets
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

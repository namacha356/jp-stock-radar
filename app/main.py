"""FastAPI server & background collector/summarizer for Newsre (ニュースレ)."""

from __future__ import annotations

import asyncio
import io
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import qrcode
import qrcode.image.svg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import auth, db
from app.collectors import (
    fetch_and_extract_article,
    fetch_game_feeds,
    fetch_manga_spotlight_pool,
    fetch_politics_economy_feeds,
    select_daily_manga,
)
from app.collectors.manga_spotlight import CURATED_IDS, CURATED_MANGA_POOL
from app.summarizer import (
    detect_ollama_models,
    maybe_build_ai_daily_digest,
    maybe_summarize_article_with_ai,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

_refresh_lock = asyncio.Lock()
_enrich_lock = asyncio.Lock()
_bg_task: asyncio.Task | None = None
_enrich_task: asyncio.Task | None = None

_runtime_state: dict[str, Any] = {
    "refreshing": False,
    "enriching": False,
    "last_error": "",
}


def _seed_curated_manga_if_empty() -> None:
    """Ensure the Manga tab is immediately populated with the latest rising pool even on cold start."""
    existing = db.get_all_manga_pool()
    existing_ids = {m["id"] for m in existing}
    if not existing or not CURATED_IDS.issubset(existing_ids):
        seeded = []
        for entry in CURATED_MANGA_POOL:
            item = dict(entry)
            item.setdefault("cover_url", "")
            item.setdefault("score", 82)
            item.setdefault("trending_score", 15)
            item.setdefault("source_url", "")
            seeded.append(item)
        db.replace_manga_pool(seeded)


async def _enrich_pending_articles(max_items: int = 44) -> int:
    """Phase 2: Fetch article HTML in background to extract summaries + thumbnails."""
    if _enrich_lock.locked():
        return 0

    async with _enrich_lock:
        _runtime_state["enriching"] = True
        enriched_count = 0
        try:
            pending = db.get_articles_needing_enrichment(limit=max_items)
            if not pending:
                return 0

            settings = db.get_settings()
            sem = asyncio.Semaphore(8)

            async with httpx.AsyncClient() as client:
                results = await asyncio.gather(
                    *(fetch_and_extract_article(client, a, sem) for a in pending),
                    return_exceptions=True,
                )

            for article, res in zip(pending, results):
                if isinstance(res, dict):
                    db.update_article_enrichment(
                        article["id"],
                        article_summary=res.get("article_summary", ""),
                        image_url=res.get("image_url", ""),
                        published_at=res.get("published_at", ""),
                        enriched=1,
                    )
                    enriched_count += 1
                else:
                    db.update_article_enrichment(article["id"], enriched=1)

            # Optional: if Gemini API key is configured, polish top 6 fresh articles
            if settings.get("gemini_api_key") and settings.get("ai_provider") != "extractive":
                fresh_pol, _ = db.query_articles(category="politics_economy", limit=8)
                for art in fresh_pol[:6]:
                    if art.get("ai_summary"):
                        continue
                    ai_text, model_lbl = await maybe_summarize_article_with_ai(art, settings)
                    if ai_text:
                        db.update_article_enrichment(
                            art["id"], ai_summary=ai_text, ai_model=model_lbl, enriched=1
                        )

            # Rebuild today's 3-line digest now that richer leads are extracted
            pol_items, _ = db.query_articles(category="politics_economy", limit=45)
            if pol_items:
                bullets, mode = await maybe_build_ai_daily_digest(pol_items, settings)
                if bullets:
                    db.save_daily_digest(db.today_jst_str(), bullets, mode=mode)

            return enriched_count
        finally:
            _runtime_state["enriching"] = False


def _schedule_background_enrichment(max_items: int = 48) -> None:
    global _enrich_task
    if _enrich_task and not _enrich_task.done():
        return
    _enrich_task = asyncio.create_task(_enrich_pending_articles(max_items=max_items))


async def refresh_all_feeds(*, run_enrichment_inline: bool = False) -> dict[str, Any]:
    """Phase 1 (fast): Fetch feeds, game curated buzz, manga pool, and immediate 3-line digest."""
    async with _refresh_lock:
        _runtime_state["refreshing"] = True
        _runtime_state["last_error"] = ""
        try:
            async with httpx.AsyncClient() as client:
                pol_results, game_results, manga_res = await asyncio.gather(
                    fetch_politics_economy_feeds(client),
                    fetch_game_feeds(client),
                    fetch_manga_spotlight_pool(client),
                )

            total_saved = 0
            summary: list[dict[str, Any]] = []

            game_all_items: list[dict[str, Any]] = []
            for res in game_results:
                game_all_items.extend(res.items)

            for res in pol_results:
                saved = db.upsert_articles(res.items)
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

            if game_all_items:
                db.replace_game_articles(game_all_items)
            for res in game_results:
                saved = len(res.items)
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

            # Sync manga pool (replaces retired classics cleanly)
            manga_saved = db.replace_manga_pool(manga_res.items)
            db.update_source_status(
                source_id=manga_res.source_id,
                category=manga_res.category,
                source_name=manga_res.source_name,
                status=manga_res.status,
                item_count=manga_saved,
                message=manga_res.message,
            )

            db.prune_old_articles(days=5)
            db.trim_game_articles(keep_top=40)

            # Build immediate 3-line digest right away so top hero is populated fast
            pol_items, _ = db.query_articles(category="politics_economy", limit=45)
            settings = db.get_settings()
            if pol_items:
                bullets, mode = await maybe_build_ai_daily_digest(pol_items, settings)
                if bullets:
                    db.save_daily_digest(db.today_jst_str(), bullets, mode=mode)

            if run_enrichment_inline:
                await _enrich_pending_articles(max_items=64)
            else:
                _schedule_background_enrichment(max_items=68)

            return {
                "ok": True,
                "total_saved": total_saved,
                "manga_pool": manga_saved,
                "sources": summary,
                "updated_at": db.now_jst_iso(),
            }
        except Exception as exc:
            _runtime_state["last_error"] = str(exc)
            raise
        finally:
            _runtime_state["refreshing"] = False


async def _background_refresh_loop() -> None:
    try:
        await refresh_all_feeds(run_enrichment_inline=False)
    except Exception:
        pass

    while True:
        settings = db.get_settings()
        interval = max(5, min(180, int(settings.get("auto_refresh_minutes") or 20)))
        await asyncio.sleep(interval * 60)
        try:
            await refresh_all_feeds(run_enrichment_inline=False)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _bg_task
    db.init_db()
    _seed_curated_manga_if_empty()
    if os.environ.get("STOCK_RADAR_DISABLE_BG", "0") != "1":
        _bg_task = asyncio.create_task(_background_refresh_loop())
    try:
        yield
    finally:
        if _bg_task:
            _bg_task.cancel()
        if _enrich_task and not _enrich_task.done():
            _enrich_task.cancel()


app = FastAPI(
    title="ニュースレ — 政治経済・注目ゲーム・日替わり漫画",
    version="2.0.0",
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
    auto_refresh_minutes: int | None = None
    show_thumbnails: bool | None = None
    manga_daily_count: int | None = None


def _mask_settings(settings: dict[str, Any]) -> dict[str, Any]:
    out = dict(settings)
    out["has_gemini_key"] = bool(settings.get("gemini_api_key"))
    out["gemini_api_key"] = "********" if settings.get("gemini_api_key") else ""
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


@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health() -> dict[str, Any]:
    return {"status": "ok", "app": "newsre", "time_jst": db.now_jst_iso()}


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


@app.get("/api/feed")
async def get_feed(
    tab: str = Query("politics_economy"),
    q: str = Query(""),
    ids: str = Query(""),
    limit: int = Query(50, ge=1, le=120),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    id_list = [i.strip() for i in ids.split(",") if i.strip()] if ids else None
    category = "all" if tab == "saved" else tab
    if category not in ("politics_economy", "game", "all"):
        category = "politics_economy"

    items, total = db.query_articles(
        category=category,
        q=q,
        ids=id_list if tab == "saved" else None,
        limit=limit,
        offset=offset,
    )

    digest = db.get_daily_digest() if tab == "politics_economy" and not q else None
    counts = db.get_article_counts()
    settings = db.get_settings()

    return {
        "items": items,
        "total": total,
        "digest": digest,
        "status": {
            "refreshing": _runtime_state["refreshing"],
            "enriching": _runtime_state["enriching"],
            "last_updated": db.get_last_updated(),
            "date_jst": db.today_jst_str(),
            "counts": counts,
            "show_thumbnails": bool(settings.get("show_thumbnails", True)),
        },
    }


@app.get("/api/manga")
async def get_manga_spotlight(
    offset: int = Query(0, ge=0, le=100),
    count: int | None = Query(None, ge=1, le=2),
) -> dict[str, Any]:
    _seed_curated_manga_if_empty()
    pool = db.get_all_manga_pool()
    settings = db.get_settings()
    pick_count = count if count is not None else int(settings.get("manga_daily_count") or 2)
    date_jst = db.today_jst_str()
    picks = select_daily_manga(pool, date_jst=date_jst, count=pick_count, offset=offset)
    return {
        "date_jst": date_jst,
        "offset": offset,
        "count": len(picks),
        "total_pool": len(pool),
        "picks": picks,
    }


@app.post("/api/refresh")
async def trigger_refresh() -> dict[str, Any]:
    return await refresh_all_feeds(run_enrichment_inline=False)


@app.get("/api/sources")
async def get_sources() -> dict[str, Any]:
    return {
        "sources": db.get_source_statuses(),
        "refreshing": _runtime_state["refreshing"],
        "enriching": _runtime_state["enriching"],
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
    if "manga_daily_count" in updates:
        updates["manga_daily_count"] = max(1, min(2, int(updates["manga_daily_count"])))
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


@app.api_route("/", methods=["GET", "HEAD"])
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

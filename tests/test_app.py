"""Unit & API tests for Newsre (ニュースレ)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.collectors.article_extractor import build_extractive_summary, extract_from_html
from app.collectors.game_news import select_high_attention_game_articles
from app.collectors.manga_spotlight import CURATED_MANGA_POOL, select_daily_manga
from app.summarizer import build_extractive_daily_digest


def test_extractive_summary_strips_boilerplate_and_tags() -> None:
    html = """
    <html>
      <head>
        <meta property="og:image" content="https://example.com/news-photo.jpg" />
        <meta property="og:description" content="【読売新聞】米国のルビオ国務長官は9日の記者会見で、ウクライナ大統領の発言を批判した。停戦交渉の行方が焦点となっている。" />
      </head>
      <body>
        <article>
          <p>朝夕刊や電子版ではお伝えしきれない情報をお届けします。</p>
          <p>【ワシントン＝上村健太】米国のルビオ国務長官は9日の記者会見で、ウクライナのゼレンスキー大統領の発言を「恩知らずな発言だ」と批判した。ゼレンスキー氏が、トランプ米政権はウクライナの勝利を望んでいないとの見方を示したことを問題視した。</p>
          <p>ゼレンスキー氏は8日のインタビューで、米国が支援に消極的だと主張していた。</p>
        </article>
      </body>
    </html>
    """
    extracted = extract_from_html(
        html,
        "https://www.yomiuri.co.jp/world/20261210-test/",
        "トランプ政権はウクライナの勝利「望んでいない」とゼレンスキー氏",
    )
    assert extracted["image_url"] == "https://example.com/news-photo.jpg"
    assert "朝夕刊" not in extracted["article_summary"]
    assert "【ワシントン" not in extracted["article_summary"]
    assert "ルビオ国務長官" in extracted["article_summary"]
    assert len(extracted["article_summary"]) <= 170

    # Paywalled Nikkei prefers clean og:description over promo paragraphs
    nikkei_html = """
    <html>
      <head>
        <meta property="og:image" content="https://example.com/nikkei.jpg" />
        <meta property="og:description" content="金融庁は10日、不正融資問題を巡り中立の紛争解決機関を指定した。債務者との和解を後押しする狙いがある。" />
      </head>
      <body>
        <p>朝夕刊や電子版ではお伝えしきれない情報をお届けします。有料会員登録で全文をお読みいただけます。</p>
      </body>
    </html>
    """
    nk = extract_from_html(
        nikkei_html,
        "https://www.nikkei.com/article/TEST123/",
        "金融庁が中立機関指定",
    )
    assert "金融庁は10日" in nk["article_summary"]
    assert "有料会員" not in nk["article_summary"]

    # Direct build_extractive_summary sanity
    s = build_extractive_summary([], "この記事は会員限定です。", "見出し")
    assert s == ""


def test_game_high_attention_filtering() -> None:
    candidates = [
        {
            "id": "g1",
            "category": "game",
            "source_id": "4gamer",
            "source_name": "4Gamer.net",
            "title": "『ソシャゲX』期間限定ガチャ開催＆コラボカフェ実施のお知らせ",
            "url": "https://www.4gamer.net/g1",
            "published_at": "2026-12-10T18:00:00+09:00",
            "buzz_score": 1.6,
        },
        {
            "id": "g_upd",
            "category": "game",
            "source_id": "automaton",
            "source_name": "AUTOMATON",
            "title": "Steam話題作『星屑の迷宮』大型アップデート配信、同接10万人突破",
            "url": "https://automaton-media.com/g_upd",
            "published_at": "2026-12-10T19:00:00+09:00",
            "buzz_score": 3.0,
        },
        {
            "id": "g_gossip",
            "category": "game",
            "source_id": "automaton",
            "source_name": "AUTOMATON",
            "title": "NVIDIAのフアンCEO、1年分の基本給が1ドルに減額",
            "url": "https://automaton-media.com/g_gossip",
            "published_at": "2026-12-10T19:10:00+09:00",
            "buzz_score": 3.0,
        },
        {
            "id": "g_new_soft1",
            "category": "game",
            "source_id": "automaton",
            "source_name": "AUTOMATON",
            "title": "完全新作SFアクション『星屑の迷宮』発表、Steam/PS5向けに2027年発売決定",
            "url": "https://automaton-media.com/g_new1",
            "published_at": "2026-12-10T19:00:00+09:00",
            "buzz_score": 3.0,
        },
        {
            "id": "g_new_soft2",
            "category": "game",
            "source_id": "denfami",
            "source_name": "電ファミニコゲーマー",
            "title": "完全新作『星屑の迷宮』がSteam/PS5向けに発売決定、ティザー映像公開",
            "url": "https://news.denfaminicogamer.jp/g_new2",
            "published_at": "2026-12-10T18:30:00+09:00",
            "buzz_score": 2.8,
        },
        {
            "id": "g_new_hw",
            "category": "game",
            "source_id": "gamewatch",
            "source_name": "GAME Watch",
            "title": "ソニー、新型コントローラーと携帯ゲーミングPC向け周辺機器を本日発売",
            "url": "https://game.watch.impress.co.jp/g_hw",
            "published_at": "2026-12-10T17:00:00+09:00",
            "buzz_score": 2.6,
        },
    ]
    selected = select_high_attention_game_articles(
        candidates,
        hatena_counts={"https://automaton-media.com/g_new1": 40, "https://game.watch.impress.co.jp/g_hw": 95},
        hatena_hot_urls={"https://game.watch.impress.co.jp/g_hw"},
        max_total=10,
    )
    ids = [x["id"] for x in selected]
    # Gacha, update, and CEO gossip must all be rejected; duplicate soft announcement deduped
    assert ids == ["g_new_hw", "g_new_soft1"]


def test_manga_daily_shonen_seinen_only_and_rotation() -> None:
    pool = [dict(m, cover_url="https://example.com/c.jpg") for m in CURATED_MANGA_POOL]
    # Inject a Shoujo entry to prove strict filtering
    pool.append(
        {
            "id": "manga_shoujo_should_not_appear",
            "title": "テスト少女漫画",
            "demographic": "少女",
            "genres": ["恋愛"],
            "synopsis": "少女向けテスト",
            "taste_score": 99.0,
            "cover_url": "https://example.com/s.jpg",
        }
    )

    day1 = select_daily_manga(pool, date_jst="2026-12-10", count=2, offset=0)
    day2 = select_daily_manga(pool, date_jst="2026-12-11", count=2, offset=0)
    day1_shuffle = select_daily_manga(pool, date_jst="2026-12-10", count=2, offset=1)

    assert len(day1) == 2
    assert len(day2) == 2
    assert {m["demographic"] for m in day1} == {"青年", "少年"}
    assert all(m["demographic"] in ("少年", "青年") for m in day1 + day2 + day1_shuffle)
    assert all(m.get("start_year", 0) >= 2023 for m in CURATED_MANGA_POOL)
    assert {m["id"] for m in day1} != {m["id"] for m in day2}
    assert {m["id"] for m in day1} != {m["id"] for m in day1_shuffle}

    single = select_daily_manga(pool, date_jst="2026-12-10", count=1, offset=0)
    assert len(single) == 1


def test_daily_three_line_digest_distinct_topics() -> None:
    articles = [
        {
            "id": "a1",
            "source_name": "読売新聞",
            "title": "政府・与党、国会会期を1週間延長する方針を固める",
            "article_summary": "政府・与党は消費減税法案の成立に向け、国会会期を1週間延長する方針を固めた。",
            "topic_bucket": "politics",
            "published_at": "2026-12-10T20:00:00+09:00",
            "url": "https://example.com/a1",
        },
        {
            "id": "a2",
            "source_name": "日本経済新聞",
            "title": "FRBが0.25%利上げを決定、インフレ再燃を警戒",
            "article_summary": "米連邦準備制度理事会（FRB）は9日、政策金利を0.25%引き上げることを決めた。",
            "topic_bucket": "economy",
            "published_at": "2026-12-10T19:30:00+09:00",
            "url": "https://example.com/a2",
        },
        {
            "id": "a3",
            "source_name": "ロイター",
            "title": "EUが欧州製品法を提案、ネット経由の危険製品流入を規制",
            "article_summary": "欧州連合（EU）は10日、越境ECを通じた危険製品の流入を防ぐ新法案を提案した。",
            "topic_bucket": "world",
            "published_at": "2026-12-10T19:00:00+09:00",
            "url": "https://example.com/a3",
        },
    ]
    bullets = build_extractive_daily_digest(articles)
    assert len(bullets) == 3
    assert [b["label"] for b in bullets] == ["政治・国内", "経済・市場", "国際・外交"]
    assert all(b["url"] and b["text"] for b in bullets)


def test_api_endpoints_and_head_support() -> None:
    os.environ["STOCK_RADAR_DISABLE_BG"] = "1"
    with tempfile.TemporaryDirectory() as tmpdir:
        db.DATA_DIR = Path(tmpdir)
        db.DB_PATH = db.DATA_DIR / "test_newsre.db"
        db.init_db()

        db.upsert_articles(
            [
                {
                    "id": "art_pol_1",
                    "category": "politics_economy",
                    "source_id": "yomiuri_pol",
                    "source_name": "読売新聞",
                    "title": "国会会期延長へ 最終調整",
                    "url": "https://www.yomiuri.co.jp/test1",
                    "image_url": "https://www.yomiuri.co.jp/test1.jpg",
                    "published_at": db.now_jst_iso(),
                    "raw_summary": "",
                    "article_summary": "政府・与党は会期延長に向けた最終調整に入った。",
                    "topic_bucket": "politics",
                    "buzz_score": 0.0,
                    "enriched": 1,
                },
                {
                    "id": "art_game_1",
                    "category": "game",
                    "source_id": "automaton",
                    "source_name": "AUTOMATON",
                    "title": "注目インディー新作がSteamで高評価",
                    "url": "https://automaton-media.com/test1",
                    "image_url": "https://automaton-media.com/test1.jpg",
                    "published_at": db.now_jst_iso(),
                    "raw_summary": "",
                    "article_summary": "新作SFローグライクが配信開始直後から圧倒的に好評を獲得。",
                    "topic_bucket": "game",
                    "buzz_score": 18.5,
                    "enriched": 1,
                },
            ]
        )
        db.save_daily_digest(
            db.today_jst_str(),
            [{"label": "政治・国内", "text": "国会会期延長へ最終調整。", "url": "https://www.yomiuri.co.jp/test1", "source_name": "読売新聞"}],
            mode="extractive",
        )

        from app.main import app

        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
            assert client.head("/api/health").status_code == 200
            assert client.get("/").status_code == 200
            assert client.head("/").status_code == 200
            assert client.get("/manifest.webmanifest").status_code == 200
            assert client.get("/sw.js").status_code == 200

            pol = client.get("/api/feed?tab=politics_economy")
            assert pol.status_code == 200
            pol_body = pol.json()
            assert pol_body["total"] == 1
            assert pol_body["items"][0]["display_summary"].startswith("政府・与党")
            assert len(pol_body["digest"]["bullets"]) == 1

            game = client.get("/api/feed?tab=game")
            assert game.status_code == 200
            assert game.json()["total"] == 1

            manga = client.get("/api/manga")
            assert manga.status_code == 200
            m_body = manga.json()
            assert len(m_body["picks"]) == 2
            assert all(p["demographic"] in ("少年", "青年") for p in m_body["picks"])

            mob = client.get("/api/mobile-info")
            assert mob.status_code == 200
            assert "<svg" in mob.json()["qr_svg"]


def test_passcode_auth_flow() -> None:
    os.environ["STOCK_RADAR_DISABLE_BG"] = "1"
    os.environ["APP_PASSCODE"] = "secret-9876"
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            db.DATA_DIR = Path(tmpdir)
            db.DB_PATH = db.DATA_DIR / "test_auth.db"
            db.init_db()

            from app.main import app

            with TestClient(app) as client:
                assert client.get("/api/health").status_code == 200
                assert client.head("/").status_code == 200
                assert client.get("/api/auth/status").json() == {"auth_enabled": True, "authenticated": False}
                assert client.get("/api/feed").status_code == 401
                assert client.get("/api/manga").status_code == 401

                assert client.post("/api/auth/login", json={"passcode": "wrong"}).status_code == 401
                assert client.post("/api/auth/login", json={"passcode": "secret-9876"}).status_code == 200
                assert client.get("/api/feed").status_code == 200
                assert client.get("/api/manga").status_code == 200
                assert client.post("/api/auth/logout").status_code == 200
                assert client.get("/api/feed").status_code == 401
    finally:
        os.environ.pop("APP_PASSCODE", None)


if __name__ == "__main__":
    test_extractive_summary_strips_boilerplate_and_tags()
    test_game_high_attention_filtering()
    test_manga_daily_shonen_seinen_only_and_rotation()
    test_daily_three_line_digest_distinct_topics()
    test_api_endpoints_and_head_support()
    test_passcode_auth_flow()
    print("ALL TESTS PASSED!")

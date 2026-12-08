"""Basic unit & API tests for JP Stock Radar."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.analyzer import enrich_item_with_rules, extract_stock_code
from app import db


def test_stock_code_extraction() -> None:
    assert extract_stock_code("トヨタ自動車（7203）が通期予想を上方修正") == "7203"
    assert extract_stock_code("新興銘柄<285A>が自己株式取得を発表") == "285A"
    assert extract_stock_code("2026年3月期の業績見通しについて") == ""


def test_catalyst_tagging_and_scoring() -> None:
    pos_item = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "業績予想の上方修正及び自己株式の取得並びに増配に関するお知らせ",
            "summary": "企業: トヨタ自動車 / 証券コード: 7203",
            "stock_code": "7203",
        }
    )
    assert "上方修正" in pos_item["tags"]
    assert "自社株買い" in pos_item["tags"]
    assert "増配・特別配当" in pos_item["tags"]
    assert pos_item["sentiment"] == "positive"
    assert pos_item["importance"] == 5

    neg_item = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "通期業績予想の下方修正および特別損失の計上に関するお知らせ",
            "summary": "",
            "stock_code": "9999",
        }
    )
    assert "下方修正" in neg_item["tags"]
    assert neg_item["sentiment"] == "negative"
    assert neg_item["importance"] == 5

    noise_item = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "組織変更及び人事異動に関するお知らせ",
            "summary": "",
            "stock_code": "1234",
        }
    )
    assert noise_item["importance"] == 1
    assert noise_item["sentiment"] == "neutral"

    # Buyback progress/status/result reports should NOT be tagged as 自社株買い catalyst
    buyback_status = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "自己株式の取得状況に関するお知らせ",
            "summary": "企業: 東京海上 / 証券コード: 8766",
            "stock_code": "8766",
        }
    )
    assert "自社株買い" not in buyback_status["tags"]
    assert buyback_status["importance"] == 1
    assert buyback_status["sentiment"] == "neutral"

    buyback_result = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "自己株式立会外買付取引（ToSTNeT-3）による自己株式の取得結果及び取得終了に関するお知らせ",
            "summary": "企業: 片倉 / 証券コード: 3001",
            "stock_code": "3001",
        }
    )
    assert "自社株買い" not in buyback_result["tags"]
    assert buyback_result["importance"] == 1

    # New buyback decision or cancellation MUST still be tagged as 自社株買い
    buyback_cancel = enrich_item_with_rules(
        {
            "category": "tdnet",
            "title": "自己株式の取得終了及び自己株式の消却に関するお知らせ",
            "summary": "",
            "stock_code": "7203",
        }
    )
    assert "自社株買い" in buyback_cancel["tags"]
    assert buyback_cancel["importance"] == 5


def test_api_endpoints() -> None:
    os.environ["STOCK_RADAR_DISABLE_BG"] = "1"
    with tempfile.TemporaryDirectory() as tmpdir:
        db.DATA_DIR = Path(tmpdir)
        db.DB_PATH = db.DATA_DIR / "test.db"
        db.init_db()

        sample = enrich_item_with_rules(
            {
                "id": "test_item_001",
                "category": "tdnet",
                "source_id": "tdnet",
                "source_name": "適時開示 (TDnet)",
                "title": "自己株式取得に係る事項の決定に関するお知らせ",
                "summary": "企業: テスト株式会社 / 証券コード: 7203",
                "url": "https://example.com/test.pdf",
                "published_at": db.now_jst_iso(),
                "stock_code": "7203",
                "company_name": "テスト株式会社",
            }
        )
        db.upsert_items([sample])

        from app.main import app

        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
            assert client.get("/").status_code == 200
            assert client.get("/manifest.webmanifest").status_code == 200
            assert client.get("/sw.js").status_code == 200

            r_items = client.get("/api/items?tag=自社株買い&min_importance=4")
            assert r_items.status_code == 200
            body = r_items.json()
            assert body["total"] == 1
            assert body["items"][0]["stock_code"] == "7203"

            r_mob = client.get("/api/mobile-info")
            assert r_mob.status_code == 200
            assert "<svg" in r_mob.json()["qr_svg"]

            r_set = client.get("/api/settings")
            assert r_set.status_code == 200
            assert "settings" in r_set.json()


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
                # Public endpoints remain accessible for PWA shell & healthchecks
                assert client.get("/api/health").status_code == 200
                assert client.get("/").status_code == 200
                assert client.get("/manifest.webmanifest").status_code == 200

                st = client.get("/api/auth/status").json()
                assert st == {"auth_enabled": True, "authenticated": False}

                # Protected endpoints return 401 before login
                assert client.get("/api/items").status_code == 401
                assert client.get("/api/settings").status_code == 401

                # Wrong passcode rejected
                bad = client.post("/api/auth/login", json={"passcode": "wrong"})
                assert bad.status_code == 401

                # Correct passcode sets session cookie and unlocks APIs
                ok = client.post("/api/auth/login", json={"passcode": "secret-9876"})
                assert ok.status_code == 200
                assert client.get("/api/auth/status").json()["authenticated"] is True
                assert client.get("/api/items").status_code == 200

                # Logout re-locks APIs
                assert client.post("/api/auth/logout").status_code == 200
                assert client.get("/api/items").status_code == 401
    finally:
        os.environ.pop("APP_PASSCODE", None)


if __name__ == "__main__":
    test_stock_code_extraction()
    test_catalyst_tagging_and_scoring()
    test_api_endpoints()
    test_passcode_auth_flow()
    print("ALL TESTS PASSED!")

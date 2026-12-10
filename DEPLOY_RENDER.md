# ニュースレ — GitHub & Render 更新手順

このアプリは GitHub リポジトリ（`https://github.com/namacha356/jp-stock-radar`）と Render が連携しているため、GitHub のファイルを更新するだけで Render 側（`https://jp-stock-radar.onrender.com`）が自動で再ビルド＆公開されます。

---

## 更新手順（ブラウザだけで完了）

1. [https://github.com/namacha356/jp-stock-radar](https://github.com/namacha356/jp-stock-radar) を開きます。
2. 古い株用ファイルが残っていると混乱するため、任意で不要ファイル（`app/analyzer.py`, `app/collectors/tdnet.py`, `edinet.py`, `prtimes.py`, `news_rss.py`）を削除してもOKです（残っていても動作には影響しません）。
3. 「**Add file**」→「**Upload files**」をクリックします。
4. PCのフォルダ **`dist\github_upload`** を開き、**中にあるファイル・フォルダをすべて選択してドラッグ＆ドロップ**します。
   - 含まれるもの：`app/`, `static/`, `tests/`, `Dockerfile`, `render.yaml`, `pyproject.toml`, `.gitignore`, `.dockerignore`, `README.md`, `DEPLOY_RENDER.md`
   - ※ローカルの `.venv` や `data/`（DB・APIキー）は含まれていません。
5. ページ下の「**Commit changes**」をクリックします。
6. Render が自動で Docker ビルドを開始し、約2〜3分で `https://jp-stock-radar.onrender.com` が「**ニュースレ**」に更新されます！

---

## Render 環境変数について
- **`APP_PASSCODE`**: 現在の設定をそのまま維持すれば、引き続きパスコードロックが有効です（スマホの30日間ログイン状態もそのまま維持されます）。
- **`GEMINI_API_KEY`**: **未設定のままでOK**です（記事本文から自動で要点抽出＆3行まとめが動きます）。後から登録するとAI要約に自動アップグレードされます。

---

## スマホPWAで旧画面がキャッシュされている場合
Service Worker のキャッシュを `newsre-v1` に刷新しているため、通常は一度リロードまたはアプリ再起動で自動的に新デザインへ切り替わります。

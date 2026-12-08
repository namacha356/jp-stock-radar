# 外出先（4G/5G）からスマホアプリとして使う手順（Render 無料プラン）

この手順を行うと、**自宅PCの電源が切れていても24時間いつでも固定URL（HTTPS）**でアクセスでき、iPhone / Android のホーム画面から完全なPWAアプリとして使えます。
また、`APP_PASSCODE` を設定することで、**自分だけのパスコードロック付き**で安全に運用できます。

---

## ステップ1：GitHub にリポジトリを作成（無料・ブラウザ操作のみ）

1. [GitHub](https://github.com/) にログイン（未登録なら無料作成）。
2. 右上の「**+**」→「**New repository**」をクリック。
   - **Repository name**: `jp-stock-radar`
   - **Visibility**: **Private（非公開）** を選択（おすすめ）
   - 「**Create repository**」をクリック。
3. 次の画面で「**uploading an existing file**」のリンクをクリック。
4. PCのフォルダ `dist\github_upload` を開き、**中にあるファイル・フォルダをすべて選択してドラッグ＆ドロップ**します。
   - 含まれるもの：`app/`, `static/`, `tests/`, `Dockerfile`, `render.yaml`, `pyproject.toml`, `.gitignore`, `.dockerignore`, `README.md`
   - ※ローカルの `.venv` や `data/`（DB・APIキー）は含まれていないので安全です。
5. ページ下の「**Commit changes**」をクリックしてアップロード完了！

---

## ステップ2：Render にデプロイ（無料・約3分）

1. [Render](https://render.com/) にアクセスし、「**Sign up / Log in with GitHub**」で無料ログイン。
2. 右上の「**New +**」→「**Blueprint**」をクリック。
3. 先ほど作った GitHub リポジトリ `jp-stock-radar` を選択し、「**Connect**」をクリック。
   - 同梱の `render.yaml` と `Dockerfile` が自動で認識されます（リージョンはアジア最寄りの Singapore に設定済み）。
4. 環境変数（Environment Variables）の入力欄が表示されるので設定します：
   - **`APP_PASSCODE`**（推奨）: 好きなパスコード（例：`自分の秘密の暗証番号や英数字`）→ **これを設定するとアプリにロック画面が付きます**
   - **`GEMINI_API_KEY`**（任意）: Google AI Studio の無料APIキー（入力すると外出先でもAI一言要約が使えます）
   - **`EDINET_API_KEY`**（任意）: 金融庁 EDINET APIキー（無料・未入力でも速報RSSで自動補完）
5. 「**Apply**」をクリックすると自動でビルド＆公開が始まります（初回ビルドは約2〜3分）。
6. 完了すると `https://jp-stock-radar-xxxx.onrender.com` のような **固定HTTPS URL** が発行されます！

---

## ステップ3：スマホのホーム画面に追加してアプリ化

1. 発行された `https://〜.onrender.com` をスマホで開きます。
2. 設定した **`APP_PASSCODE`** を入力してロック解除します（一度解除すると30日間ログインが維持されます）。
3. ホーム画面に追加します：
   - **iPhone (Safari)**: 画面下の共有アイコン（↑）→「**ホーム画面に追加**」
   - **Android (Chrome)**: 右上メニュー（⋮）→「**アプリをインストール**」（または「ホーム画面に追加」）

---

## 運用上のポイント
- **無料プランのスリープについて**: Render無料枠は15分間アクセスがないと自動でスリープします。次回開いたときに起動まで20〜40秒ほどかかることがありますが、数秒待てば最新ニュースを自動取得して表示されます。
- **監視銘柄・ブックマーク**: スマホ側（`localStorage`）に保存されるため、サーバーが再起動しても消えません。
- **パスコードを変更したい時**: Render管理画面 → Environment → `APP_PASSCODE` を書き換えて保存するだけで即時反映されます。

# アプリ名: コース料理 店舗予約管理アプリ

---

## 概要

コース料理を提供する飲食店向けの **店舗予約管理 Web アプリケーション** です。
SQLite（Peewee ORM）と Flask を用いて、**顧客・コース料理・予約** の 3 つのデータ（リレーションあり）について、登録・一覧表示・編集を行います。
トップページでは、登録されたデータを集計した分析ダッシュボードを表示します。

- **第10回の開発範囲**: 顧客・コース料理・予約それぞれのデータ登録・一覧表示・編集機能の実装
- **第11回の開発範囲**: トップページ（`/`）のダッシュボード化。実績売上・今後 30 日の確定見込み売上・平均客単価・キャンセル率の KPI、売上と来客数の推移（実績・予約済み・予測）、コース別ランキング、コース区分比、直近 3 日の予約一覧とアレルギー確認アラートを表示する

## メンバー構成と役割

> ※個人情報保護のため、氏名・学籍番号は記載せず **GitHub ID のみ** を記載します（確定後に `@<...>` を各自の GitHub ID に書き換えてください）。

| GitHub ID | 役職 | 担当データ / 領域 | 主なフィールド案 | 第10回で行うこと | 想定担当ファイル |
| --- | --- | --- | --- | --- | --- |
| `@Icchann` | リーダー（プロジェクト管理・共通基盤担当） | 全体管理・共通ファイル・トップページ | - | 役割分担と設計確定、開発サポート、PR レビュー・マージ、リポジトリ管理、共通ファイルの統合、トップページ整備 | `models/__init__.py`<br>`routes/__init__.py`<br>`templates/index.html`<br>`static/base-style.css`<br>`README.md` |
| `@yuukikozakai3026-ctrl` | 顧客管理担当 | **顧客（`Customer`）** | 氏名、電話番号、アレルギー・備考（任意） | 顧客データのモデル作成、一覧表示・新規登録・編集画面の実装 | `models/customer.py`<br>`routes/customer.py`<br>`templates/customer_{list,add,edit}.html` |
| `@rrrrr6776` | コース料理管理担当 | **コース料理（`Course`）** | コース名、区分（ランチ/ディナー等）、1人あたり料金、内容メモ | コース料理データのモデル作成、一覧表示・新規登録・編集画面の実装 | `models/course.py`<br>`routes/course.py`<br>`templates/course_{list,add,edit}.html` |
| `@momiji-jp` | 予約管理担当（リレーション担当） | **予約（`Reservation`）** | 顧客（外部キー）、コース料理（外部キー）、予約日時、人数、予約状況（予約済/来店済/キャンセル） | 顧客とコースを紐づける予約モデルの作成、一覧表示・新規登録・編集画面の実装 | `models/reservation.py`<br>`routes/reservation.py`<br>`templates/reservation_{list,add,edit}.html` |

## ファイル構成

```text
.
├── .github/
│   └── workflows/
│       ├── ci.yml                       # GitHub Actions CI（構文・Ruff・unittest）
│       └── ai-review.yml                # Gemini API 無料枠 AI レビュー（試験導入）
├── docs/
│   ├── rules.md                         # チーム共通 AI・Git 開発ルール
│   ├── db_course.md                     # DB 設計: Course
│   ├── db_customer.md                   # DB 設計: Customer
│   ├── db_reservation.md                # DB 設計: Reservation
│   ├── course.md                        # 機能実装 詳細設計書: コース料理管理
│   ├── detail_customer-model.md         # 機能実装 詳細設計書: 顧客
│   ├── analytics_current.md             # 第11回 設計書: 現在分析（get_current_stats）
│   ├── analytics_forecast.md            # 第11回 設計書: 未来予測（get_future_forecast）
│   ├── images/                          # README 用の画像（動作 GIF）
│   ├── manual/                          # CI・AI レビューの仕組み説明書
│   └── template/
│       ├── detail_template.md           # 機能実装用 詳細設計書テンプレート
│       └── analytics_template.md        # 第11回 集計機能の共通仕様・設計依頼書
├── models/                              # Peewee モデル定義（DB テーブル）
│   ├── __init__.py                      # モデル登録・DB 初期化（MODELS）
│   ├── db.py                            # SQLite（my_database.db）接続定義
│   ├── customer.py                      # 顧客モデル（Customer）
│   ├── course.py                        # コース料理モデル（Course）
│   └── reservation.py                   # 予約モデル（Reservation）
├── routes/                              # Flask Blueprint（URL ルーティング）
│   ├── __init__.py                      # Blueprint まとめ登録（blueprints）
│   ├── customer.py                      # 顧客の一覧・登録・編集（/customers/）
│   ├── course.py                        # コース料理の一覧・登録・編集（/courses/）
│   └── reservation.py                   # 予約の一覧・登録・編集（/reservations/）
├── services/
│   └── stats.py                         # 集計処理（現在分析 get_current_stats・未来予測 get_future_forecast）
├── scripts/
│   └── ai_review.py                     # Gemini API 無料枠レビュー実行スクリプト
├── static/
│   └── base-style.css                   # 一覧・登録・編集画面の共通スタイルシート
├── templates/                           # HTML テンプレート（Jinja2）
│   ├── index.html                       # トップページ（集計ダッシュボード、Chart.js v4）
│   ├── customer_{list,add,edit}.html    # 顧客画面
│   ├── course_{list,add,edit}.html      # コース料理画面
│   └── reservation_{list,add,edit}.html # 予約画面
├── tests/
│   ├── test_smoke.py                    # 主要画面と DB 連携の通しテスト
│   ├── test_stats_current.py            # 現在分析の単体テスト
│   ├── test_stats_forecast.py           # 未来予測の単体テスト
│   └── test_ai_review.py                # AI レビュースクリプトの単体テスト
├── app.py                               # Flask アプリ本体・エントリポイント
├── requirements.txt                     # Python 依存パッケージ一覧
├── .python-version                      # 使用 Python バージョン（3.14.4）
└── README.md                            # プロジェクト概要・メンバー構成・使い方
```

## 自動チェック・AI レビュー体制（試験導入）

> **※ お試し（試験導入）について**
> このリポジトリの AI 自動レビューおよび追加チェックは、**すべて無料枠を活用した試験導入（お試し運用）** として組み込んでいます。運用しながら設定の見直し・調整・停止を行う場合があります。AI の指摘は 1 次チェック（下見）として参考にし、最終確認とマージ判断は必ず人間（リーダー）が行います。

1. **GitHub Actions CI**（`.github/workflows/ci.yml`）: Python 構文チェック（`compileall`）、重大バグ検査（`ruff`）、自動テスト（`unittest`）
2. **Gemini API 無料枠 AI レビュー**（`.github/workflows/ai-review.yml` / `scripts/ai_review.py`）: PR 差分を `docs/rules.md` と `docs/db_*.md` に照らし合わせて設計ズレを自動コメント（課金未連携の無料枠を使用）

### 開発ドキュメント
- チーム共通 AI・Git 開発ルール: [docs/rules.md](docs/rules.md)
- 機能実装用 詳細設計書テンプレート: [docs/template/detail_template.md](docs/template/detail_template.md)
- CI（自動チェック）の仕組みと導入理由: [docs/manual/ci_guide.md](docs/manual/ci_guide.md)
- AI 自動レビューの仕組み・設計・導入手順: [docs/manual/ai_review_guide.md](docs/manual/ai_review_guide.md)

## アピールポイント

![ダッシュボードの操作例（期間の切替、コース区分比の切替、予約の登録がダッシュボードに反映されるまで）](docs/images/dashboard_demo.gif)

> GIF は、氏名と電話番号を「サンプル顧客 001」などの仮の値に置き換え、今後 30 日分の予約を加えたデモ用データで撮影しています。

1. **過去の実績と、これからの見込みを 1 つの画面で比べられる**
   - 売上金額と来客数のグラフに、実績（青）・予約済み（緑）・予測（オレンジ）を同じ軸で重ねて表示します。
   - 上部のタブで「全期間／年／1ヶ月分」を切り替えると、KPI とグラフが連動して切り替わります。当月は、基準日までの実績と月末までの予測を合算した着地見込みを表示します。
2. **店舗の判断に使える 4 つの KPI**
   - 実績売上と前月比（前月の同じ日までと比較）、今後 30 日の確定見込み売上とキャンセルを加味した着地見込み、平均客単価、キャンセル率（件数・金額）と機会損失額を表示します。
3. **予約データから将来の売上を予測**
   - 直近 6 ヶ月と前年同月の実績を 0.7 : 0.3 で重み付けし、その月の週末（金〜日）の多さに応じた係数（0.80〜1.25）をかけて予測します。
   - 過去の実績はキャンセルを除いた値なので、キャンセル率はこれからキャンセルが起こり得る確定予約にだけかけ、二重に割り引かないようにしています。
4. **現場スタッフ向けの直近パネル**
   - 今日から 3 日以内の予約を一覧にし、同じ日時の予約人数が席数（仮定 40 席）の 8 割以上になる枠を黄色で注意表示します。
   - アレルギーが登録された顧客の直近予約を、表記を変えずにそのまま一覧表示し、確認漏れを防ぎます。
5. **登録した内容がすぐに集計へ反映される**
   - 予約・顧客・コース料理を画面から登録・編集すると、トップページの KPI・グラフ・直近パネルにそのまま反映されます（GIF の後半）。
6. **安全性と品質への配慮**
   - ダッシュボードに表示する顧客名やアレルギーなどの自由入力は `textContent` で描画し、XSS（スクリプトの埋め込み）を防いでいます。
   - 基準日は日本時間（JST）に固定し、サーバーのタイムゾーンに左右されないようにしています。
   - 集計に必要なデータは JOIN でまとめて取得し、N+1 クエリを避けています。
   - PR ごとに GitHub Actions の CI（構文チェック・Ruff・unittest）と Gemini による AI レビューが自動で動きます。

## 動作条件: require

```text
Python 3.14.4（.python-version で固定）

# Python ライブラリ（requirements.txt）
Flask==3.1.3
peewee==4.5.3
```

- トップページのグラフ描画ライブラリ（Chart.js v4）を CDN から読み込むため、ブラウザがインターネットに接続できる必要があります。

## パッケージの導入

Python 3.14.4 でプロジェクト専用の仮想環境（`.venv`）を作り、その中に依存パッケージを入れます。

```bash
# pyenv を使う場合、このフォルダでは .python-version により 3.14.4 が選ばれます
python --version                 # Python 3.14.4 と表示されることを確認
python -m venv .venv
source .venv/bin/activate        # Windows は .venv\Scripts\activate
python -m pip install -r requirements.txt
```

## 使い方: usage

```bash
$ source .venv/bin/activate      # Windows は .venv\Scripts\activate
$ python app.py
# ブラウザで "http://localhost:8080" にアクセス
```

- トップページ（`/`）に集計ダッシュボードが表示されます。上部の「全期間／年／1ヶ月分」で表示期間を、コース区分比の「実績／今後30日」で集計対象を切り替えられます。
- 左のサイドバーから、予約・顧客・コース料理の登録画面と一覧画面へ移動できます。一覧の「編集」から登録内容を変更できます。
- データは、`python app.py` を実行したフォルダの `my_database.db`（SQLite）に保存されます。テーブルは起動時に自動で作られます。

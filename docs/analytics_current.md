# 第11回 データ分析設計書：現在の整頓（現在分析）

本ドキュメントは、[docs/template/analytics_template.md](template/analytics_template.md) および [docs/rules.md](rules.md) に基づき、第11回ダッシュボード機能のうち **「現在の整頓（過去〜現在の実績集計・現状把握）」** の詳細設計を定義する設計書です。

---

## 1. 基本情報

- **担当区分**: 現在の整頓（現在分析）
- **担当者**: `@<GitHub ID>`（※PR 作成時に自身の GitHub ID へ書き換えてください。氏名・学籍番号は記載しないこと）
- **作業予定ブランチ名**: `feat/analytics-current-stats`
- **参照ドキュメント**:
  - [docs/rules.md](rules.md)（チーム共通 AI 開発ルール）
  - [docs/template/analytics_template.md](template/analytics_template.md)（第11回 共通仕様・設計依頼書）
  - [docs/db_customer.md](db_customer.md)（顧客モデル設計）
  - [docs/db_course.md](db_course.md)（コース料理モデル設計）
  - [docs/db_reservation.md](db_reservation.md)（予約モデル設計）

---

## 2. 共通契約・前提条件

### 2.1 ファイル配置と関数シグネチャ
- **配置先**: `services/stats.py`
- **公開関数名**: `get_current_stats(base_date=None) -> dict`
  - `base_date`: 集計の基準日（`datetime.date` / `datetime.datetime` / `None`）。`None` の場合は、日本時間の現在日時（`datetime.now().date()`）を基準日とする。テスト時や過去時点の再現確認で任意の日付を指定できるよう引数で受け取る。
- **使用モデル（既存 3 テーブルのみ）**: `Customer`, `Course`, `Reservation`
  - 天気・周辺イベント・祝日外部 API・原価・在庫などの外部データや新規テーブルは使用しない。

### 2.2 既存定数と新規追加定数
`models/` 側の既存定数を必ず `import` して使用し、文字列リテラルやマジックナンバーの直書きを行わない。

- **既存定数（import して利用）**:
  - `models/course.py`: `CATEGORY_LUNCH`, `CATEGORY_DINNER`, `CATEGORY_OTHER`, `ALLOWED_CATEGORIES`, `CATEGORY_LABELS`
  - `models/reservation.py`: `STATUS_CANCELLED`
- **新規追加定数（`services/stats.py` 内に定義）**:

| 定数名 | 値 | 定義場所 | 用途 |
| --- | --- | --- | --- |
| `RECENT_DAYS` | `14` | `services/stats.py` | 現在分析（売上推移・コース区分別・リピーター分析）の対象日数（基準日を含む直近14日間） |
| `REPEAT_MIN_RESERVATIONS` | `2` | `services/stats.py` | リピーターと判定する最小有効予約回数 |
| `RATE_DECIMAL_PLACES` | `1` | `services/stats.py` | 売上構成比・リピーター比率（％）の丸め小数点以下桁数 |

---

## 3. 実装したい機能・指標と、その意味・意図

今回の現在分析では、**基準日を含む直近 14 日間**（`base_date - (RECENT_DAYS - 1)日 00:00:00` 以上、`base_date + 1日 00:00:00` 未満）の有効予約（`status != STATUS_CANCELLED`）を対象とし、以下の **3 つの切り口** で集計を行います。

### 3.1 コース区分別分析（`category_breakdown`）

- **対象範囲**: 直近 14 日間の有効予約（`base_date - (RECENT_DAYS - 1)日 00:00:00 <= reserved_at < base_date + 1日 00:00:00` かつ `status != STATUS_CANCELLED`）
- **集計単位**: `ALLOWED_CATEGORIES`（`CATEGORY_LUNCH`, `CATEGORY_DINNER`, `CATEGORY_OTHER`）の 3 区分すべてを必ず出力する（予約が 0 件の区分も欠落させない）。
- **計算式**:
  - 各区分ごとに `予約件数`、`合計人数`、`売上金額（SUM(Course.price_per_person * Reservation.party_size)）`、`売上構成比（区分売上 / 全区分売上合計 * 100）` を算出する。
  - 表示名は `CATEGORY_LABELS[category]` から取得する。
- **このロジックの意味と店舗での使い道**:
  - コース料理店では、ランチとディナーで単価・客層・利益率が大きく異なります。直近 14 日間でどの区分が売上の何割を支えているか（構成比）や組数・人数を把握することで、直近のトレンドを踏まえた人員シフトの配分や、弱い時間帯（例：ランチの集客強化など）の判断に役立ちます。

---

### 3.2 直近の日別推移（`daily_trend`）

- **対象範囲**: `base_date - (RECENT_DAYS - 1)日` から `base_date` までの連続した 14 日間
- **集計方法**:
  - 1 日ごとに、`日付（YYYY-MM-DD）`、`有効売上（status != STATUS_CANCELLED の Course.price_per_person * Reservation.party_size 合計）`、`有効予約件数（status != STATUS_CANCELLED）`、`有効人数（status != STATUS_CANCELLED の party_size 合計）` を算出する。
  - **予約が 0 件の日であっても日付を省略せず、すべての項目を `0` として要素を生成する**。
- **このロジックの意味と店舗での使い道**:
  - 直近 2 週間の推移を日付の抜け漏れがない連続データとして渡すことで、表示担当がそのまま日別推移グラフ（棒グラフ・折れ線グラフ）を描画できます。店舗スタッフは「平日と週末の売上の差」や「直近の予約件数・来客数の増減傾向」を直感的に読み取れます。

---

### 3.3 顧客特性分析：リピーター比率・リピーター売上比率（`customer_insights`）

- **対象範囲**: 直近 14 日間の有効予約（`base_date - (RECENT_DAYS - 1)日 00:00:00 <= reserved_at < base_date + 1日 00:00:00` かつ `status != STATUS_CANCELLED`）を持つ顧客
- **計算式**:
  - 直近 14 日間における `Customer.id` ごとの有効予約回数を数え、`REPEAT_MIN_RESERVATIONS` 回（2回）以上利用している顧客を「リピーター」、1回のみの顧客を「単回利用（新規含む）」と定義する。
  - **全利用顧客数（`total_unique_customers`）**: 直近 14 日間に有効予約を 1 件以上持つユニーク顧客数
  - **リピーター顧客数（`repeat_customer_count`）**: 直近 14 日間に有効予約回数が 2 回以上のユニーク顧客数
  - **リピーター顧客比率（`repeat_customer_rate`, %）**: `round(リピーター顧客数 / 全利用顧客数 * 100, RATE_DECIMAL_PLACES)`
  - **リピーター売上構成比（`repeat_sales_ratio`, %）**: `round(リピーターによる直近14日間の売上合計 / 直近14日間の全有効売上合計 * 100, RATE_DECIMAL_PLACES)`
- **このロジックの意味と店舗での使い道**:
  - 直近 2 週間の営業において、「単発利用の顧客が中心なのか」「短期間で繰り返し来店している固定客（リピーター）が売上に貢献しているのか」を把握できます。リピーター比率や売上構成比を見ることで、直近の施策（リピート促進・再来店案内や新規集客）の効果や課題を判断できます。

---

## 4. インターフェース仕様（`get_current_stats` の戻り値）

表示担当が仮データで先行開発でき、結合時にキー名の齟齬が起きないよう、`get_current_stats(base_date=None)` の戻り値構造を以下の通り固定します。

### 4.1 戻り値の全体構造（型と例）

```python
{
    "base_date": "2026-12-17",  # str (YYYY-MM-DD)
    "has_data": True,           # bool (直近14日間に有効予約が1件以上あれば True)
    "category_breakdown": [
        {
            "category": "lunch",              # str (CATEGORY_LUNCH 等)
            "label": "ランチ",                # str (CATEGORY_LABELS から取得)
            "reservation_count": 28,          # int (件)
            "guest_count": 72,                # int (人)
            "sales": 288000,                  # int (円)
            "sales_ratio": 22.6,              # float (%) 売上構成比
        },
        # ... dinner, other の順に全区分を必ず含む
    ],
    "daily_trend": [
        {
            "date": "2026-12-04",             # str (YYYY-MM-DD)
            "sales": 45000,                   # int (円) 有効売上 (status != STATUS_CANCELLED)
            "reservation_count": 4,           # int (件) 有効予約件数 (status != STATUS_CANCELLED)
            "guest_count": 10,                # int (人) 有効人数 (status != STATUS_CANCELLED)
        },
        # ... RECENT_DAYS (14) 日分、日付昇順で隙間なく並べる
    ],
    "customer_insights": {
        "total_unique_customers": 45,         # int (人) 有効予約のあるユニーク顧客数
        "repeat_customer_count": 12,          # int (人) リピーター顧客数
        "repeat_customer_rate": 26.7,         # float (%) リピーター顧客比率
        "repeat_sales_ratio": 34.2,           # float (%) リピーター売上構成比
    },
}
```

### 4.2 表示担当向けの補足ルール
- `has_data` が `False` の場合（直近 14 日間の有効予約が 0 件のとき）でも、上記すべてのキーが存在する空／ゼロ値の辞書を返すため、テンプレート側はそのまま安全に描画できます。

---

## 5. データ 0 件・異常値・境界値への対応

1. **予約データが 0 件のとき**:
   - SQL / Peewee の `fn.SUM(...)` は対象 0 件時に `None` を返すため、必ず `or 0` で `int` の `0` にフォールバックする（[db_reservation.md](db_reservation.md#L74-L81) に準拠）。
   - `has_data` を `False` に設定し、`category_breakdown` は全区分 `0` 値、`daily_trend` は 14 日分の `0` 埋めリスト、`customer_insights` はすべて `0` / `0.0` で返す。
2. **ゼロ除算（分母が 0）の防止**:
   - 区分売上構成比（分母：全区分売上合計）、リピーター顧客比率（分母：全利用顧客数）、リピーター売上構成比（分母：全有効売上合計）は、いずれも分母が `0` 以下なら割り算を行わず `0.0` を返す。
3. **日付境界と `base_date` の正規化**:
   - `base_date` に `datetime` が渡された場合は `.date()` に変換して日付単位で扱う。
   - 日（および直近 14 日間）の範囲検索は `<= 23:59:59` ではなく、`開始日 00:00:00 以上、終了日翌日 00:00:00 未満` の半開区間で比較し、秒・マイクロ秒の取りこぼしを防ぐ。
4. **未知の区分・不正データへの耐性**:
   - コース区分や予約状況はモデル側の定数を参照する前提だが、万が一 `Course.category` に想定外の値が入っているデータが DB に存在しても処理全体が例外で落ちないよう、区分別集計の受け皿は `ALLOWED_CATEGORIES` で初期化し、既知の定数に一致するもののみ加算する。
5. **単価改定の影響（前提の明記）**:
   - [db_reservation.md](db_reservation.md#L84) の通り、現在の `Reservation` には予約時点の単価スナップショット列がないため、売上は現在の `Course.price_per_person` で計算される。

---

## 6. 変更・追加するファイルと共通ファイルへの影響

| ファイルパス | 操作 | 変更内容と影響範囲 |
| --- | --- | --- |
| `docs/analytics_current.md` | 新規作成 | 本設計書 |
| `services/stats.py` | 編集（実装時） | 新規追加定数、内部ヘルパー関数、および `get_current_stats(base_date=None)` の実装。未来予測担当の `get_future_forecast` とは関数を分離して競合を防ぐ。 |
| `tests/test_stats_current.py` | 新規作成（実装時） | データ 0 件、境界日付、ゼロ除算、区分別・日別推移・リピーター集計の単体テスト |
| `app.py` | 影響確認（最小限） | `/` ルートから `get_current_stats()` を呼び出して `templates/index.html` へ渡す。リーダーによる土台 PR で未接続の場合のみ事前合意の上で最小限追記する。 |
| `models/*.py` | 変更なし | 定数・モデルの `import` のみ。スキーマ変更は行わない。 |
| `requirements.txt` | 変更なし | Python 標準ライブラリ（`datetime` 等）と既存の `peewee` のみで実装し、新規ライブラリは追加しない。 |

---

## 7. 今回のスコープ外（今後の拡張アイデアメモ）

`analytics_template.md` 第 3 項に従い、今回の実装対象外だが今後の拡張候補として記録しておくアイデアです。

- **サマリー指標・コース別ランキング・キャンセル分析**: 本日／今月売上、前月同日比、人気コースランキング、キャンセル率・機会損失額の可視化
- **外部要因との相関分析**: 天気・気温・地域のイベント・祝日を考慮した売上変動分析
- **予約時点単価のスナップショット保存**: `Reservation` に `unit_price` を保存し、コース価格改定後も過去売上が変動しないようにする改善
- **原価・粗利分析**: コースごとの原価情報を追加し、売上ではなく粗利益ベースでの分析を行う

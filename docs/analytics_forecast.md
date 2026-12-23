# 第11回 データ分析・ダッシュボード 設計書（未来予測担当）

> 本ドキュメントは [docs/template/analytics_template.md](template/analytics_template.md) および [docs/rules.md](rules.md) に基づく、**未来予測（`get_future_forecast`）**の設計書です。
> 整頓担当（`get_current_stats`／PR #14 `docs/analytics_current.md`）の戻り値仕様は変更せず、表示担当（`templates/index.html`／PR #15）と連携する未来予測側のみを定義します。
> なお、`models/reservation.py` の `STATUS_CANCELLED`・`MIN_PARTY_SIZE`・`MAX_PARTY_SIZE`、および `models/course.py` の `ALLOWED_CATEGORIES`・`CATEGORY_LABELS` は `main` 上での実在を確認済みです。

---

## 1. 基本情報

| 項目 | 記入内容 |
| --- | --- |
| 担当区分 | 予測（未来予測・見込み算出・直近予約/アラート連携） |
| 担当者 | `@rrrrr6776` |
| 作業予定ブランチ名 | `feat/analytics-forecast`（設計書 PR は `docs/analytics-forecast`） |
| 対象関数 | `services/stats.py` 内の `get_future_forecast(base_date=None) -> dict` |
| 使用モデル | `Course`、`Reservation`、`Customer`（既存 3 テーブルのみ使用） |
| 連携元関数 | `services/stats.py` 内の `get_current_stats(base_date=None)`（PR #17 マージ済み・自動計算で参照） |

---

## 2. 実装したい機能・指標と、その意味・意図（多角的アプローチ）

単一日付のコピーは行わず、**① `get_current_stats(base_date)` の完了済み過去実績（`monthly_trend[:-1]`・`kpi`）**、**②対象月のカレンダー構成（日数・曜日構成）**、**③ `base_date + 1日 00:00:00` 以降の予約（`Reservation`）**を組み合わせて算出します。

### 参照するデータと「なぜ必要か・どうやって参照するか」

1. **整理担当の自動計算結果（`get_current_stats`）**
   - **なぜ必要か**: 過去実績・キャンセル率を重複計算せず、PR #14 / PR #17 で確定した最新値をそのまま利用するためです。
   - **どうやって参照するか**: `current_stats = get_current_stats(base_date)` を呼び出し、`has_data`、`monthly_trend[:-1]`（完了済みの前月以前）、`monthly_trend[-1]`（当月途中実績）、`kpi["cancel_rate_by_sales"]` を参照します。
2. **既存 DB データ（`Course` / `Reservation` / `Customer`）**
   - **なぜ必要か**: 未来予約の売上・人数・区分内訳、および直近 3 日以内の予約一覧とアレルギー確認アラートを算出するためです。
   - **どうやって参照するか**: Peewee の N+1 クエリを防ぐため、`Reservation.select(Reservation, Course, Customer).join(Course).switch(Reservation).join(Customer)` で一括取得します。`MIN_PARTY_SIZE` / `MAX_PARTY_SIZE` は異常値・境界値チェック（範囲外レコードの警告／除外判定）に利用し、実装時に未使用となる場合は `import` から外します。
3. **カレンダー情報（暦・曜日・月別日数）**
   - **なぜ必要か**: 月ごとの日数差や週末（金・土・日）の偏りを反映するためです。
   - **どうやって参照するか**: Python 標準ライブラリの `datetime` / `calendar` から対象月の日数と曜日構成を算出します。

### 指標 1: 翌 12 か月の月次売上・人数予測（`monthly_forecast`）と当月接続ルール

- **直近実績と重み**: `monthly_trend[:-1]` のうち直近 `RECENT_FORECAST_MONTHS`（`6` ヶ月、0 円月も母数に含める）から日次基準（`recent_daily_baseline`）を算出します。前年同月が存在する場合は `0.7 * recent_daily_baseline + 0.3 * prev_year_same_month_daily`（確定重み）とし、前年同月が存在しないだけの場合は `recent_daily_baseline` をそのまま使用します。前月以前のデータ自体がない場合のみ `0.0` へフォールバックします。
- **カレンダー係数（`calendar_factor`）**: 対象月の週末（金・土・日）比率を基準比率（`3/7`）と比較し、`clamp(1.0 + WEEKEND_WEIGHT * (weekend_ratio - 3/7), MIN_CALENDAR_FACTOR, MAX_CALENDAR_FACTOR)`（`WEEKEND_WEIGHT = 0.35`, `MIN_CALENDAR_FACTOR = 0.80`, `MAX_CALENDAR_FACTOR = 1.25`）で算出します。
- **予測売上・人数の確定式（キャンセル二重割引の回避）**:
  - `get_current_stats` の `monthly_trend` はキャンセル除外後の有効売上であるため、過去ペース予測へ `(1 - cancel_rate_by_sales / 100)` を掛けると二重割引になります。
  - 暦ベース予測売上: `calendar_sales = round(weighted_daily_baseline * days_in_month * calendar_factor)`
  - 確定予約売上（`confirmed_sales`）: 該当月の `status != STATUS_CANCELLED` 予約の `Course.price_per_person * Reservation.party_size` 合計
  - 予測売上（`predicted_sales`）: `max(confirmed_sales, calendar_sales)`
  - キャンセル加味着地（`adjusted_predicted_sales`）: これからキャンセルが起こり得る確定予約側へ補正を適用する設計とし、`round(confirmed_sales * (1 - cancel_rate_by_sales / 100)) + max(0, calendar_sales - confirmed_sales)`
  - 人数: `confirmed_visitors`（該当月の有効予約人数合計）、`predicted_visitors`（`max(confirmed_visitors, round(weighted_daily_visitors * days_in_month * calendar_factor))`）
  - 丸め方法: 金額・人数は `round()` で整数化、比率は `round(..., FORECAST_RATE_DECIMAL_PLACES)`（`1` 桁）。
- **当月途中実績＋残りの月次接続**: 月次グラフの当月枠は `monthly_trend[-1]`（1 日〜`base_date` の実績）＋当月残り（`base_date + 1日`〜月末の未来予約・予測）を表示側で合算して接続し、二重計上を防ぎます。

### 指標 2: 「1 ヶ月分」タブ用・日別未来予測（`daily_forecast`）と直近 30 日サマリー（`upcoming_summary`）

- **`daily_forecast`**: `base_date + 1日` から当月末日までの各日について、確定予約売上・確定予約人数・予測売上・予測人数を返し、PR #14 の `daily_trend`（当月 1 日〜`base_date`）にそのまま接続できるようにします。
- **`upcoming_summary`**: `base_date + 1日` から `FORECAST_UPCOMING_DAYS`（`30`）日後までの確定見込み売上・予約件数・人数・キャンセル加味着地を返します。

### 指標 3: 区分別将来見込み（`category_forecast`）

- 対象期間は**今後 30 日間（`base_date + 1日`〜`base_date + 30日`）の有効予約**を基本とし、表示側の切替要件に合わせて全未来予約（`reserved_at >= base_date + 1日 00:00:00`）を参照できるよう補助キーも併記します。`ALLOWED_CATEGORIES` の 3 区分を必ず返します。

### 指標 4: 最下段 2 パネル（直近の予約一覧・アレルギー確認アラート）

- **直近の予約一覧（`upcoming_reservations`）**: `base_date` 当日〜`base_date + 3日`（両端含む、`reserved_at < base_date + 4日 00:00:00`）のキャンセル除外予約を `reserved_at` 昇順で返します。
- **アレルギー確認アラート（`allergy_alerts`）**: 上記対象予約のうち `Customer.allergy` に値があるものを抽出し、**原文のまま**返します。席数上限は仮定数 `DEFAULT_SEAT_CAPACITY = 40`（`services/stats.py` 定義）を置き、残席・過密判定の目安に利用します。

---

## 3. インターフェース仕様（戻り値のキー名・型）

```python
{
    "base_date": "2026-12-23",              # str (YYYY-MM-DD, JST基準)
    "source_has_current_data": True,        # bool
    "applied_cancel_rate_by_sales": 0.0,  # float (%)
    "baseline_daily_sales": 0.0,            # float (円/日)
    "seat_capacity_assumption": 40,         # int (仮定席数上限)
    "upcoming_summary": {
        "days": 30,
        "confirmed_sales": 0,
        "adjusted_sales": 0,
        "reservation_count": 0,
        "guest_count": 0,
    },
    "daily_forecast": [                     # base_date + 1日 〜 当月末日
        {
            "date": "2026-12-24",
            "confirmed_sales": 0,
            "confirmed_visitors": 0,
            "predicted_sales": 0,
            "predicted_visitors": 0,
        },
    ],
    "monthly_forecast": [                   # 翌 12 か月分（昇順・必ず 12 要素）
        {
            "month": "2027-01",
            "confirmed_sales": 0,
            "predicted_sales": 0,
            "adjusted_predicted_sales": 0,
            "confirmed_visitors": 0,
            "predicted_visitors": 0,
            "reservation_count": 0,
        },
    ],
    "category_forecast": [                  # 今後 30 日の区分別（ALLOWED_CATEGORIES 全 3 区分）
        {
            "category": "lunch",
            "label": "ランチ",
            "confirmed_sales": 0,
            "reservation_count": 0,
            "sales_ratio": 0.0,
        },
    ],
    "all_future_category_forecast": [       # 全未来予約の区分別（切替タブ補助）
        {
            "category": "lunch",
            "label": "ランチ",
            "confirmed_sales": 0,
            "reservation_count": 0,
            "sales_ratio": 0.0,
        },
    ],
    "upcoming_reservations": [              # base_date 当日〜+3日
        {
            "reservation_id": 1,
            "reserved_at": "2026-12-23 18:00",
            "customer_name": "山田太郎",
            "course_name": "季節のコース",
            "party_size": 4,
            "status": "reserved",
            "allergy": "",
        },
    ],
    "allergy_alerts": [                     # Customer.allergy 原文表示
        {
            "reservation_id": 1,
            "reserved_at": "2026-12-23 18:00",
            "customer_name": "山田太郎",
            "allergy": "えび・かに",
        },
    ],
}
```

### 新規追加定数一覧（すべて `services/stats.py` 内に定義）

| 定数名 | 値 | 用途 |
| --- | --- | --- |
| `FORECAST_MONTHS` | `12` | 月次予測の対象月数 |
| `FORECAST_UPCOMING_DAYS` | `30` | 直近サマリー・区分別集計の対象日数 |
| `UPCOMING_RESERVATION_DAYS` | `3` | 直近予約一覧・アレルギー確認の対象日数（当日含む） |
| `RECENT_FORECAST_MONTHS` | `6` | 過去実績ベースライン算出の対象月数 |
| `RECENT_WEIGHT` | `0.7` | 重み付け平均の直近実績側重み |
| `PREV_YEAR_WEIGHT` | `0.3` | 重み付け平均の前年同月側重み |
| `WEEKEND_WEIGHT` | `0.35` | 週末比率によるカレンダー補正係数 |
| `MIN_CALENDAR_FACTOR` | `0.80` | カレンダー係数下限 |
| `MAX_CALENDAR_FACTOR` | `1.25` | カレンダー係数上限 |
| `DEFAULT_SEAT_CAPACITY` | `40` | 席数上限の仮定数 |
| `FORECAST_RATE_DECIMAL_PLACES` | `1` | 構成比・率の丸め桁数 |

---

## 4. データ 0 件・異常値・境界値への対応

- **予約 0 件 / 前月以前なし**: `baseline_daily_sales = 0.0`、`applied_cancel_rate_by_sales = 0.0`、`monthly_forecast` は 12 要素（`confirmed_sales = 0`, `predicted_sales = 0`, `adjusted_predicted_sales = 0`, `confirmed_visitors = 0`, `predicted_visitors = 0`）、`daily_forecast` は `base_date + 1日`〜月末まで 0 埋め、`category_forecast` / `all_future_category_forecast` は 3 区分とも `0` / `0.0`、`upcoming_reservations` / `allergy_alerts` は `[]`。
- **ゼロ除算**: 分母 `0` 時は `0.0`（または `0`）を返却。
- **未知の `Course.category`**: `ALLOWED_CATEGORIES` 外は除外。
- **`base_date` 正規化**: `datetime` は `.date()` へ変換、`None` は `ZoneInfo("Asia/Tokyo")` 基準の当日。月末日（`base_date.day == 月末`）は `daily_forecast` を `[]` とする。
- **人数範囲外**: `MIN_PARTY_SIZE`〜`MAX_PARTY_SIZE` 外のレコードはログ/警告対象とし、集計時の想定外値として扱う。

### 0 件時の戻り値サンプル

```python
{
    "base_date": "2026-12-23",
    "source_has_current_data": False,
    "applied_cancel_rate_by_sales": 0.0,
    "baseline_daily_sales": 0.0,
    "seat_capacity_assumption": 40,
    "upcoming_summary": {
        "days": 30,
        "confirmed_sales": 0,
        "adjusted_sales": 0,
        "reservation_count": 0,
        "guest_count": 0,
    },
    "daily_forecast": [],
    "monthly_forecast": [
        {
            "month": "2027-01",
            "confirmed_sales": 0,
            "predicted_sales": 0,
            "adjusted_predicted_sales": 0,
            "confirmed_visitors": 0,
            "predicted_visitors": 0,
            "reservation_count": 0,
        },
        # ... 2027-02 〜 2027-12 まで 0 埋め（計 12 要素）
    ],
    "category_forecast": [
        {"category": "lunch", "label": "ランチ", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
        {"category": "dinner", "label": "ディナー", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
        {"category": "other", "label": "その他", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
    ],
    "all_future_category_forecast": [
        {"category": "lunch", "label": "ランチ", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
        {"category": "dinner", "label": "ディナー", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
        {"category": "other", "label": "その他", "confirmed_sales": 0, "reservation_count": 0, "sales_ratio": 0.0},
    ],
    "upcoming_reservations": [],
    "allergy_alerts": [],
}
```

---

## 5. 変更・追加するファイルと共通ファイルへの影響

- **編集対象**: `docs/analytics_forecast.md`、実装時の `services/stats.py`（`get_future_forecast` 担当範囲のみ）・`tests/test_stats_forecast.py`。
- **変更なし**: `get_current_stats`（PR #14 / PR #17）、`models/*.py`、`requirements.txt`、`app.py`（接続は別途合意）。

---

## 6. 検証用ダミーデータの条件

- `Course`: `lunch` / `dinner` / `other` 各 1 件以上（`price_per_person > 0`）。
- `Customer`: `allergy` あり／なしの両方。
- `Reservation`: 過去複数月（前年同月含む場合あり）、`base_date` 当日〜+3 日、+30 日以内、翌 12 か月、`cancelled` 混在。
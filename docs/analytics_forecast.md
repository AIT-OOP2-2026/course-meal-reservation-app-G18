# 第11回 データ分析・ダッシュボード 設計書（未来予測担当）

> 本ドキュメントは [docs/analytics_spec.md](analytics_spec.md) および [docs/rules.md](rules.md) に基づく、**未来予測（`get_future_forecast`）**の設計書です。
> 整頓担当（`get_current_stats`）および表示担当（`templates/index.html`）の仕様は本設計書の対象外です。

---

## 1. 基本情報

| 項目 | 記入内容 |
| --- | --- |
| 担当区分 | 予測（未来予測・見込み算出） |
| 担当者 | `@rrrrr6776` |
| 作業予定ブランチ名 | `feat/analytics-forecast`（設計書PRは `docs/analytics-forecast`） |
| 対象関数 | `services/stats.py` 内の `get_future_forecast(base_date=None) -> dict` |
| 使用モデル | `Course`、`Reservation`（既存テーブルのみ使用） |
| 連携元関数 | `services/stats.py` 内の `get_current_stats(base_date=None)`（自動計算で参照） |

---

## 2. 実装したい機能・指標と、その意味・意図（多角的アプローチ）

「今年の 12/3 がこの金額だったから来年の 12/3 も同じ」といった単一日付のコピーは行いません。
代わりに、**①整理担当の自動計算結果（完了済みの過去月次推移・キャンセル率）**、**②対象月のカレンダー構成（日数・曜日構成・季節月）**、**③すでに確定している将来予約（`Reservation`）**の3つを組み合わせて、翌1年間（12か月分）を月ごとに推計します。

### 参照するデータと「なぜ必要か・どうやって参照するか」

1. **整理担当の自動計算結果（`get_current_stats`）**
   - **なぜ必要か**: 過去の売上推移やキャンセル率を自前で重複計算せず、整頓担当が算出した最新の実績・取りこぼし率をそのまま自動連携するためです。
   - **どうやって参照するか**: 同モジュール（`services/stats.py`）の `current_stats = get_current_stats(base_date)` を呼び出し、`has_data`、`monthly_trend[:-1]`（完了済みの前月以前のみ）、`kpi["cancel_rate_by_sales"]` を自動抽出します。
   - **当月途中データを基準計算から除く理由**: `monthly_trend[-1]` は `base_date` 時点の途中経過であり、そのまま含めると月初の過小評価や日割り換算の過度な振れが生じるため、完了済みの前月以前のみを基準算出に用います（前月データがない初月時は `0.0` へフォールバックし、確定予約 `confirmed_sales` のみで安全に返します）。
2. **既存 DB データ（`Course` / `Reservation`）**
   - **なぜ必要か**: 基準日以降にすでに登録されている予約（`reserved_at >= base_date + 1日 00:00:00`）の確定見込み額や区分別内訳を、実績境界と重複させずに集計するためです。
   - **どうやって参照するか**: `models/course.py` の `Course`、`ALLOWED_CATEGORIES`、`CATEGORY_LABELS` と、`models/reservation.py` の `Reservation`、`STATUS_CANCELLED`、`MIN_PARTY_SIZE`、`MAX_PARTY_SIZE` を `import` し、`Course` と結合して集計します。
3. **カレンダー情報（暦・曜日・月別日数）**
   - **なぜ必要か**: 月ごとの日数（28〜31日）や週末（金・土・日）の偏り、前年同月比・直近月推移の季節性を反映し、単一日の固定値に頼らないためです。
   - **どうやって参照するか**: 外部 API や複雑な外部ファイルは使わず、Python 標準ライブラリの `datetime` / `calendar` から対象月の日数と曜日構成を算出します。

---

### 指標 1: 翌1年間の月次売上予測（`monthly_forecast` — 12か月分）

- **計算ロジック（多角的な算出ステップ・すべて自動計算）**:
  1. **過去実績の自動取得**: `get_current_stats(base_date)["monthly_trend"][:-1]`（完了済みの前月以前）から月別売上列を取得し、直近実績の1日あたり平均売上を自動算出します。前年同月が存在する場合は「直近平均と前年同月の加重平均（例: 直近傾向 0.7・前年同月 0.3）」を用います。前月以前のデータがない場合は `baseline_daily_sales = 0.0` とします。
  2. **カレンダー構成＋キャンセル率補正**: 各予測月について、暦の日数・週末比率からベース予測を出し、整理担当の `kpi["cancel_rate_by_sales"]` を用いた「キャンセル加味着地（`raw_forecast * (1 - cancel_rate_by_sales / 100)`）」もあわせて自動算出します。
  3. **確定予約との統合**: 該当月に登録済みのキャンセル除外予約（`Course.price_per_person * Reservation.party_size`）の合計（`confirmed_sales`）を求め、`predicted_sales = max(confirmed_sales, calendar_sales)` として返します。
- **ロジックの意味・前提・店舗運営での使い道**:
  - 完了済み実績の勢い・季節性・カレンダー構成・キャンセル率・確定予約を突き合わせることで、月初／月末の段差や突発的な数値の偏りを抑えた月次見通しを作れます。
  - 繁忙期に向けた仕入れ・シフト調整や、予約が薄い月の集客施策の検討に活用できます。

### 指標 2: 直近（今後30日間）の確定見込み・キャンセル加味着地（`upcoming_summary`）

- **計算ロジック**:
  - 対象期間: `base_date + 1日` から `FORECAST_UPCOMING_DAYS`（定数: `30`）日後まで（`get_current_stats` 側の基準日当日と重複しないよう翌日から起算）。
  - 集計値: `confirmed_sales`、`reservation_count`、`guest_count` に加え、`get_current_stats(base_date)["kpi"]["cancel_rate_by_sales"]` を自動適用した `adjusted_sales` を算出します。
- **ロジックの意味・前提・店舗運営での使い道**:
  - 過去の実績キャンセル率を織り込んだ現実的な着地見込みを把握でき、向こう1か月の食材発注や人員配置の判断に役立ちます。

### 指標 3: 区分（`category`）別の将来予約見込み内訳（`category_forecast`）

- **計算ロジック**:
  - `ALLOWED_CATEGORIES`（`lunch` / `dinner` / `other`）ごとに、今後の有効予約における件数・見込み売上・売上構成比（`%`）を自動集計します。
- **ロジックの意味・前提・店舗運営での使い道**:
  - ランチ・ディナー・その他のどの区分に今後の予約が集中しているかを把握し、時間帯別の営業計画や集客施策に活かします。

---

## 3. インターフェース仕様（戻り値のキー名・型）

`get_future_forecast(base_date=None) -> dict` は JSON 互換の標準型で返します。

```python
{
    "base_date": "2026-12-23",              # str: 基準日（YYYY-MM-DD、JST基準）
    "source_has_current_data": True,        # bool: get_current_stats の has_data を反映
    "applied_cancel_rate_by_sales": 0.0,  # float: get_current_stats["kpi"] から自動取得した値
    "baseline_daily_sales": 0.0,            # float: monthly_trend[:-1] 等から自動算出した日次基準
    "upcoming_summary": {
        "days": 30,                         # int: FORECAST_UPCOMING_DAYS
        "confirmed_sales": 0,               # int: 今後の確定見込み売上（円）
        "adjusted_sales": 0,                # int: 過去キャンセル率を自動加味した着地見込み（円）
        "reservation_count": 0,             # int: 有効予約件数
        "guest_count": 0,                   # int: 見込み合計人数
    },
    "monthly_forecast": [                   # list[dict]: 翌12か月分（昇順・必ず12要素）
        {
            "month": "2027-01",             # str: 対象月（YYYY-MM）
            "confirmed_sales": 0,           # int: 該当月の既存有効予約合計（円）
            "predicted_sales": 0,           # int: 予測売上（円）
            "adjusted_predicted_sales": 0,  # int: キャンセル率加味後の予測売上（円）
            "reservation_count": 0,         # int: 該当月の既存有効予約件数
        },
    ],
    "category_forecast": [                  # list[dict]: 区分別の将来予約見込み
        {
            "category": "lunch",            # str: 区分コード
            "label": "ランチ",              # str: 表示名（CATEGORY_LABELS）
            "confirmed_sales": 0,           # int: 確定見込み売上（円）
            "reservation_count": 0,         # int: 予約件数
            "sales_ratio": 0.0,             # float: 売上構成比（%、小数第1位まで）
        },
    ],
}
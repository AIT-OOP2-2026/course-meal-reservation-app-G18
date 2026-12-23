# 現在分析設計書
---

## 1. 基本情報

- **担当区分**: 現在分析
- **担当者**: `@yuukikozakai3026-ctrl`
- **作業予定ブランチ名**: `feat/analytics-current-stats`

---

## 2. 共通契約・前提条件

### 2.1 ファイル配置と関数
- **配置先**: `services/stats.py`
- **公開関数名**: `get_current_stats(base_date=None) -> dict`
  - `base_date`: 集計の基準日（`datetime.date` / `datetime.datetime` / `None`）。
  - `None` の場合は、実行マシンのタイムゾーン（UTC の GitHub Actions 等）に依存しないよう、標準ライブラリの `zoneinfo.ZoneInfo("Asia/Tokyo")` を用いて日本時間（JST）の現在日（`datetime.now(JST).date()`）を基準日とする。
  - テストや過去時点の再現確認では、原則として `base_date` を指定する。
- **使用データ**: `Course`, `Reservation`

### 2.2 対象範囲と「売上」の定義・役割分担
- **集計の上限**: **`reserved_at < base_date + 1日 00:00:00`（基準日までの累積・半開区間）** を上限とし、未来の予約を含めない。
- **予約状況（`status`）の扱い**:
  - 有効予約の条件は `status != STATUS_CANCELLED`（`STATUS_RESERVED` と `STATUS_VISITED` を合算）とする（[docs/db_reservation.md](db_reservation.md) に準拠）。
  - 過去日に `reserved` のまま残っている予約や当日の来店前予約も含まれるため、「売上」は **確定実績（`visited` のみ）ではなく、キャンセル除外の見込み売上** として扱う。
  - キャンセル率・キャンセル機会損失額の算出には `status == STATUS_CANCELLED` の予約も必要となるため、**DB 取得時は `STATUS_CANCELLED` を除外せず取得し、Python 側で有効（`status != STATUS_CANCELLED`）／キャンセル（`status == STATUS_CANCELLED`）に分けて集計する**。
- **期間切替に対する集計方針**:
  - `get_current_stats(base_date=None)` の引数契約を維持し、**KPI（`kpi`）・コース別ランキング（`course_ranking`）・コース区分比（`category_breakdown`）は「全期間累積（基準日まで）」固定**とする（ただし KPI の前月比のみ、当月と前月同日までの売上を比較する）。
  - **モックの「1ヶ月分」タブ連動用**として、当月（`base_date` の属する月の 1 日〜`base_date`）を対象とする **`monthly_kpi`** と **`daily_trend`** をあわせて返す。
  - モックの期間切替（全期間／年／1ヶ月分）は次のように対応する（全期間：`kpi`＋`monthly_trend` 全体、年：`kpi`＋`monthly_trend` の直近 12 ヶ月を表示側でスライス、1ヶ月分：`monthly_kpi`＋`daily_trend`）。
- **未来予測側（`get_future_forecast` 等）へ切り分ける項目（本 PR では対象外）**:
  - KPI「今後の確定見込み売上・キャンセル加味着地」（※加味する過去キャンセル率は本機能の `kpi` の値を参照する前提）
  - 時系列グラフの未来区間（緑：予約済み／オレンジ：予測）
  - 最下段 2 カラム「直近の予約一覧（今日〜3日以内）」および「アレルギー確認アラート」

### 2.3 定数
- **既存定数（コード内で実際に利用する定数のみ import し、`ruff` 警告を防ぐ）**:
  - `models/reservation.py`: `STATUS_CANCELLED`
  - `models/course.py`: `ALLOWED_CATEGORIES`, `CATEGORY_LABELS`
- **新規追加定数（`services/stats.py` 内に定義）**:

| 定数名 | 値 | 用途 |
| --- | --- | --- |
| `JST` | `ZoneInfo("Asia/Tokyo")` | 実行環境（UTC 等）に依存せず日本時間の基準日を求めるため |
| `RATE_DECIMAL_PLACES` | `1` | 前月比・キャンセル率・売上構成比（％）の丸め小数点以下桁数 |

> ※以前定義していた `RECENT_MONTHS = 12` は `services/stats.py` 内で未使用となるため削除し、画面モックの「年」タブ（直近 12 ヶ月表示）では表示側で `monthly_trend[-12:]` をスライスして利用する方針とする。

---

## 3. 集計仕様・ロジック

### 3.0 DB 取得・共通集計方針（N+1 回避）
- 基準日までの予約を **1 クエリ** で取得する。Peewee で `Course` の列を参照する際の N+1 クエリを防ぐため、`docs/db_reservation.md` と同様に **`Course` を明示して select・join する**。
  ```python
  reservations = (
      Reservation
      .select(Reservation, Course)
      .join(Course)
      .where(Reservation.reserved_at < upper_bound)
  )
  ```
  - `upper_bound` は `datetime.combine(base_date + timedelta(days=1), time.min)` とする。
- `STATUS_CANCELLED` は SQL の `where` では除外せず一括取得し、Python 側で1回のループ内で有効／キャンセルに振り分けながら、以下の **KPI・時系列推移・コース別／区分別** の辞書へ合算する（SQLite の `fn.STRFTIME` 非依存、かつ `fn.SUM` 未使用のため `None` は発生しない）。

### 3.1 KPI サマリー（`kpi`）
- **対象範囲**:
  - 累積指標：基準日までの全期間（`reserved_at < upper_bound`）
  - 前月比比較用：当月（当月 1 日〜`base_date` 末）および前月同日期間（前月 1 日〜前月同日の翌日未満。前月に同日がない場合は前月末日まででクリップ）
- **算出項目**:
  - `total_sales`（円）: 全期間累積の有効売上合計（`status != STATUS_CANCELLED` の `Course.price_per_person * Reservation.party_size` 合計）
  - `current_month_sales`（円）: 当月（1日〜`base_date`）の有効売上合計
  - `prev_month_same_period_sales`（円）: 前月同日期間の有効売上合計
  - `month_over_month_rate`（%）: 前月比 `round((current_month_sales - prev_month_same_period_sales) / prev_month_same_period_sales * 100, RATE_DECIMAL_PLACES)`（前月同日売上が `0` 円のときは `None`）
  - `avg_spend_per_visitor`（円）: 平均客単価 `round(total_sales / 有効来客人数合計)`（整数丸め、分母 `0` 以下のときは `0`）
  - `cancelled_count`（件）: `status == STATUS_CANCELLED` の予約件数
  - `cancel_rate_by_count`（%）: 件数ベースキャンセル率 `round(cancelled_count / 全予約件数 * 100, RATE_DECIMAL_PLACES)`（全予約 `0` 件時は `0.0`）
  - `cancelled_loss_sales`（円）: キャンセル機会損失額（`status == STATUS_CANCELLED` の `Course.price_per_person * Reservation.party_size` 合計）
  - `cancel_rate_by_sales`（%）: 金額ベースキャンセル率 `round(cancelled_loss_sales / (total_sales + cancelled_loss_sales) * 100, RATE_DECIMAL_PLACES)`（合計金額 `0` 円時は `0.0`）
- **このロジックの意味と店舗での使い道**:
  - **実績売上・前月比**: 当月の途中時点（例：17 日時点）で前月全体と比較すると常に大きくマイナスに見えるため、前月の同じ経過日数時点と比較する（前月同日比）ことで、月の途中でも売上の勢いが好調か不調かを正しく判断でき、後半の集客施策を検討できます。
  - **平均客単価**: 売上変動の原因を「来客数が減ったのか」「1人あたり単価が下がったのか」に切り分けるために算出します。単価低下が原因なら高単価コースの訴求やコース構成の見直しなど、的確な打ち手を選べます。
  - **キャンセル率（件数％・金額％）・機会損失額**: 有効売上だけを見ていると予約取りこぼしに気づけません。件数だけでなく金額ベースでも損失規模を把握することで、前日リマインド連絡の強化や予約規定見直しの判断材料になります。また、未来予測側で「キャンセル加味着地」を計算する際の過去キャンセル率としてもそのまま参照できます。
- **「1ヶ月分」タブ連動用 `monthly_kpi`**:
  - モックで「1ヶ月分」タブを選択した際に KPI カード 4 枚も当月分の値へ切り替えられるよう、**当月（1 日〜`base_date`）のみを対象**として `kpi` と同じキー構成（`total_sales` は当月有効売上、`current_month_sales` / `prev_month_same_period_sales` / `month_over_month_rate`、`avg_spend_per_visitor`、`cancelled_count`、`cancel_rate_by_count`、`cancelled_loss_sales`、`cancel_rate_by_sales`）を `monthly_kpi` として返す。
  - DB 取得は 3.0 の 1 クエリのまま Python 側のループ内で同時集計し、`daily_trend` の対象期間（当月 1 日〜`base_date`）と一致させることで「1ヶ月分」タブ内の数値に矛盾が起きないようにする。

### 3.2 時系列推移（`monthly_trend` ＋ `daily_trend`）

#### (1) 月別推移（`monthly_trend`：全期間・年タブ用）
- **対象範囲**: **最古の有効予約月** から **`base_date` の月** までの連続したすべての月。
  - 予約が 0 件の月が途中にあっても省略せず、**`sales=0, visitors=0`** で 0 埋めする（グラフ横軸を欠落なく描画するため）。
  - 対象データが 0 件（`has_data=False`）の場合は空リスト `[]` を返す。
  - 「年」タブ表示時は、表示側で `monthly_trend[-12:]` をスライスして利用する。
- **1 ヶ月ごとの算出項目**:
  - `month`: 対象年月（`str`、`"YYYY-MM"` 形式）
  - `sales`: その月の見込み売上合計（`int`、円：`Course.price_per_person * Reservation.party_size` 合計）
  - `visitors`: その月の合計来客人数（`int`、人：`Reservation.party_size` 合計）
- **当月（`base_date` の月）の途中集計に関する注意点**:
  - 例：`base_date = 2026-12-17` のとき、`2026-12` は 1 日〜17 日（17 日分）だけの途中データになります。
  - 未来予測側（`get_future_forecast`）とグラフで接続する際は、本関数を `reserved_at < base_date + 1日 00:00:00`（基準日までの実績）、未来予測側を `reserved_at >= base_date + 1日 00:00:00`（基準日翌日から月末までの予約・予測）として境界を揃えることで、二重計上や不自然な段差を防ぎます。
- **このロジックの意味と店舗での使い道**:
  - 売上金額と来客数の推移を月単位で連続表示することで、季節変動（繁忙期・閑散期）や中長期的な増減傾向を把握し、未来予測グラフと自然につなげて経営判断に活かせます。

#### (2) 日別推移（`daily_trend`：1ヶ月分タブ用）
- **対象範囲**: `base_date` の属する月の **1 日（`base_date.replace(day=1)`）から `base_date` まで** の連続した各日。
  - 予約が 0 件の日があっても省略せず、**`sales=0, visitors=0`** で 0 埋めする（`has_data=False` の場合でも当月 1 日〜`base_date` 分の 0 埋めリストを返す）。
- **1 日ごとの算出項目**:
  - `date`: 対象日（`str`、`"YYYY-MM-DD"` 形式）
  - `sales`: その日の見込み売上合計（`int`、円）
  - `visitors`: その日の合計来客人数（`int`、人）
- **このロジックの意味と店舗での使い道**:
  - 最新モックの「1ヶ月分」タブ（当月ベースの表示）と合わせ、未来予測側（`base_date + 1日`〜月末）とそのまま二重計上なく接続できるよう当月 1 日〜`base_date` を対象とします（月初 1 日時点では 1 件のみの配列となるため、表示側は単一点でも問題なく描画する前提）。データ側を日別で保持することで、表示側はそのままでも 5 日刻み集約でも柔軟に描画でき、店舗スタッフは曜日による波や当月の増減を見て仕込み量・シフト調整の判断に使えます。

### 3.3 コース別・区分別（`course_ranking` ＋ `category_breakdown`）

#### (1) コース別 売上・予約数ランキング（`course_ranking`）
- **対象範囲**: 基準日までの全予約（`reserved_at < upper_bound`）。コースごとに有効予約とキャンセル予約を集計する。
- **算出項目**:
  - `course_id`: コース ID（`int`）
  - `name`: コース名（`str`）
  - `category`: 区分コード（`str`）
  - `sales`: 有効売上合計（`int`、円）
  - `reservation_count`: 有効予約件数（`int`、件）
  - `guest_count`: 有効合計来客人数（`int`、人）
  - `cancel_rate_by_count`: そのコースの件数ベースキャンセル率（`float`、%：分母 `0` 件時は `0.0`）
- **並び順**: `sales` の降順 → 同額の場合は `reservation_count` の降順 → `course_id` の昇順。
- **このロジックの意味と店舗での使い道**:
  - 「売上金額が大きい看板コース」と「単価は控えめでも予約件数が多い集客コース」の実績を比較でき、あわせてキャンセル率を見ることで特定コースでのキャンセル多発にも気づけます。メニュー構成の見直し、仕込みの重点配分、おすすめ案内の優先度決定に役立ちます。

#### (2) コース区分比（`category_breakdown`）
- **対象範囲**: 基準日までの有効予約（`reserved_at < upper_bound` かつ `status != STATUS_CANCELLED`）。
- **集計単位**: `models/course.py` の `ALLOWED_CATEGORIES`（ランチ／ディナー／その他）の 3 区分すべてを必ず出力する（予約が 0 件の区分も欠落させない）。表示名は `CATEGORY_LABELS[category]` から取得する。
- **算出項目**:
  - `category`: 区分コード（`str`）
  - `label`: 区分表示名（`str`）
  - `sales`: 有効売上合計（`int`、円）
  - `reservation_count`: 有効予約件数（`int`、件）
  - `guest_count`: 有効合計来客人数（`int`、人）
  - `sales_ratio`: 売上構成比（`float`、%：`round(区分売上 / 既知区分全体の有効売上合計 * 100, RATE_DECIMAL_PLACES)`）
- **このロジックの意味と店舗での使い道**:
  - コース料理店ではランチとディナーで単価・客層・滞在時間が大きく異なります。どの区分が売上の何割を支えているかを把握することで、人員シフトの配分や、弱い時間帯（例：ランチの集客強化など）の判断に役立ちます。

---

## 4. インターフェース仕様（`get_current_stats` の戻り値）

```python
{
    "base_date": "2026-12-17",           # str (YYYY-MM-DD) 集計の基準日
    "has_data": True,                    # bool (基準日までに有効予約が1件以上あれば True)
    "kpi": {
        "total_sales": 95000000,         # int (円) 全期間累積の見込み売上
        "current_month_sales": 5100000,  # int (円) 当月（1日〜base_date）の見込み売上
        "prev_month_same_period_sales": 4800000,  # int (円) 前月同日までの見込み売上
        "month_over_month_rate": 6.3,    # float | None (%) 前月比（前月同日売上が0円のときは None）
        "avg_spend_per_visitor": 8500,   # int (円) 平均客単価
        "cancelled_count": 12,           # int (件) キャンセル件数
        "cancel_rate_by_count": 3.4,     # float (%) キャンセル率（件数ベース）
        "cancelled_loss_sales": 320000,  # int (円) キャンセル機会損失額
        "cancel_rate_by_sales": 0.3,     # float (%) キャンセル率（金額ベース）
    },
    "monthly_kpi": {                     # dict 「1ヶ月分」タブ用（当月1日〜base_date）
        "total_sales": 5100000,          # int (円) 当月の見込み売上
        "current_month_sales": 5100000,  # int (円) 当月（1日〜base_date）の見込み売上
        "prev_month_same_period_sales": 4800000,  # int (円) 前月同日までの見込み売上
        "month_over_month_rate": 6.3,    # float | None (%) 前月比（前月同日売上が0円のときは None）
        "avg_spend_per_visitor": 8100,   # int (円) 当月の平均客単価
        "cancelled_count": 3,            # int (件) 当月のキャンセル件数
        "cancel_rate_by_count": 4.2,     # float (%) 当月のキャンセル率（件数ベース）
        "cancelled_loss_sales": 92000,   # int (円) 当月のキャンセル機会損失額
        "cancel_rate_by_sales": 1.8,     # float (%) 当月のキャンセル率（金額ベース）
    },
    "monthly_trend": [                   # list[dict] 最古月〜base_dateの月まで昇順・0埋め
        {
            "month": "2025-10",          # str (YYYY-MM)
            "sales": 8800000,            # int (円) 見込み売上
            "visitors": 1020,            # int (人) 来客人数
        },
        {
            "month": "2025-11",
            "sales": 9100000,
            "visitors": 1080,
        },
        # ... base_date の月まで続く（年タブは末尾12件を表示側でスライス）
    ],
    "daily_trend": [                     # list[dict] 当月1日〜base_date まで昇順・0埋め
        {
            "date": "2026-12-01",        # str (YYYY-MM-DD)
            "sales": 280000,             # int (円) 見込み売上
            "visitors": 34,              # int (人) 来客人数
        },
        # ... base_date (2026-12-17) まで続く
    ],
    "course_ranking": [                  # list[dict] 売上降順
        {
            "course_id": 1,              # int コースID
            "name": "季節の特選コース",   # str コース名
            "category": "dinner",        # str 区分コード
            "sales": 42000000,           # int (円) 有効売上
            "reservation_count": 1800,   # int (件) 有効予約件数
            "guest_count": 4800,         # int (人) 有効合計来客人数
            "cancel_rate_by_count": 2.8, # float (%) コース別キャンセル率（件数ベース）
        },
    ],
    "category_breakdown": [              # list[dict] ALLOWED_CATEGORIES の全3区分を必ず含む
        {
            "category": "lunch",         # str 区分コード
            "label": "ランチ",           # str (CATEGORY_LABELS から取得)
            "sales": 22000000,           # int (円) 有効売上
            "reservation_count": 1400,   # int (件) 有効予約件数
            "guest_count": 3600,         # int (人) 有効合計来客人数
            "sales_ratio": 23.2,         # float (%) 売上構成比
        },
        # ... dinner, other の順
    ],
}
```

### 0 件時の戻り値
```python
{
    "base_date": "2026-12-17",
    "has_data": False,
    "kpi": {
        "total_sales": 0,
        "current_month_sales": 0,
        "prev_month_same_period_sales": 0,
        "month_over_month_rate": None,
        "avg_spend_per_visitor": 0,
        "cancelled_count": 0,
        "cancel_rate_by_count": 0.0,
        "cancelled_loss_sales": 0,
        "cancel_rate_by_sales": 0.0,
    },
    "monthly_kpi": {
        "total_sales": 0,
        "current_month_sales": 0,
        "prev_month_same_period_sales": 0,
        "month_over_month_rate": None,
        "avg_spend_per_visitor": 0,
        "cancelled_count": 0,
        "cancel_rate_by_count": 0.0,
        "cancelled_loss_sales": 0,
        "cancel_rate_by_sales": 0.0,
    },
    "monthly_trend": [],
    "daily_trend": [
        # ... 当月 1 日〜base_date までを sales=0, visitors=0 で昇順に 0 埋め
    ],
    "course_ranking": [],
    "category_breakdown": [
        {"category": "lunch", "label": "ランチ", "sales": 0, "reservation_count": 0, "guest_count": 0, "sales_ratio": 0.0},
        {"category": "dinner", "label": "ディナー", "sales": 0, "reservation_count": 0, "guest_count": 0, "sales_ratio": 0.0},
        {"category": "other", "label": "その他", "sales": 0, "reservation_count": 0, "guest_count": 0, "sales_ratio": 0.0},
    ],
}
```

---

## 5. データ 0 件・異常値・境界値への対応

1. **予約データが 0 件のとき**:
   - `has_data=False` を返し、上記「0 件時の戻り値」の構造で全キーを安全に返す（有効予約が 0 件でキャンセル予約のみ存在する場合も、`has_data=False` としつつ `kpi` のキャンセル件数・損失額・キャンセル率や `course_ranking` の該当コースのキャンセル率は正しく集計する）。
   - `fn.SUM` を使用せず Python 側で `0` 初期化して加算する方式のため、`None` は発生しない。
2. **ゼロ除算（0 除算）・丸め誤差・未知区分の扱い**:
   - **前月比（`month_over_month_rate`）**: 前月同日売上が `0` 円のときは `0.0%` とすると「変動なし」と誤解されるため **`None`** を返す（表示側で `"--"` 等と表示すること）。
   - **平均客単価（`avg_spend_per_visitor`）**: `kpi` / `monthly_kpi` とも、有効来客人数が `0` 人以下のときは `0` を返す。
   - **キャンセル率**:
     - 件数ベース（`kpi` / `monthly_kpi` / `course_ranking` とも）：分母の全予約件数が `0` 件のときは `0.0` を返す。
     - 金額ベース（`kpi` / `monthly_kpi`）：分母の `有効売上合計 + キャンセル機会損失額` が `0` 円のときは `0.0` を返す。
   - **区分構成比（`sales_ratio`）の丸め誤差**: `RATE_DECIMAL_PLACES = 1` で各区分を個別に四捨五入するため、3 区分の合計が `99.9%` や `100.1%` になる場合がある。本設計では個別丸め値をそのまま返し、100% への強制補正は行わない。
   - **未知の `Course.category` 混入時**: 区分別集計の受け皿は `ALLOWED_CATEGORIES` のみで初期化し、未知の区分は集計対象から除外する。構成比の分母も既知区分の有効売上合計のみとし、分母が `0` 円のときは `0.0` を返す。
3. **日付境界と `base_date` の正規化**:
   - `base_date` に `datetime` が渡された場合は `.date()` に変換して扱う。
   - 上限条件は `reserved_at < base_date + 1日 00:00:00` の半開区間で比較し、秒・マイクロ秒の取りこぼしを防ぐ。
   - 前月同日期間の終端を算出する際は、月ごとの日数差（例：`2026-03-31` の前月は `2026-02-28`）で例外にならないよう、`min(base_date.day, 前月の最終日)` でクリップする。
4. **単価改定の影響（前提の明記）**:
   - [docs/db_reservation.md](db_reservation.md) の通り、`Reservation` には予約時点の単価スナップショット列がないため、売上は現在の `Course.price_per_person` で計算される。

---

## 6. 変更・追加するファイル

| ファイルパス | 操作 | 変更内容 |
| --- | --- | --- |
| `docs/analytics_current.md` | 新規作成 | 本設計書（KPI・月別/日別推移・コース別/区分別の現在分析設計） |
| `services/stats.py` | 編集（実装時） | `JST`, `RATE_DECIMAL_PLACES` および `get_current_stats(base_date=None)` の実装 |
| `tests/test_stats_current.py` | 新規作成（実装時） | 0 件、キャンセルのみ、月末／うるう年境界、ゼロ除算、未知区分、KPI・月別/日別推移・コース別/区分別の単体テスト |
| `app.py` | 影響確認（最小限） | `/` ルートから `get_current_stats()` を呼び出して `templates/index.html` へ渡す接続（土台 PR で未接続の場合のみ事前合意の上で最小限追記） |
| `models/*.py` / `requirements.txt` | 変更なし | 既存モデルと標準ライブラリ・`peewee` のみ使用 |

---

## 7. 今回のスコープ外（今後の拡張アイデアメモ）

`docs/template/analytics_template.md` に従い、今回の実装対象外だが今後の拡張候補として記録しておくアイデアです。

- **リピーター分析**: リピーター比率・リピーター売上構成比の算出
- **原価及び利益データ**: コースごとの原価情報を追加し、売上ではなく利益ベースでの分析を行う

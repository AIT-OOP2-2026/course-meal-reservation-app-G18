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

### 2.2 対象範囲と「売上」の定義
- **集計の上限**: **`reserved_at < base_date + 1日 00:00:00`（基準日までの累積・半開区間）** を上限とし、未来の予約を含めない。
- **予約状況（`status`）の扱い**:
  - 有効予約の条件は `status != STATUS_CANCELLED`（`STATUS_RESERVED` と `STATUS_VISITED` を合算）とする（[docs/db_reservation.md](db_reservation.md) に準拠）。
  - 過去日に `reserved` のまま残っている予約や当日の来店前予約も含まれるため、「売上」は **確定実績（`visited` のみ）ではなく、キャンセル除外の見込み売上** として扱う。

### 2.3 定数
- **既存定数（利用する定数のみ import）**:
  - `models/reservation.py`: `STATUS_CANCELLED`
- **新規追加定数（`services/stats.py` 内に定義）**:

| 定数名 | 値 | 用途 |
| --- | --- | --- |
| `JST` | `ZoneInfo("Asia/Tokyo")` | 実行環境（UTC 等）に依存せず日本時間の基準日を求めるため |
| `RECENT_MONTHS` | `12` | 画面モックの「年」タブ表示等で直近 12 ヶ月分を参照するための基準月数 |

---

## 3. 集計仕様・ロジック（`monthly_trend`）

- **対象範囲**: **最古の有効予約月** から **`base_date` の月** までの連続したすべての月。
  - 予約が 0 件の月が途中にあっても省略せず、**`sales=0, visitors=0`** で 0 埋めする（グラフ横軸を欠落なく描画するため）。
  - 対象データが 0 件（`has_data=False`）の場合は空リスト `[]` を返す。
- **1 ヶ月ごとの算出項目**:
  - `month`: 対象年月（`str`、`"YYYY-MM"` 形式）
  - `sales`: その月の見込み売上合計（`int`、円：`SUM(Course.price_per_person * Reservation.party_size)`）
  - `visitors`: その月の合計来客人数（`int`、人：`SUM(Reservation.party_size)`）
- **DB 取得・集計手順**:
  - 基準日までの有効予約を `Reservation.join(Course)` で一括取得し、Python 側で `(reserved_at.year, reserved_at.month)` をキーとした辞書へ合算する（SQLite の `fn.STRFTIME` 非依存、かつ月ごとの N+1 クエリを回避）。
  - 最古の予約月から `base_date` の月まで 1 ヶ月ずつ昇順に走査し、予約がない月は `0` 値で埋めてリストを生成する。
- **このロジックの意味と店舗での使い道**:
  - 店舗の売上金額と来客数の推移を月単位で連続表示することで、季節変動（繁忙期・閑散期）や中長期的な増減傾向を把握し、未来予測グラフと自然につなげて経営判断に活かせる。

---

## 4. インターフェース仕様（`get_current_stats` の戻り値）

```python
{
    "base_date": "2026-12-17",   # str (YYYY-MM-DD) 集計の基準日
    "has_data": True,            # bool (基準日までに有効予約が1件以上あれば True)
    "monthly_trend": [           # list[dict] 最古月〜base_dateの月まで昇順・0埋め
        {
            "month": "2025-10",  # str (YYYY-MM)
            "sales": 8800000,    # int (円) 見込み売上
            "visitors": 1020,    # int (人) 来客人数
        },
        {
            "month": "2025-11",
            "sales": 9100000,
            "visitors": 1080,
        },
        # ... base_date の月まで続く
    ],
}
```

### 0 件時の戻り値
```python
{
    "base_date": "2026-12-17",
    "has_data": False,
    "monthly_trend": [],
}
```

---

## 5. データ 0 件・異常値・境界値への対応

1. **予約データが 0 件のとき**:
   - `has_data=False`, `monthly_trend=[]` を返す。
   - Python 側での辞書合算のため `fn.SUM` の `None` 混入リスクは低いが、加算時は整数（`int`）で扱う。
2. **ゼロ除算（0 除算）への対応**:
   - 本設計の算出項目（`sales`・`visitors`）は合計値のみで構成され割り算を使用しないため、**現在の仕様ではゼロ除算は発生しない**。
   - 将来的に平均値や比率（例：客単価 `sales / visitors`、前月比など）を追加する場合は、分母が `0` 以下のときは割り算を行わず `0`（または `0.0`）を返すガード処理を必ず入れる。
3. **日付境界と `base_date` の正規化**:
   - `base_date` に `datetime` が渡された場合は `.date()` に変換して扱う。
   - 上限条件は `reserved_at < base_date + 1日 00:00:00` の半開区間で比較し、秒・マイクロ秒の取りこぼしを防ぐ。
4. **単価改定の影響（前提の明記）**:
   - [docs/db_reservation.md](db_reservation.md) の通り、`Reservation` には予約時点の単価スナップショット列がないため、売上は現在の `Course.price_per_person` で計算される。

---

## 6. 変更・追加するファイル

| ファイルパス | 操作 | 変更内容 |
| --- | --- | --- |
| `docs/analytics_current_monthly.md` | 更新 | 月別売上・来客実績のみに絞った設計書 |
| `services/stats.py` | 編集（実装時） | `JST`, `RECENT_MONTHS` および `get_current_stats(base_date=None)` の実装 |
| `models/*.py` / `requirements.txt` | 変更なし | 既存モデルと標準ライブラリ・`peewee` のみ使用 |

---

## 7. 今回のスコープ外（今後の拡張アイデアメモ）

`docs/template/analytics_template.md` に従い、今回の実装対象外だが今後の拡張候補として記録しておくアイデアです。

- **リピーター分析**: リピーター比率・リピーター売上構成比の算出
- **原価及び利益データ**: コースごとの原価情報を追加し、売上ではなく利益ベースでの分析を行う

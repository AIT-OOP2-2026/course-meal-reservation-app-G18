from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from models import MODELS, Course, Customer, Reservation, db
from models.course import (
    CATEGORY_DINNER,
    CATEGORY_LABELS,
    CATEGORY_LUNCH,
    CATEGORY_OTHER,
)
from models.reservation import STATUS_CANCELLED, STATUS_RESERVED, STATUS_VISITED
from services.stats import get_current_stats


class TestGetCurrentStats(unittest.TestCase):
    """一時SQLite DBを使ってget_current_statsの集計と境界値を検証するテストクラス。

    検証範囲:
        - 予約0件時およびキャンセルのみ存在時の安全な戻り値
        - 境界時刻、前月同日クリップ、年またぎ、うるう年
        - 未知区分混入や料金0円コース時のゼロ除算防止
    """

    @classmethod
    def setUpClass(cls) -> None:
        """テストクラス全体で使う一時SQLite DBを初期化するメソッド。

        Args:
            cls (type[TestGetCurrentStats]): テストクラス自身。
        """
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._original_db_path = db.database
        if not db.is_closed():
            db.close()
        test_db_path = str(Path(cls._tmp_dir.name) / "stats_current_test.db")
        db.init(test_db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        """一時SQLite DBを片付けて元のDB設定へ戻すメソッド。

        Args:
            cls (type[TestGetCurrentStats]): テストクラス自身。
        """
        if not db.is_closed():
            db.close()
        db.init(cls._original_db_path)
        cls._tmp_dir.cleanup()

    def setUp(self) -> None:
        """各テスト実行前にテーブルを作り直しテスト顧客を作成するメソッド。"""
        db.connect(reuse_if_open=True)
        db.drop_tables(list(reversed(MODELS)), safe=True)
        db.create_tables(MODELS)
        self.customer = Customer.create(name="テスト顧客", phone_number="090-1111-2222")

    def tearDown(self) -> None:
        """各テスト終了後にDB接続を閉じるメソッド。"""
        if not db.is_closed():
            db.close()

    def test_empty_database(self) -> None:
        """予約0件時に例外を出さず全キーの空／0値を返すことを検証するテスト。

        検証項目:
            - has_dataがFalseであること
            - kpi、monthly_kpiの各数値が0またはNoneであること
            - monthly_trendが空リストでdaily_trendが当月0埋めであること
            - category_breakdownに全3区分が含まれること
        """
        base = date(2026, 12, 5)
        result = get_current_stats(base)

        self.assertEqual(result["base_date"], "2026-12-05")
        self.assertFalse(result["has_data"])

        for key in ("kpi", "monthly_kpi"):
            self.assertEqual(result[key]["total_sales"], 0)
            self.assertEqual(result[key]["current_month_sales"], 0)
            self.assertEqual(result[key]["prev_month_same_period_sales"], 0)
            self.assertIsNone(result[key]["month_over_month_rate"])
            self.assertEqual(result[key]["avg_spend_per_visitor"], 0)
            self.assertEqual(result[key]["cancelled_count"], 0)
            self.assertEqual(result[key]["cancel_rate_by_count"], 0.0)
            self.assertEqual(result[key]["cancelled_loss_sales"], 0)
            self.assertEqual(result[key]["cancel_rate_by_sales"], 0.0)

        self.assertEqual(result["monthly_trend"], [])
        self.assertEqual(len(result["daily_trend"]), 5)
        self.assertEqual(result["daily_trend"][0]["date"], "2026-12-01")
        self.assertEqual(result["daily_trend"][-1]["date"], "2026-12-05")
        self.assertTrue(
            all(d["sales"] == 0 and d["visitors"] == 0 for d in result["daily_trend"])
        )
        self.assertEqual(result["course_ranking"], [])
        self.assertEqual(len(result["category_breakdown"]), 3)
        self.assertEqual(
            [c["category"] for c in result["category_breakdown"]],
            [CATEGORY_LUNCH, CATEGORY_DINNER, CATEGORY_OTHER],
        )
        self.assertEqual(
            [c["label"] for c in result["category_breakdown"]],
            [
                CATEGORY_LABELS[CATEGORY_LUNCH],
                CATEGORY_LABELS[CATEGORY_DINNER],
                CATEGORY_LABELS[CATEGORY_OTHER],
            ],
        )

    def test_cancelled_only_reservations(self) -> None:
        """キャンセルのみ存在する場合の集計結果を検証するテスト。

        検証項目:
            - has_dataがFalseかつmonthly_trendが空リストであること
            - キャンセル件数、損失額、キャンセル率がkpi/monthly_kpi/course_rankingに反映されること
        """
        course = Course.create(
            name="特選コース", category=CATEGORY_DINNER, price_per_person=10000
        )
        Reservation.create(
            customer=self.customer,
            course=course,
            reserved_at=datetime(2026, 12, 10, 18, 0),
            party_size=2,
            status=STATUS_CANCELLED,
        )

        result = get_current_stats(date(2026, 12, 17))
        self.assertFalse(result["has_data"])
        self.assertEqual(result["monthly_trend"], [])
        self.assertEqual(result["kpi"]["cancelled_count"], 1)
        self.assertEqual(result["kpi"]["cancel_rate_by_count"], 100.0)
        self.assertEqual(result["kpi"]["cancelled_loss_sales"], 20000)
        self.assertEqual(result["kpi"]["cancel_rate_by_sales"], 100.0)
        self.assertEqual(result["monthly_kpi"]["cancelled_count"], 1)
        self.assertEqual(result["course_ranking"][0]["sales"], 0)
        self.assertEqual(result["course_ranking"][0]["cancel_rate_by_count"], 100.0)

    def test_full_aggregation_boundaries_and_ranking(self) -> None:
        """KPI、月別/日別0埋め、境界時刻、ランキング、区分比を総合検証するテスト。

        検証項目:
            - datetime引数渡し時のdate正規化と翌日00:00:00未満の半開区間境界
            - 予約0件月の0埋めおよび当月1日〜基準日の日別0埋め
            - コース売上降順ランキングと予約0件コースの除外
            - 全3区分の売上金額と構成比
        """
        lunch = Course.create(
            name="ランチコース", category=CATEGORY_LUNCH, price_per_person=5000
        )
        dinner = Course.create(
            name="ディナーコース", category=CATEGORY_DINNER, price_per_person=10000
        )
        Course.create(
            name="予約なしコース", category=CATEGORY_OTHER, price_per_person=3000
        )

        # 2026-10 を 0 件月にして 0 埋めを検証するため最古月を 2026-09 にする
        Reservation.create(
            customer=self.customer,
            course=lunch,
            reserved_at=datetime(2026, 9, 10, 12, 0),
            party_size=2,
            status=STATUS_VISITED,
        )  # 10,000 円
        # 2026-11（前月同日期間: 11/1〜11/17）
        Reservation.create(
            customer=self.customer,
            course=dinner,
            reserved_at=datetime(2026, 11, 5, 19, 0),
            party_size=2,
            status=STATUS_VISITED,
        )  # 20,000 円
        # 2026-11-18（前月同日期間外なので prev_month_same_period_sales に入らない）
        Reservation.create(
            customer=self.customer,
            course=dinner,
            reserved_at=datetime(2026, 11, 18, 19, 0),
            party_size=1,
            status=STATUS_VISITED,
        )  # 10,000 円
        # 2026-12 当月（有効 2 件 + キャンセル 1 件）
        Reservation.create(
            customer=self.customer,
            course=dinner,
            reserved_at=datetime(2026, 12, 1, 18, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )  # 20,000 円
        Reservation.create(
            customer=self.customer,
            course=lunch,
            reserved_at=datetime(2026, 12, 17, 23, 59, 59),
            party_size=2,
            status=STATUS_VISITED,
        )  # 10,000 円（当日上限境界内）
        Reservation.create(
            customer=self.customer,
            course=lunch,
            reserved_at=datetime(2026, 12, 10, 12, 0),
            party_size=2,
            status=STATUS_CANCELLED,
        )  # 損失 10,000 円
        # 未来予約（含めてはいけない境界）
        Reservation.create(
            customer=self.customer,
            course=dinner,
            reserved_at=datetime(2026, 12, 18, 0, 0, 0),
            party_size=5,
            status=STATUS_RESERVED,
        )

        # datetime 型で渡して .date() 正規化も確認
        result = get_current_stats(datetime(2026, 12, 17, 15, 30))

        self.assertTrue(result["has_data"])
        self.assertEqual(result["base_date"], "2026-12-17")

        # kpi（全期間累積: 有効 70,000 円 / 9 人 / 5 件、キャンセル 1 件 / 10,000 円）
        kpi = result["kpi"]
        self.assertEqual(kpi["total_sales"], 70000)
        self.assertEqual(kpi["current_month_sales"], 30000)
        self.assertEqual(kpi["prev_month_same_period_sales"], 20000)
        self.assertEqual(kpi["month_over_month_rate"], 50.0)
        self.assertEqual(kpi["avg_spend_per_visitor"], 7778)
        self.assertEqual(kpi["cancelled_count"], 1)
        self.assertEqual(kpi["cancel_rate_by_count"], 16.7)
        self.assertEqual(kpi["cancelled_loss_sales"], 10000)
        self.assertEqual(kpi["cancel_rate_by_sales"], 12.5)

        # monthly_kpi（当月: 有効 30,000 円 / 4 人 / 2 件、キャンセル 1 件 / 10,000 円）
        mkpi = result["monthly_kpi"]
        self.assertEqual(mkpi["total_sales"], 30000)
        self.assertEqual(mkpi["current_month_sales"], 30000)
        self.assertEqual(mkpi["prev_month_same_period_sales"], 20000)
        self.assertEqual(mkpi["month_over_month_rate"], 50.0)
        self.assertEqual(mkpi["avg_spend_per_visitor"], 7500)
        self.assertEqual(mkpi["cancelled_count"], 1)
        self.assertEqual(mkpi["cancel_rate_by_count"], 33.3)
        self.assertEqual(mkpi["cancelled_loss_sales"], 10000)
        self.assertEqual(mkpi["cancel_rate_by_sales"], 25.0)

        # monthly_trend（2026-09〜2026-12、10 月は 0 埋め）
        self.assertEqual(
            result["monthly_trend"],
            [
                {"month": "2026-09", "sales": 10000, "visitors": 2},
                {"month": "2026-10", "sales": 0, "visitors": 0},
                {"month": "2026-11", "sales": 30000, "visitors": 3},
                {"month": "2026-12", "sales": 30000, "visitors": 4},
            ],
        )

        # daily_trend（2026-12-01〜2026-12-17 の 17 件）
        daily = result["daily_trend"]
        self.assertEqual(len(daily), 17)
        self.assertEqual(daily[0], {"date": "2026-12-01", "sales": 20000, "visitors": 2})
        self.assertEqual(daily[1], {"date": "2026-12-02", "sales": 0, "visitors": 0})
        self.assertEqual(daily[-1], {"date": "2026-12-17", "sales": 10000, "visitors": 2})

        # course_ranking（予約 0 件の「予約なしコース」は含まれない）
        ranking = result["course_ranking"]
        self.assertEqual(len(ranking), 2)
        self.assertEqual(ranking[0]["course_id"], dinner.id)
        self.assertEqual(ranking[0]["sales"], 50000)
        self.assertEqual(ranking[0]["reservation_count"], 3)
        self.assertEqual(ranking[0]["cancel_rate_by_count"], 0.0)
        self.assertEqual(ranking[1]["course_id"], lunch.id)
        self.assertEqual(ranking[1]["sales"], 20000)
        self.assertEqual(ranking[1]["cancel_rate_by_count"], 33.3)

        # category_breakdown
        categories = {item["category"]: item for item in result["category_breakdown"]}
        self.assertEqual(categories[CATEGORY_LUNCH]["sales"], 20000)
        self.assertEqual(categories[CATEGORY_LUNCH]["sales_ratio"], 28.6)
        self.assertEqual(categories[CATEGORY_DINNER]["sales"], 50000)
        self.assertEqual(categories[CATEGORY_DINNER]["sales_ratio"], 71.4)
        self.assertEqual(categories[CATEGORY_OTHER]["sales"], 0)
        self.assertEqual(categories[CATEGORY_OTHER]["sales_ratio"], 0.0)

    def test_prev_month_clip_and_year_boundary(self) -> None:
        """月末日差（うるう年、平年）と年またぎの前月同日クリップを検証するテスト。

        検証項目:
            - うるう年2024年3月31日の前月同日上限が2月29日になること
            - 2026年1月15日の前月同日が前年12月15日になること
            - 平年2026年3月31日の前月同日上限が2月28日になること
        """
        course = Course.create(
            name="標準コース", category=CATEGORY_DINNER, price_per_person=1000
        )
        # 2024-02-29（うるう年）
        Reservation.create(
            customer=self.customer,
            course=course,
            reserved_at=datetime(2024, 2, 29, 18, 0),
            party_size=2,
            status=STATUS_VISITED,
        )
        # 2025-12-15（年またぎの前月同日）
        Reservation.create(
            customer=self.customer,
            course=course,
            reserved_at=datetime(2025, 12, 15, 18, 0),
            party_size=3,
            status=STATUS_VISITED,
        )
        # 2026-02-28（平年）
        Reservation.create(
            customer=self.customer,
            course=course,
            reserved_at=datetime(2026, 2, 28, 18, 0),
            party_size=4,
            status=STATUS_VISITED,
        )

        leap_result = get_current_stats(date(2024, 3, 31))
        self.assertEqual(leap_result["kpi"]["prev_month_same_period_sales"], 2000)

        new_year_result = get_current_stats(date(2026, 1, 15))
        self.assertEqual(new_year_result["kpi"]["prev_month_same_period_sales"], 3000)

        non_leap_result = get_current_stats(date(2026, 3, 31))
        self.assertEqual(non_leap_result["kpi"]["prev_month_same_period_sales"], 4000)

    def test_first_day_of_month_and_unknown_category_and_zero_price(self) -> None:
        """月初1日、未知区分混入、料金0円コース時の挙動を検証するテスト。

        検証項目:
            - 月初1日指定時にdaily_trendが1件になること
            - 未知区分コースはdaily_trendの売上に含まれ、category_breakdownからは除外されること
            - 料金0円コースを含めてもゼロ除算が発生しないこと
        """
        unknown_course = Course.create(
            name="未知区分コース", category="brunch", price_per_person=5000
        )
        free_course = Course.create(
            name="試食コース", category=CATEGORY_OTHER, price_per_person=0
        )
        Reservation.create(
            customer=self.customer,
            course=unknown_course,
            reserved_at=datetime(2026, 5, 1, 11, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )
        Reservation.create(
            customer=self.customer,
            course=free_course,
            reserved_at=datetime(2026, 5, 1, 15, 0),
            party_size=1,
            status=STATUS_CANCELLED,
        )

        result = get_current_stats(date(2026, 5, 1))
        self.assertEqual(len(result["daily_trend"]), 1)
        self.assertEqual(result["daily_trend"][0]["sales"], 10000)
        # 未知区分は category_breakdown と構成比の分母から除外される
        self.assertEqual(
            sum(item["sales"] for item in result["category_breakdown"]), 0
        )
        self.assertEqual(
            sum(item["sales_ratio"] for item in result["category_breakdown"]), 0.0
        )

    def test_invalid_base_date_raises_type_error(self) -> None:
        """不正な型のbase_date指定時にTypeErrorを送出することを検証するテスト。

        Raises:
            TypeError: 文字列などdate / datetime / None以外を渡した場合。
        """
        with self.assertRaises(TypeError):
            get_current_stats("2026-12-17")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

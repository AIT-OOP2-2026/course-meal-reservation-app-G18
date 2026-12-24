"""未来予測ロジック（get_future_forecast）の単体・結合テスト。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from models import MODELS, Course, Customer, Reservation, db
from models.course import CATEGORY_DINNER, CATEGORY_LUNCH, CATEGORY_OTHER
from models.reservation import STATUS_CANCELLED, STATUS_RESERVED, STATUS_VISITED
from services import stats

SAMPLE_PHONE_OK = "090-0000-0001"
SAMPLE_PHONE_ALLERGY = "090-0000-0002"
SAMPLE_PHONE_BLANK_ALLERGY = "090-0000-0003"


class TestGetFutureForecast(unittest.TestCase):
    """一時 SQLite DB を使って get_future_forecast の集計と境界値を検証する。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._original_db_path = db.database
        if not db.is_closed():
            db.close()
        test_db_path = str(Path(cls._tmp_dir.name) / "stats_forecast_test.db")
        db.init(test_db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        if not db.is_closed():
            db.close()
        db.init(cls._original_db_path)
        cls._tmp_dir.cleanup()

    def setUp(self) -> None:
        db.connect(reuse_if_open=True)
        db.drop_tables(list(reversed(MODELS)), safe=True)
        db.create_tables(MODELS)

        self.customer_ok = Customer.create(
            name="佐藤花子", phone_number=SAMPLE_PHONE_OK, allergy=""
        )
        self.customer_allergy = Customer.create(
            name="山田太郎", phone_number=SAMPLE_PHONE_ALLERGY, allergy="えび・かに"
        )
        self.customer_blank_allergy = Customer.create(
            name="鈴木一郎", phone_number=SAMPLE_PHONE_BLANK_ALLERGY, allergy="   "
        )

        self.course_lunch = Course.create(
            name="ランチコース", category=CATEGORY_LUNCH, price_per_person=3000
        )
        self.course_dinner = Course.create(
            name="ディナーコース", category=CATEGORY_DINNER, price_per_person=8000
        )
        self.course_other = Course.create(
            name="その他プラン", category=CATEGORY_OTHER, price_per_person=5000
        )

    def tearDown(self) -> None:
        if not db.is_closed():
            db.close()

    def test_zero_data_pads_daily_forecast_and_12_months(self) -> None:
        base = date(2026, 12, 23)
        result = stats.get_future_forecast(base)

        self.assertEqual(result["base_date"], "2026-12-23")
        self.assertFalse(result["source_has_current_data"])
        self.assertEqual(result["applied_cancel_rate_by_sales"], 0.0)
        self.assertEqual(result["baseline_daily_sales"], 0.0)
        self.assertEqual(result["seat_capacity_assumption"], stats.DEFAULT_SEAT_CAPACITY)
        self.assertEqual(len(result["monthly_forecast"]), 12)
        self.assertEqual(len(result["daily_forecast"]), 8)
        self.assertTrue(
            all(item["predicted_sales"] == 0 for item in result["daily_forecast"])
        )
        self.assertEqual(len(result["category_forecast"]), 3)
        self.assertEqual(len(result["all_future_category_forecast"]), 3)
        self.assertEqual(result["upcoming_reservations"], [])
        self.assertEqual(result["allergy_alerts"], [])

    def test_month_end_returns_empty_daily_forecast(self) -> None:
        base = date(2026, 12, 31)
        result = stats.get_future_forecast(base)

        self.assertEqual(result["daily_forecast"], [])
        self.assertEqual(len(result["monthly_forecast"]), 12)
        self.assertEqual(result["monthly_forecast"][0]["month"], "2027-01")

    def test_excludes_cancelled_and_collects_allergy_verbatim(self) -> None:
        base = date(2026, 12, 23)
        Reservation.create(
            customer=self.customer_allergy,
            course=self.course_dinner,
            reserved_at=datetime(2026, 12, 24, 18, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_lunch,
            reserved_at=datetime(2026, 12, 24, 12, 0),
            party_size=2,
            status=STATUS_CANCELLED,
        )
        Reservation.create(
            customer=self.customer_blank_allergy,
            course=self.course_lunch,
            reserved_at=datetime(2026, 12, 25, 12, 0),
            party_size=1,
            status=STATUS_RESERVED,
        )

        mock_current = {
            "has_data": True,
            "kpi": {"cancel_rate_by_sales": 10.0},
            "monthly_trend": [
                {"month": "2026-11", "sales": 300000, "visitors": 60},
                {"month": "2026-12", "sales": 100000, "visitors": 20},
            ],
        }
        with patch.object(stats, "get_current_stats", return_value=mock_current):
            result = stats.get_future_forecast(base)

        self.assertEqual(result["upcoming_summary"]["confirmed_sales"], 19000)
        self.assertEqual(result["upcoming_summary"]["adjusted_sales"], 17100)
        self.assertEqual(result["upcoming_summary"]["reservation_count"], 2)
        self.assertEqual(result["upcoming_summary"]["guest_count"], 3)
        self.assertEqual(len(result["allergy_alerts"]), 1)
        self.assertEqual(result["allergy_alerts"][0]["allergy"], "えび・かに")

    def test_integrates_with_real_current_stats_and_boundaries(self) -> None:
        base = date(2026, 12, 23)
        # 完了済み前月（2026-11）の有効予約＋キャンセル予約（金額キャンセル率 20.0%）
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_dinner,
            reserved_at=datetime(2026, 11, 10, 19, 0),
            party_size=4,
            status=STATUS_VISITED,
        )  # 32,000円
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_dinner,
            reserved_at=datetime(2026, 11, 15, 19, 0),
            party_size=1,
            status=STATUS_CANCELLED,
        )  # 8,000円（キャンセル率 8000 / 40000 = 20.0%）

        # 当日（直近3日パネルに含むが、未来売上サマリーには含めない）
        Reservation.create(
            customer=self.customer_allergy,
            course=self.course_lunch,
            reserved_at=datetime(2026, 12, 23, 12, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )
        # 3日後（直近3日パネルと今後30日サマリーの両方に含む）
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_dinner,
            reserved_at=datetime(2026, 12, 26, 18, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )  # 16,000円
        # 4日後（直近3日パネルから除外、今後30日サマリーに含む）
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_other,
            reserved_at=datetime(2026, 12, 27, 18, 0),
            party_size=2,
            status=STATUS_RESERVED,
        )  # 10,000円
        # 13ヶ月以上先（all_future_category_forecast に含み、category_forecast には含まない）
        Reservation.create(
            customer=self.customer_ok,
            course=self.course_lunch,
            reserved_at=datetime(2028, 3, 1, 12, 0),
            party_size=3,
            status=STATUS_RESERVED,
        )  # 9,000円

        result = stats.get_future_forecast(base)

        self.assertTrue(result["source_has_current_data"])
        self.assertGreater(result["baseline_daily_sales"], 0.0)
        # 直近3日パネルは当日＋3日後の 2 件（4日後は除外）
        self.assertEqual(len(result["upcoming_reservations"]), 2)
        self.assertEqual(len(result["allergy_alerts"]), 1)
        # 今後30日サマリーは当日除外のため 16,000 + 10,000 = 26,000円
        self.assertEqual(result["upcoming_summary"]["confirmed_sales"], 26000)
        self.assertEqual(result["upcoming_summary"]["reservation_count"], 2)
        # 区分別：今後30日のランチは0円、全未来のランチは 9,000円
        cat_30d_map = {c["category"]: c for c in result["category_forecast"]}
        cat_all_map = {c["category"]: c for c in result["all_future_category_forecast"]}
        self.assertEqual(cat_30d_map[CATEGORY_LUNCH]["confirmed_sales"], 0)
        self.assertEqual(cat_all_map[CATEGORY_LUNCH]["confirmed_sales"], 9000)

    def test_invalid_base_date_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            stats.get_future_forecast("2026-12-23")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

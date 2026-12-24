import unittest
from datetime import date, datetime
from unittest.mock import patch

from peewee import SqliteDatabase

from models.course import CATEGORY_DINNER, CATEGORY_LUNCH, CATEGORY_OTHER, Course
from models.customer import Customer
from models.reservation import STATUS_CANCELLED, STATUS_RESERVED, Reservation
from services import stats

TEST_DB = SqliteDatabase(":memory:")
MODELS = (Customer, Course, Reservation)


class TestGetFutureForecast(unittest.TestCase):
    def setUp(self) -> None:
        TEST_DB.bind(MODELS, bind_refs=False, bind_linked=False)
        TEST_DB.create_tables(MODELS)

        self.customer_ok = Customer.create(name="佐藤花子", allergy="")
        self.customer_allergy = Customer.create(name="山田太郎", allergy="えび・かに")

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
        TEST_DB.drop_tables(MODELS)
        TEST_DB.close()

    def test_zero_data_pads_daily_forecast_and_12_months(self) -> None:
        base = date(2026, 12, 23)
        with patch.object(
            stats,
            "get_current_stats",
            return_value={"has_data": False, "kpi": {}, "monthly_trend": []},
        ):
            result = stats.get_future_forecast(base)

        self.assertEqual(len(result["monthly_forecast"]), 12)
        self.assertEqual(len(result["daily_forecast"]), 8)
        self.assertEqual(len(result["category_forecast"]), 3)
        self.assertEqual(result["upcoming_reservations"], [])
        self.assertEqual(result["allergy_alerts"], [])

    def test_month_end_returns_empty_daily_forecast(self) -> None:
        base = date(2026, 12, 31)
        with patch.object(
            stats,
            "get_current_stats",
            return_value={"has_data": False, "kpi": {}, "monthly_trend": []},
        ):
            result = stats.get_future_forecast(base)

        self.assertEqual(result["daily_forecast"], [])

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

        self.assertEqual(result["upcoming_summary"]["confirmed_sales"], 16000)
        self.assertEqual(result["upcoming_summary"]["adjusted_sales"], 14400)
        self.assertEqual(len(result["allergy_alerts"]), 1)
        self.assertEqual(result["allergy_alerts"][0]["allergy"], "えび・かに")


if __name__ == "__main__":
    unittest.main()
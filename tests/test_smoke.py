"""主要画面と DB 連携の最小限の通しテスト（スモークテスト）。"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlparse

# models/__init__.py の `from .db import db` により models.db 属性は
# サブモジュールではなく SqliteDatabase インスタンスを指すため、直接 import する
from models import MODELS, Course, Customer, Reservation, db
from models.course import CATEGORY_DINNER
from models.reservation import (
    MAX_PARTY_SIZE,
    MIN_PARTY_SIZE,
    STATUS_RESERVED,
    STATUS_VISITED,
)
from routes.reservation import DATETIME_INPUT_FORMAT
from services.stats import JST

SAMPLE_CUSTOMER_NAME = "テスト太郎"
SAMPLE_CUSTOMER_PHONE = "090-1234-5678"
SAMPLE_COURSE_NAME = "季節のディナー"
SAMPLE_COURSE_PRICE = 8000
INVALID_COURSE_PRICE = -1
LATER_RESERVED_AT = "2026-12-25T19:00"
LATER_RESERVED_DISPLAY = "2026-12-25 19:00"
EARLIER_RESERVED_AT = "2026-12-20T18:00"
EARLIER_RESERVED_DISPLAY = "2026-12-20 18:00"
UPDATED_RESERVED_AT = "2026-12-26T20:00"
UPDATED_RESERVED_DISPLAY = "2026-12-26 20:00"
INITIAL_PARTY_SIZE = 2
SECOND_PARTY_SIZE = 4
UPDATED_PARTY_SIZE = 3
NON_EXISTENT_ID = 99999
# トップページ（ダッシュボード）のサイドバーにあるリンク先
INDEX_SIDEBAR_LINKS = {
    "/",
    "/reservations/add",
    "/reservations/",
    "/customers/add",
    "/customers/",
    "/courses/add",
    "/courses/",
}
# 日付が変わる瞬間に実行しても集計対象の内外が入れ替わらないよう、基準日から 1 日以上離す
PAST_VISIT_OFFSET = timedelta(days=1)
UPCOMING_RESERVATION_OFFSET = timedelta(days=2)


def _redirect_path(response) -> str:
    return urlparse(response.headers["Location"]).path


def _extract_select_html(html: str, select_name: str) -> str:
    match = re.search(
        rf'<select[^>]*name="{re.escape(select_name)}"[^>]*>(.*?)</select>',
        html,
        re.DOTALL,
    )
    if match is None:
        return ""
    return match.group(1)


def _extract_embedded_json(html: str, variable_name: str) -> dict | None:
    """トップページの <script> に埋め込まれた `const <変数名> = <JSON>;` を取り出す。"""
    match = re.search(rf"const {re.escape(variable_name)} = (.+?);\n", html)
    if match is None:
        return None
    return json.loads(match.group(1))


class TestAppSmokeFlow(unittest.TestCase):
    """一時 SQLite DB を使い、主要画面の起動とデータ連携を確認する。"""

    @classmethod
    def setUpClass(cls) -> None:
        # app.py は import 時に initialize_database() を呼ぶため、
        # 先に一時 SQLite ファイルへ切り替えてローカルの my_database.db を汚さない
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._original_db_path = db.database
        if not db.is_closed():
            db.close()

        test_db_path = str(Path(cls._tmp_dir.name) / "smoke_test.db")
        db.init(test_db_path)

        import app as app_module

        cls._flask_app = app_module.app
        cls._original_testing = bool(cls._flask_app.config.get("TESTING", False))
        cls._flask_app.config["TESTING"] = True
        cls.client = cls._flask_app.test_client()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._flask_app.config["TESTING"] = cls._original_testing
        if not db.is_closed():
            db.close()
        db.init(cls._original_db_path)
        cls._tmp_dir.cleanup()

    def setUp(self) -> None:
        db.connect(reuse_if_open=True)
        # 将来 SQLite の外部キー制約を有効化しても削除順で失敗しないよう逆順で削除する
        db.drop_tables(list(reversed(MODELS)), safe=True)
        db.create_tables(MODELS)
        db.close()

    def tearDown(self) -> None:
        if not db.is_closed():
            db.close()

    def _create_customer_and_course(self) -> tuple[Customer, Course]:
        res_customer = self.client.post(
            "/customers/add",
            data={
                "name": SAMPLE_CUSTOMER_NAME,
                "phone_number": SAMPLE_CUSTOMER_PHONE,
                "allergy": "",
                "notes": "",
            },
        )
        self.assertEqual(res_customer.status_code, HTTPStatus.FOUND)
        self.assertEqual(_redirect_path(res_customer), "/customers/")

        res_course = self.client.post(
            "/courses/add",
            data={
                "name": SAMPLE_COURSE_NAME,
                "category": CATEGORY_DINNER,
                "price_per_person": str(SAMPLE_COURSE_PRICE),
                "description": "",
            },
        )
        self.assertEqual(res_course.status_code, HTTPStatus.FOUND)
        self.assertEqual(_redirect_path(res_course), "/courses/")

        customer = Customer.get(Customer.name == SAMPLE_CUSTOMER_NAME)
        course = Course.get(Course.name == SAMPLE_COURSE_NAME)
        return customer, course

    def test_index_links_and_empty_pages_load_without_error(self) -> None:
        res_index = self.client.get("/")
        self.assertEqual(res_index.status_code, HTTPStatus.OK)
        index_html = res_index.get_data(as_text=True)

        links = re.findall(r'<a[^>]*href="([^"]*)"', index_html)
        self.assertEqual(set(links), INDEX_SIDEBAR_LINKS)

        for path in links:
            res = self.client.get(path)
            self.assertEqual(res.status_code, HTTPStatus.OK, msg=f"failed path: {path}")

        res_add = self.client.get("/reservations/add")
        self.assertEqual(res_add.status_code, HTTPStatus.OK)
        add_html = res_add.get_data(as_text=True)
        self.assertIn("顧客を登録", add_html)
        self.assertIn("コース料理を登録", add_html)

    def test_index_dashboard_embeds_current_and_future_stats(self) -> None:
        customer, course = self._create_customer_and_course()
        now = datetime.now(JST)
        reservations = [
            (now - PAST_VISIT_OFFSET, INITIAL_PARTY_SIZE, STATUS_VISITED),
            (now + UPCOMING_RESERVATION_OFFSET, SECOND_PARTY_SIZE, STATUS_RESERVED),
        ]
        for reserved_at, party_size, status in reservations:
            res = self.client.post(
                "/reservations/add",
                data={
                    "customer_id": str(customer.id),
                    "course_id": str(course.id),
                    "reserved_at": reserved_at.strftime(DATETIME_INPUT_FORMAT),
                    "party_size": str(party_size),
                    "status": status,
                },
            )
            self.assertEqual(res.status_code, HTTPStatus.FOUND)

        res_index = self.client.get("/")
        self.assertEqual(res_index.status_code, HTTPStatus.OK)
        index_html = res_index.get_data(as_text=True)
        current_stats = _extract_embedded_json(index_html, "CURRENT_STATS")
        future_forecast = _extract_embedded_json(index_html, "FUTURE_FORECAST")
        self.assertIsNotNone(current_stats)
        self.assertIsNotNone(future_forecast)
        assert current_stats is not None
        assert future_forecast is not None

        # 過去の来店済みは実績にだけ、未来の予約済みは今後 30 日の見込みにだけ数えられる
        self.assertTrue(current_stats["has_data"])
        self.assertEqual(
            current_stats["kpi"]["total_sales"], SAMPLE_COURSE_PRICE * INITIAL_PARTY_SIZE
        )
        upcoming = future_forecast["upcoming_summary"]
        self.assertEqual(upcoming["reservation_count"], 1)
        self.assertEqual(upcoming["confirmed_sales"], SAMPLE_COURSE_PRICE * SECOND_PARTY_SIZE)
        self.assertEqual(upcoming["guest_count"], SECOND_PARTY_SIZE)
        self.assertEqual(current_stats["base_date"], future_forecast["base_date"])

    def test_old_sample_routes_are_removed(self) -> None:
        for path in ("/users/", "/products/", "/orders/"):
            res = self.client.get(path)
            self.assertEqual(res.status_code, HTTPStatus.NOT_FOUND, msg=f"still exists: {path}")

    def test_customer_and_course_flow_into_reservation_crud(self) -> None:
        customer, course = self._create_customer_and_course()

        res_index = self.client.get("/")
        match = re.search(r'<a[^>]*href="([^"]*)"[^>]*>予約一覧</a>', res_index.get_data(as_text=True))
        self.assertIsNotNone(match)
        assert match is not None
        reservation_list_path = match.group(1)
        self.assertEqual(reservation_list_path, "/reservations/")

        # トップページ「予約一覧」リンク先の追加画面に、登録直後の顧客とコースが出ることを確認
        res_add_page = self.client.get(f"{reservation_list_path}add")
        self.assertEqual(res_add_page.status_code, HTTPStatus.OK)
        add_html = res_add_page.get_data(as_text=True)
        self.assertIn(SAMPLE_CUSTOMER_NAME, _extract_select_html(add_html, "customer_id"))
        self.assertIn(SAMPLE_COURSE_NAME, _extract_select_html(add_html, "course_id"))

        # 遅い日時→早い日時の順で登録し、一覧が reserved_at 昇順で並ぶことを確認
        res_later = self.client.post(
            "/reservations/add",
            data={
                "customer_id": str(customer.id),
                "course_id": str(course.id),
                "reserved_at": LATER_RESERVED_AT,
                "party_size": str(INITIAL_PARTY_SIZE),
                "status": STATUS_RESERVED,
            },
        )
        self.assertEqual(res_later.status_code, HTTPStatus.FOUND)
        self.assertEqual(_redirect_path(res_later), "/reservations/")

        res_earlier = self.client.post(
            "/reservations/add",
            data={
                "customer_id": str(customer.id),
                "course_id": str(course.id),
                "reserved_at": EARLIER_RESERVED_AT,
                "party_size": str(SECOND_PARTY_SIZE),
                "status": STATUS_RESERVED,
            },
        )
        self.assertEqual(res_earlier.status_code, HTTPStatus.FOUND)

        res_list = self.client.get("/reservations/")
        self.assertEqual(res_list.status_code, HTTPStatus.OK)
        list_html = res_list.get_data(as_text=True)
        self.assertIn(SAMPLE_CUSTOMER_NAME, list_html)
        self.assertIn(SAMPLE_COURSE_NAME, list_html)
        self.assertIn("予約済", list_html)
        self.assertLess(
            list_html.index(EARLIER_RESERVED_DISPLAY),
            list_html.index(LATER_RESERVED_DISPLAY),
        )

        # 編集画面の初期値表示と更新結果の反映を確認
        target = Reservation.get(Reservation.party_size == INITIAL_PARTY_SIZE)
        res_edit_page = self.client.get(f"/reservations/edit/{target.id}")
        self.assertEqual(res_edit_page.status_code, HTTPStatus.OK)
        self.assertIn(LATER_RESERVED_AT, res_edit_page.get_data(as_text=True))

        res_edit_post = self.client.post(
            f"/reservations/edit/{target.id}",
            data={
                "customer_id": str(customer.id),
                "course_id": str(course.id),
                "reserved_at": UPDATED_RESERVED_AT,
                "party_size": str(UPDATED_PARTY_SIZE),
                "status": STATUS_VISITED,
            },
        )
        self.assertEqual(res_edit_post.status_code, HTTPStatus.FOUND)
        self.assertEqual(_redirect_path(res_edit_post), "/reservations/")

        updated_list_html = self.client.get("/reservations/").get_data(as_text=True)
        self.assertIn(UPDATED_RESERVED_DISPLAY, updated_list_html)
        self.assertIn("来店済", updated_list_html)

    def test_invalid_inputs_and_missing_id_do_not_corrupt_data(self) -> None:
        customer, course = self._create_customer_and_course()

        res_bad_customer = self.client.post(
            "/customers/add",
            data={"name": "", "phone_number": SAMPLE_CUSTOMER_PHONE},
        )
        self.assertEqual(res_bad_customer.status_code, HTTPStatus.OK)
        self.assertEqual(Customer.select().count(), 1)

        res_bad_course = self.client.post(
            "/courses/add",
            data={
                "name": "不正コース",
                "category": CATEGORY_DINNER,
                "price_per_person": str(INVALID_COURSE_PRICE),
                "description": "",
            },
        )
        self.assertEqual(res_bad_course.status_code, HTTPStatus.OK)
        self.assertEqual(Course.select().count(), 1)

        base_payload = {
            "customer_id": str(customer.id),
            "course_id": str(course.id),
            "reserved_at": LATER_RESERVED_AT,
            "party_size": str(INITIAL_PARTY_SIZE),
            "status": STATUS_RESERVED,
        }
        invalid_overrides = [
            {"party_size": str(MIN_PARTY_SIZE - 1)},
            {"party_size": str(MAX_PARTY_SIZE + 1)},
            {"reserved_at": "invalid-datetime"},
            {"customer_id": str(NON_EXISTENT_ID)},
            {"status": "unknown"},
        ]
        for override in invalid_overrides:
            payload = {**base_payload, **override}
            res = self.client.post("/reservations/add", data=payload)
            self.assertEqual(res.status_code, HTTPStatus.OK, msg=f"override: {override}")
            self.assertEqual(Reservation.select().count(), 0, msg=f"override: {override}")

        res_missing_edit = self.client.get(f"/reservations/edit/{NON_EXISTENT_ID}")
        self.assertEqual(res_missing_edit.status_code, HTTPStatus.FOUND)
        self.assertEqual(_redirect_path(res_missing_edit), "/reservations/")

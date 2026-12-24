from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from models import Course, Reservation
from models.course import ALLOWED_CATEGORIES, CATEGORY_LABELS
from models.reservation import STATUS_CANCELLED

import calendar
import logging
from datetime import datetime, time, timedelta

from models.course import ALLOWED_CATEGORIES, CATEGORY_LABELS, Course
from models.customer import Customer
from models.reservation import (
    MAX_PARTY_SIZE,
    MIN_PARTY_SIZE,
    STATUS_CANCELLED,
    Reservation,
)

logger = logging.getLogger(__name__)

FORECAST_MONTHS = 12
FORECAST_UPCOMING_DAYS = 30
UPCOMING_RESERVATION_DAYS = 3
RECENT_FORECAST_MONTHS = 6
RECENT_WEIGHT = 0.7
PREV_YEAR_WEIGHT = 0.3
WEEKEND_WEIGHT = 0.35
MIN_CALENDAR_FACTOR = 0.80
MAX_CALENDAR_FACTOR = 1.25
DEFAULT_SEAT_CAPACITY = 40
FORECAST_RATE_DECIMAL_PLACES = 1

WEEKEND_DAYS = {4, 5, 6}
STANDARD_WEEKEND_RATIO = 3 / 7


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """(year, month) から delta か月後の (year, month) を返す。"""
    total = (year * 12 + (month - 1)) + delta
    new_year, rem = divmod(total, 12)
    return new_year, rem + 1


def _calc_calendar_factor(year: int, month: int) -> float:
    """対象月の週末比率からカレンダー補正係数を算出する。"""
    days_in_month = calendar.monthrange(year, month)[1]
    weekend_days = sum(
        1
        for day in range(1, days_in_month + 1)
        if datetime(year, month, day).weekday() in WEEKEND_DAYS
    )
    weekend_ratio = weekend_days / days_in_month
    raw_factor = 1.0 + WEEKEND_WEIGHT * (weekend_ratio - STANDARD_WEEKEND_RATIO)
    return max(MIN_CALENDAR_FACTOR, min(MAX_CALENDAR_FACTOR, raw_factor))


def _calc_daily_baselines(
    monthly_trend: list[dict],
) -> tuple[dict[str, float], dict[str, float]]:
    """完了済み前月以前（monthly_trend[:-1]）から月別の売上・人数日次基準を返す。"""
    completed_months = monthly_trend[:-1]
    if not completed_months:
        return {}, {}

    sales_by_month: dict[str, float] = {}
    visitors_by_month: dict[str, float] = {}
    for entry in completed_months:
        month_str = entry["month"]
        year_str, month_num_str = month_str.split("-")
        days_in_month = calendar.monthrange(int(year_str), int(month_num_str))[1]
        sales_by_month[month_str] = float(entry.get("sales", 0)) / days_in_month
        visitors_by_month[month_str] = float(entry.get("visitors", 0)) / days_in_month

    return sales_by_month, visitors_by_month


def _weighted_daily_baseline(
    by_month: dict[str, float],
    target_year: int,
    target_month: int,
) -> float:
    """直近6か月平均と前年同月（存在時のみ 0.7 / 0.3）から日次基準を算出する。"""
    if not by_month:
        return 0.0

    sorted_months = sorted(by_month.keys())
    recent_keys = sorted_months[-RECENT_FORECAST_MONTHS:]
    recent_avg = sum(by_month[k] for k in recent_keys) / len(recent_keys)

    prev_year_key = f"{target_year - 1:04d}-{target_month:02d}"
    if prev_year_key in by_month:
        return RECENT_WEIGHT * recent_avg + PREV_YEAR_WEIGHT * by_month[prev_year_key]
    return recent_avg


def _build_category_forecast(
    totals_by_cat: dict[str, dict[str, int]],
) -> list[dict]:
    """ALLOWED_CATEGORIES 全3区分の将来見込みリストを作成する。"""
    total_sales = sum(totals_by_cat[cat]["sales"] for cat in ALLOWED_CATEGORIES)
    result = []
    for cat in ALLOWED_CATEGORIES:
        sales = totals_by_cat[cat]["sales"]
        count = totals_by_cat[cat]["count"]
        ratio = (
            round(sales / total_sales * 100, FORECAST_RATE_DECIMAL_PLACES)
            if total_sales > 0
            else 0.0
        )
        result.append(
            {
                "category": cat,
                "label": CATEGORY_LABELS[cat],
                "confirmed_sales": sales,
                "reservation_count": count,
                "sales_ratio": ratio,
            }
        )
    return result


def get_future_forecast(base_date=None) -> dict:
    """未来予測・直近予約一覧・アレルギー確認アラートを dict で返す。"""
    normalized_date = _normalize_base_date(base_date)  # type: ignore[name-defined]
    current_stats = get_current_stats(normalized_date)  # type: ignore[name-defined]

    has_current_data = bool(current_stats.get("has_data", False))
    kpi = current_stats.get("kpi", {})
    cancel_rate_by_sales = (
        float(kpi.get("cancel_rate_by_sales") or 0.0) if has_current_data else 0.0
    )

    monthly_trend = current_stats.get("monthly_trend", [])
    sales_by_month, visitors_by_month = _calc_daily_baselines(monthly_trend)

    completed_months = monthly_trend[:-1]
    if completed_months:
        recent_keys = sorted(sales_by_month.keys())[-RECENT_FORECAST_MONTHS:]
        baseline_daily_sales = round(
            sum(sales_by_month[k] for k in recent_keys) / len(recent_keys),
            FORECAST_RATE_DECIMAL_PLACES,
        )
    else:
        baseline_daily_sales = 0.0

    future_start = datetime.combine(normalized_date + timedelta(days=1), time.min)
    upcoming_30_end = datetime.combine(
        normalized_date + timedelta(days=FORECAST_UPCOMING_DAYS + 1), time.min
    )
    upcoming_3d_end = datetime.combine(
        normalized_date + timedelta(days=UPCOMING_RESERVATION_DAYS + 1), time.min
    )
    month_end_day = calendar.monthrange(normalized_date.year, normalized_date.month)[1]
    month_end_exclusive = datetime.combine(
        normalized_date.replace(day=month_end_day) + timedelta(days=1), time.min
    )

    future_12m_year, future_12m_month = _add_months(
        normalized_date.year, normalized_date.month, FORECAST_MONTHS + 1
    )
    future_12m_end = datetime.combine(
        datetime(future_12m_year, future_12m_month, 1).date(), time.min
    )

    query_start = datetime.combine(normalized_date, time.min)
    query_end = max(upcoming_30_end, month_end_exclusive, future_12m_end)

    reservations = (
        Reservation.select(Reservation, Course, Customer)
        .join(Course)
        .switch(Reservation)
        .join(Customer)
        .where(
            (Reservation.reserved_at >= query_start)
            & (Reservation.reserved_at < query_end)
        )
        .order_by(Reservation.reserved_at)
    )

    daily_confirmed_sales: dict[str, int] = {}
    daily_confirmed_visitors: dict[str, int] = {}
    monthly_confirmed_sales: dict[str, int] = {}
    monthly_confirmed_visitors: dict[str, int] = {}
    monthly_count: dict[str, int] = {}

    cat_30d = {cat: {"sales": 0, "count": 0} for cat in ALLOWED_CATEGORIES}
    cat_all = {cat: {"sales": 0, "count": 0} for cat in ALLOWED_CATEGORIES}

    upcoming_30d_sales = 0
    upcoming_30d_count = 0
    upcoming_30d_guests = 0

    upcoming_reservations = []
    allergy_alerts = []

    for res in reservations:
        if res.status == STATUS_CANCELLED:
            continue

        if not (MIN_PARTY_SIZE <= res.party_size <= MAX_PARTY_SIZE):
            logger.warning(
                "party_size out of range: reservation_id=%s party_size=%s",
                res.id,
                res.party_size,
            )

        reserved_at = res.reserved_at
        res_date = reserved_at.date()
        amount = int(res.course.price_per_person) * int(res.party_size)
        visitors = int(res.party_size)

        if reserved_at < upcoming_3d_end:
            customer_name = getattr(res.customer, "name", "")
            allergy_raw = getattr(res.customer, "allergy", "") or ""
            formatted_at = reserved_at.strftime("%Y-%m-%d %H:%M")
            upcoming_reservations.append(
                {
                    "reservation_id": res.id,
                    "reserved_at": formatted_at,
                    "customer_name": customer_name,
                    "course_name": res.course.name,
                    "party_size": visitors,
                    "status": res.status,
                    "allergy": allergy_raw,
                }
            )
            if allergy_raw:
                allergy_alerts.append(
                    {
                        "reservation_id": res.id,
                        "reserved_at": formatted_at,
                        "customer_name": customer_name,
                        "allergy": allergy_raw,
                    }
                )

        if reserved_at < future_start:
            continue

        category = res.course.category
        if category in ALLOWED_CATEGORIES:
            cat_all[category]["sales"] += amount
            cat_all[category]["count"] += 1

        if reserved_at < upcoming_30_end:
            upcoming_30d_sales += amount
            upcoming_30d_count += 1
            upcoming_30d_guests += visitors
            if category in ALLOWED_CATEGORIES:
                cat_30d[category]["sales"] += amount
                cat_30d[category]["count"] += 1

        if reserved_at < month_end_exclusive:
            date_key = res_date.strftime("%Y-%m-%d")
            daily_confirmed_sales[date_key] = (
                daily_confirmed_sales.get(date_key, 0) + amount
            )
            daily_confirmed_visitors[date_key] = (
                daily_confirmed_visitors.get(date_key, 0) + visitors
            )

        month_key = res_date.strftime("%Y-%m")
        monthly_confirmed_sales[month_key] = (
            monthly_confirmed_sales.get(month_key, 0) + amount
        )
        monthly_confirmed_visitors[month_key] = (
            monthly_confirmed_visitors.get(month_key, 0) + visitors
        )
        monthly_count[month_key] = monthly_count.get(month_key, 0) + 1

    daily_forecast = []
    if normalized_date.day < month_end_day:
        cur_year = normalized_date.year
        cur_month = normalized_date.month
        cal_factor = _calc_calendar_factor(cur_year, cur_month)
        daily_sales_base = _weighted_daily_baseline(sales_by_month, cur_year, cur_month)
        daily_visitors_base = _weighted_daily_baseline(
            visitors_by_month, cur_year, cur_month
        )

        for day in range(normalized_date.day + 1, month_end_day + 1):
            d = normalized_date.replace(day=day)
            key = d.strftime("%Y-%m-%d")
            conf_sales = daily_confirmed_sales.get(key, 0)
            conf_visitors = daily_confirmed_visitors.get(key, 0)
            pred_sales = max(conf_sales, round(daily_sales_base * cal_factor))
            pred_visitors = max(
                conf_visitors, round(daily_visitors_base * cal_factor)
            )
            daily_forecast.append(
                {
                    "date": key,
                    "confirmed_sales": conf_sales,
                    "confirmed_visitors": conf_visitors,
                    "predicted_sales": pred_sales,
                    "predicted_visitors": pred_visitors,
                }
            )

    cancel_ratio = cancel_rate_by_sales / 100.0
    monthly_forecast = []
    for offset in range(1, FORECAST_MONTHS + 1):
        target_year, target_month = _add_months(
            normalized_date.year, normalized_date.month, offset
        )
        month_key = f"{target_year:04d}-{target_month:02d}"
        days_in_month = calendar.monthrange(target_year, target_month)[1]
        cal_factor = _calc_calendar_factor(target_year, target_month)

        sales_base = _weighted_daily_baseline(sales_by_month, target_year, target_month)
        visitors_base = _weighted_daily_baseline(
            visitors_by_month, target_year, target_month
        )

        calendar_sales = round(sales_base * days_in_month * cal_factor)
        calendar_visitors = round(visitors_base * days_in_month * cal_factor)

        conf_sales = monthly_confirmed_sales.get(month_key, 0)
        conf_visitors = monthly_confirmed_visitors.get(month_key, 0)
        res_count = monthly_count.get(month_key, 0)

        pred_sales = max(conf_sales, calendar_sales)
        pred_visitors = max(conf_visitors, calendar_visitors)

        adjusted_confirmed = round(conf_sales * (1.0 - cancel_ratio))
        unconfirmed_excess = max(0, calendar_sales - conf_sales)
        adjusted_pred_sales = adjusted_confirmed + unconfirmed_excess

        monthly_forecast.append(
            {
                "month": month_key,
                "confirmed_sales": conf_sales,
                "predicted_sales": pred_sales,
                "adjusted_predicted_sales": adjusted_pred_sales,
                "confirmed_visitors": conf_visitors,
                "predicted_visitors": pred_visitors,
                "reservation_count": res_count,
            }
        )

    adjusted_30d_sales = round(upcoming_30d_sales * (1.0 - cancel_ratio))

    return {
        "base_date": normalized_date.strftime("%Y-%m-%d"),
        "source_has_current_data": has_current_data,
        "applied_cancel_rate_by_sales": cancel_rate_by_sales,
        "baseline_daily_sales": baseline_daily_sales,
        "seat_capacity_assumption": DEFAULT_SEAT_CAPACITY,
        "upcoming_summary": {
            "days": FORECAST_UPCOMING_DAYS,
            "confirmed_sales": upcoming_30d_sales,
            "adjusted_sales": adjusted_30d_sales,
            "reservation_count": upcoming_30d_count,
            "guest_count": upcoming_30d_guests,
        },
        "daily_forecast": daily_forecast,
        "monthly_forecast": monthly_forecast,
        "category_forecast": _build_category_forecast(cat_30d),
        "all_future_category_forecast": _build_category_forecast(cat_all),
        "upcoming_reservations": upcoming_reservations,
        "allergy_alerts": allergy_alerts,
    }

# 日本時間の基準日に固定する
JST = ZoneInfo("Asia/Tokyo")
RATE_DECIMAL_PLACES = 1


def _normalize_base_date(base_date: date | datetime | None) -> date:
    """基準日をdate型へ正規化して返す関数。

    Args:
        base_date (date | datetime | None): 集計の基準日。Noneの場合は日本時間の現在日を使用する。

    Returns:
        date: 正規化された基準日。

    Raises:
        TypeError: base_dateがdate、datetime、None以外の型の場合。
    """
    if base_date is None:
        return datetime.now(JST).date()
    if isinstance(base_date, datetime):
        return base_date.date()
    if isinstance(base_date, date):
        return base_date
    raise TypeError(
        f"base_date には date / datetime / None を指定してください（指定値: {type(base_date).__name__}）"
    )


def _get_prev_month_period(base_date: date) -> tuple[date, date]:
    """前月1日と前月同日の翌日（前月末日でクリップ）を返す関数。

    Args:
        base_date (date): 比較元となる基準日。

    Returns:
        tuple[date, date]: (前月1日, 前月同日の翌日) のタプル。

    境界ルール:
        - 1月の場合は前年12月を前月として扱う
        - 前月に同日が存在しない場合は前月末日でクリップする
    """
    if base_date.month == 1:
        prev_year, prev_month = base_date.year - 1, 12
    else:
        prev_year, prev_month = base_date.year, base_date.month - 1

    prev_start = date(prev_year, prev_month, 1)
    prev_last_day = calendar.monthrange(prev_year, prev_month)[1]
    prev_same_day = min(base_date.day, prev_last_day)
    prev_end_exclusive = date(prev_year, prev_month, prev_same_day) + timedelta(days=1)
    return prev_start, prev_end_exclusive


def _calc_rate(numerator: int, denominator: int) -> float:
    """百分率（%）をゼロ除算ガード付きで算出する関数。

    Args:
        numerator (int): 分子。
        denominator (int): 分母。

    Returns:
        float: 小数点以下RATE_DECIMAL_PLACES桁に丸めた百分率。分母が0以下の場合は0.0。
    """
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator * 100, RATE_DECIMAL_PLACES)


def _build_kpi(
    total_sales: int,
    effective_visitors: int,
    total_count: int,
    cancelled_count: int,
    cancelled_loss_sales: int,
    current_month_sales: int,
    prev_month_same_period_sales: int,
) -> dict:
    """KPIサマリー辞書（全期間用、当月用共通）を組み立てて返す関数。

    Args:
        total_sales (int): 対象期間の有効売上合計（円）。
        effective_visitors (int): 対象期間の有効来客人数合計（人）。
        total_count (int): 対象期間の全予約件数（キャンセル含む）。
        cancelled_count (int): 対象期間のキャンセル件数。
        cancelled_loss_sales (int): 対象期間のキャンセル機会損失額（円）。
        current_month_sales (int): 当月1日から基準日までの有効売上合計（円）。
        prev_month_same_period_sales (int): 前月同日期間の有効売上合計（円）。

    Returns:
        dict: KPIサマリー項目を格納した辞書。

    ゼロ除算ルール:
        - 前月同日売上が0円以下の場合、前月比はNoneを返す
        - 有効来客人数が0人以下の場合、平均客単価は0を返す
    """
    # 前月同日売上が0円のときに0.0%とすると「変動なし」と誤解されるためNoneを返す
    if prev_month_same_period_sales <= 0:
        month_over_month_rate: float | None = None
    else:
        month_over_month_rate = round(
            (current_month_sales - prev_month_same_period_sales)
            / prev_month_same_period_sales
            * 100,
            RATE_DECIMAL_PLACES,
        )

    avg_spend = (
        round(total_sales / effective_visitors) if effective_visitors > 0 else 0
    )

    return {
        "total_sales": total_sales,
        "current_month_sales": current_month_sales,
        "prev_month_same_period_sales": prev_month_same_period_sales,
        "month_over_month_rate": month_over_month_rate,
        "avg_spend_per_visitor": avg_spend,
        "cancelled_count": cancelled_count,
        "cancel_rate_by_count": _calc_rate(cancelled_count, total_count),
        "cancelled_loss_sales": cancelled_loss_sales,
        "cancel_rate_by_sales": _calc_rate(
            cancelled_loss_sales, total_sales + cancelled_loss_sales
        ),
    }


def _build_monthly_trend(
    monthly_totals: dict[tuple[int, int], dict[str, int]],
    end_date: date,
) -> list[dict]:
    """最古の有効予約月から基準月までの月別推移を昇順、0埋めで返す関数。

    Args:
        monthly_totals (dict[tuple[int, int], dict[str, int]]): (年, 月)をキーに売上、来客人数を持つ辞書。
        end_date (date): 集計終了日（基準日）。

    Returns:
        list[dict]: month、sales、visitorsを持つ辞書の昇順リスト。対象データがない場合は空リスト。
    """
    if not monthly_totals:
        return []

    year, month = min(monthly_totals.keys())
    end_ym = (end_date.year, end_date.month)
    trend: list[dict] = []

    while (year, month) <= end_ym:
        bucket = monthly_totals.get((year, month))
        trend.append(
            {
                "month": f"{year:04d}-{month:02d}",
                "sales": bucket["sales"] if bucket else 0,
                "visitors": bucket["visitors"] if bucket else 0,
            }
        )
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1

    return trend


def _build_daily_trend(
    daily_totals: dict[date, dict[str, int]],
    end_date: date,
) -> list[dict]:
    """当月1日から基準日までの日別推移を昇順、0埋めで返す関数。

    Args:
        daily_totals (dict[date, dict[str, int]]): 日付をキーに売上、来客人数を持つ辞書。
        end_date (date): 集計終了日（基準日）。

    Returns:
        list[dict]: date、sales、visitorsを持つ辞書の昇順リスト。
    """
    current_day = end_date.replace(day=1)
    trend: list[dict] = []

    while current_day <= end_date:
        bucket = daily_totals.get(current_day)
        trend.append(
            {
                "date": current_day.isoformat(),
                "sales": bucket["sales"] if bucket else 0,
                "visitors": bucket["visitors"] if bucket else 0,
            }
        )
        current_day += timedelta(days=1)

    return trend


def _build_course_ranking(course_totals: dict[int, dict]) -> list[dict]:
    """コース別の売上降順ランキングを生成して返す関数。

    Args:
        course_totals (dict[int, dict]): course_idをキーに有効予約、キャンセル集計を持つ辞書。

    Returns:
        list[dict]: 売上降順、有効予約件数降順、course_id昇順で並べたコース別集計リスト。
    """
    ranking: list[dict] = []
    for item in course_totals.values():
        total_count = item["reservation_count"] + item["cancelled_count"]
        ranking.append(
            {
                "course_id": item["course_id"],
                "name": item["name"],
                "category": item["category"],
                "sales": item["sales"],
                "reservation_count": item["reservation_count"],
                "guest_count": item["guest_count"],
                "cancel_rate_by_count": _calc_rate(
                    item["cancelled_count"], total_count
                ),
            }
        )

    ranking.sort(
        key=lambda item: (-item["sales"], -item["reservation_count"], item["course_id"])
    )
    return ranking


def _build_category_breakdown(
    category_totals: dict[str, dict[str, int]],
) -> list[dict]:
    """既知の3区分すべての集計と売上構成比を生成して返す関数。

    Args:
        category_totals (dict[str, dict[str, int]]): 区分コードをキーに売上、件数、人数を持つ辞書。

    Returns:
        list[dict]: ALLOWED_CATEGORIES順の全3区分集計とsales_ratioを持つリスト。
    """
    total_known_sales = sum(
        category_totals[category]["sales"] for category in ALLOWED_CATEGORIES
    )
    breakdown: list[dict] = []

    for category in ALLOWED_CATEGORIES:
        bucket = category_totals[category]
        breakdown.append(
            {
                "category": category,
                "label": CATEGORY_LABELS[category],
                "sales": bucket["sales"],
                "reservation_count": bucket["reservation_count"],
                "guest_count": bucket["guest_count"],
                "sales_ratio": _calc_rate(bucket["sales"], total_known_sales),
            }
        )

    return breakdown


def get_current_stats(base_date: date | datetime | None = None) -> dict:
    """基準日までの実績集計（現在分析）を計算して辞書で返す関数。

    Args:
        base_date (date | datetime | None): 集計の基準日。Noneの場合は日本時間の現在日を使用する。

    Returns:
        dict: base_date、has_data、kpi、monthly_kpi、monthly_trend、daily_trend、
            course_ranking、category_breakdownを含む集計結果辞書。

    集計ルール:
        - 上限は基準日翌日00:00:00未満の半開区間とし、未来の予約を含めない
        - 有効予約（status != STATUS_CANCELLED）とキャンセル予約を1クエリ取得後に振り分ける
        - N+1クエリ回避のためCourseを明示的にselect、joinする
    """
    target_date = _normalize_base_date(base_date)
    upper_bound = datetime.combine(target_date + timedelta(days=1), time.min)
    month_start = target_date.replace(day=1)
    prev_start, prev_end_exclusive = _get_prev_month_period(target_date)

    reservations = (
        Reservation
        .select(Reservation, Course)
        .join(Course)
        .where(Reservation.reserved_at < upper_bound)
    )

    has_data = False
    total_sales = 0
    total_visitors = 0
    total_count = 0
    cancelled_count = 0
    cancelled_loss_sales = 0

    current_month_sales = 0
    current_month_visitors = 0
    current_month_count = 0
    current_month_cancelled_count = 0
    current_month_cancelled_loss_sales = 0

    prev_month_same_period_sales = 0

    monthly_totals: dict[tuple[int, int], dict[str, int]] = {}
    daily_totals: dict[date, dict[str, int]] = {}
    course_totals: dict[int, dict] = {}
    
    category_totals: dict[str, dict[str, int]] = {
        category: {"sales": 0, "reservation_count": 0, "guest_count": 0}
        for category in ALLOWED_CATEGORIES
    }

    for reservation in reservations:
        reserved_date = reservation.reserved_at.date()
        course = reservation.course
        party_size = reservation.party_size
        amount = course.price_per_person * party_size
        is_cancelled = reservation.status == STATUS_CANCELLED
        is_current_month = month_start <= reserved_date <= target_date

        total_count += 1
        if is_current_month:
            current_month_count += 1

        course_bucket = course_totals.get(course.id)
        if course_bucket is None:
            course_bucket = {
                "course_id": course.id,
                "name": course.name,
                "category": course.category,
                "sales": 0,
                "reservation_count": 0,
                "guest_count": 0,
                "cancelled_count": 0,
            }
            course_totals[course.id] = course_bucket

        if is_cancelled:
            cancelled_count += 1
            cancelled_loss_sales += amount
            course_bucket["cancelled_count"] += 1
            if is_current_month:
                current_month_cancelled_count += 1
                current_month_cancelled_loss_sales += amount
            continue

        has_data = True
        total_sales += amount
        total_visitors += party_size

        course_bucket["sales"] += amount
        course_bucket["reservation_count"] += 1
        course_bucket["guest_count"] += party_size

        ym_key = (reserved_date.year, reserved_date.month)
        month_bucket = monthly_totals.get(ym_key)
        if month_bucket is None:
            month_bucket = {"sales": 0, "visitors": 0}
            monthly_totals[ym_key] = month_bucket
        month_bucket["sales"] += amount
        month_bucket["visitors"] += party_size

        if is_current_month:
            current_month_sales += amount
            current_month_visitors += party_size
            day_bucket = daily_totals.get(reserved_date)
            if day_bucket is None:
                day_bucket = {"sales": 0, "visitors": 0}
                daily_totals[reserved_date] = day_bucket
            day_bucket["sales"] += amount
            day_bucket["visitors"] += party_size

        if prev_start <= reserved_date < prev_end_exclusive:
            prev_month_same_period_sales += amount

        if course.category in category_totals:
            category_bucket = category_totals[course.category]
            category_bucket["sales"] += amount
            category_bucket["reservation_count"] += 1
            category_bucket["guest_count"] += party_size

    kpi = _build_kpi(
        total_sales=total_sales,
        effective_visitors=total_visitors,
        total_count=total_count,
        cancelled_count=cancelled_count,
        cancelled_loss_sales=cancelled_loss_sales,
        current_month_sales=current_month_sales,
        prev_month_same_period_sales=prev_month_same_period_sales,
    )
    monthly_kpi = _build_kpi(
        total_sales=current_month_sales,
        effective_visitors=current_month_visitors,
        total_count=current_month_count,
        cancelled_count=current_month_cancelled_count,
        cancelled_loss_sales=current_month_cancelled_loss_sales,
        current_month_sales=current_month_sales,
        prev_month_same_period_sales=prev_month_same_period_sales,
    )

    return {
        "base_date": target_date.isoformat(),
        "has_data": has_data,
        "kpi": kpi,
        "monthly_kpi": monthly_kpi,
        "monthly_trend": _build_monthly_trend(monthly_totals, target_date),
        "daily_trend": _build_daily_trend(daily_totals, target_date),
        "course_ranking": _build_course_ranking(course_totals),
        "category_breakdown": _build_category_breakdown(category_totals),
    }

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from models import Course, Reservation
from models.course import ALLOWED_CATEGORIES, CATEGORY_LABELS
from models.reservation import STATUS_CANCELLED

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

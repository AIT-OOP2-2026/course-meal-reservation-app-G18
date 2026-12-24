from flask import Blueprint, redirect, render_template, request, url_for
from models import Course
from models.course import (
    ALLOWED_CATEGORIES,
    CATEGORY_LABELS,
    MAX_DESCRIPTION_LENGTH,
    MAX_NAME_LENGTH,
    MAX_PRICE_PER_PERSON,
    MIN_PRICE_PER_PERSON,
)

course_bp = Blueprint("course", __name__, url_prefix="/courses")


def _validate_course_form(form_data):
    name = form_data.get("name", "").strip()
    category = form_data.get("category", "").strip()
    raw_price = form_data.get("price_per_person", "").strip()
    description = form_data.get("description", "").strip()

    if not name:
        return None, "コース名を入力してください。"
    if len(name) > MAX_NAME_LENGTH:
        return None, f"コース名は{MAX_NAME_LENGTH}文字以内で入力してください。"

    if category not in ALLOWED_CATEGORIES:
        return None, "区分を正しく選択してください。"

    # フォームの数値入力を整数へ変換し、許容範囲（下限〜上限）を確認する
    try:
        price_per_person = int(raw_price)
    except ValueError:
        return None, "1人あたり料金は整数で入力してください。"

    if price_per_person < MIN_PRICE_PER_PERSON or price_per_person > MAX_PRICE_PER_PERSON:
        return (
            None,
            f"1人あたり料金は{MIN_PRICE_PER_PERSON}〜{MAX_PRICE_PER_PERSON}円の範囲で入力してください。",
        )

    if len(description) > MAX_DESCRIPTION_LENGTH:
        return None, f"内容メモは{MAX_DESCRIPTION_LENGTH}文字以内で入力してください。"

    values = {
        "name": name,
        "category": category,
        "price_per_person": price_per_person,
        "description": description,
    }
    return values, None


@course_bp.route("/")
def list():
    courses = Course.select().order_by(Course.id)
    return render_template(
        "course_list.html",
        title="コース料理一覧",
        items=courses,
        category_labels=CATEGORY_LABELS,
    )


@course_bp.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        values, error = _validate_course_form(request.form)
        if error:
            return render_template(
                "course_add.html",
                error=error,
                form_data=request.form,
                allowed_categories=ALLOWED_CATEGORIES,
                category_labels=CATEGORY_LABELS,
                max_name_length=MAX_NAME_LENGTH,
                max_description_length=MAX_DESCRIPTION_LENGTH,
                min_price=MIN_PRICE_PER_PERSON,
                max_price=MAX_PRICE_PER_PERSON,
            )

        Course.create(**values)
        return redirect(url_for("course.list"))

    return render_template(
        "course_add.html",
        error=None,
        form_data={},
        allowed_categories=ALLOWED_CATEGORIES,
        category_labels=CATEGORY_LABELS,
        max_name_length=MAX_NAME_LENGTH,
        max_description_length=MAX_DESCRIPTION_LENGTH,
        min_price=MIN_PRICE_PER_PERSON,
        max_price=MAX_PRICE_PER_PERSON,
    )


@course_bp.route("/edit/<int:course_id>", methods=["GET", "POST"])
def edit(course_id):
    course = Course.get_or_none(Course.id == course_id)
    if not course:
        return redirect(url_for("course.list"))

    if request.method == "POST":
        values, error = _validate_course_form(request.form)
        if error:
            return render_template(
                "course_edit.html",
                course=course,
                error=error,
                form_data=request.form,
                allowed_categories=ALLOWED_CATEGORIES,
                category_labels=CATEGORY_LABELS,
                max_name_length=MAX_NAME_LENGTH,
                max_description_length=MAX_DESCRIPTION_LENGTH,
                min_price=MIN_PRICE_PER_PERSON,
                max_price=MAX_PRICE_PER_PERSON,
            )

        course.name = values["name"]
        course.category = values["category"]
        course.price_per_person = values["price_per_person"]
        course.description = values["description"]
        course.save()
        return redirect(url_for("course.list"))

    initial_data = {
        "name": course.name,
        "category": course.category,
        "price_per_person": str(course.price_per_person),
        "description": course.description,
    }
    return render_template(
        "course_edit.html",
        course=course,
        error=None,
        form_data=initial_data,
        allowed_categories=ALLOWED_CATEGORIES,
        category_labels=CATEGORY_LABELS,
        max_name_length=MAX_NAME_LENGTH,
        max_description_length=MAX_DESCRIPTION_LENGTH,
        min_price=MIN_PRICE_PER_PERSON,
        max_price=MAX_PRICE_PER_PERSON,
    )

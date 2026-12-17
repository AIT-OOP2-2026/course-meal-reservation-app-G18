from datetime import datetime

from flask import Blueprint, redirect, render_template, request, url_for

from models import Course, Customer, Reservation
from models.reservation import (
    MAX_PARTY_SIZE,
    MIN_PARTY_SIZE,
    STATUS_CANCELLED,
    STATUS_RESERVED,
    STATUS_VISITED,
)

# <input type="datetime-local"> が送る形式
DATETIME_INPUT_FORMAT = '%Y-%m-%dT%H:%M'
STATUS_LABELS = {
    STATUS_RESERVED: '予約済',
    STATUS_VISITED: '来店済',
    STATUS_CANCELLED: 'キャンセル',
}

reservation_bp = Blueprint('reservation', __name__, url_prefix='/reservations')


def _find_by_id(model, raw_id):
    # SQLite の外部キー制約が無効なため、参照先の存在はアプリ側で確認する
    try:
        record_id = int(raw_id)
    except ValueError:
        return None
    return model.get_or_none(model.id == record_id)


def _validate(form):
    errors = []
    customer = _find_by_id(Customer, form.get('customer_id', ''))
    if not customer:
        errors.append('顧客を選択してください。')

    course = _find_by_id(Course, form.get('course_id', ''))
    if not course:
        errors.append('コース料理を選択してください。')

    reserved_at = None
    try:
        reserved_at = datetime.strptime(form.get('reserved_at', ''), DATETIME_INPUT_FORMAT)
    except ValueError:
        errors.append('予約日時を正しく入力してください。')

    party_size = None
    try:
        party_size = int(form.get('party_size', ''))
    except ValueError:
        errors.append('人数は整数で入力してください。')
    else:
        if not MIN_PARTY_SIZE <= party_size <= MAX_PARTY_SIZE:
            errors.append(f'人数は{MIN_PARTY_SIZE}〜{MAX_PARTY_SIZE}人で入力してください。')

    status = form.get('status', '')
    if status not in STATUS_LABELS:
        errors.append('予約状況を正しく選択してください。')

    values = {
        'customer': customer,
        'course': course,
        'reserved_at': reserved_at,
        'party_size': party_size,
        'status': status,
    }
    return values, errors


def _render_form(template, form_data, errors, **context):
    return render_template(
        template,
        form_data=form_data,
        errors=errors,
        customers=Customer.select().order_by(Customer.id),
        courses=Course.select().order_by(Course.id),
        status_labels=STATUS_LABELS,
        min_party_size=MIN_PARTY_SIZE,
        max_party_size=MAX_PARTY_SIZE,
        **context,
    )


@reservation_bp.route('/')
def list():
    reservations = (Reservation
                    .select(Reservation, Customer, Course)
                    .join(Customer)
                    .switch(Reservation)
                    .join(Course)
                    .order_by(Reservation.reserved_at))
    return render_template(
        'reservation_list.html',
        title='予約一覧',
        items=reservations,
        status_labels=STATUS_LABELS,
    )


@reservation_bp.route('/add', methods=['GET', 'POST'])
def add():
    if request.method == 'POST':
        values, errors = _validate(request.form)
        if errors:
            return _render_form('reservation_add.html', request.form, errors)
        Reservation.create(**values)
        return redirect(url_for('reservation.list'))

    return _render_form('reservation_add.html', {'status': STATUS_RESERVED}, [])


@reservation_bp.route('/edit/<int:reservation_id>', methods=['GET', 'POST'])
def edit(reservation_id):
    reservation = Reservation.get_or_none(Reservation.id == reservation_id)
    if not reservation:
        return redirect(url_for('reservation.list'))

    if request.method == 'POST':
        values, errors = _validate(request.form)
        if errors:
            return _render_form(
                'reservation_edit.html', request.form, errors, reservation=reservation
            )
        for field_name, value in values.items():
            setattr(reservation, field_name, value)
        reservation.save()
        return redirect(url_for('reservation.list'))

    form_data = {
        'customer_id': str(reservation.customer_id),
        'course_id': str(reservation.course_id),
        'reserved_at': reservation.reserved_at.strftime(DATETIME_INPUT_FORMAT),
        'party_size': reservation.party_size,
        'status': reservation.status,
    }
    return _render_form('reservation_edit.html', form_data, [], reservation=reservation)

from flask import Blueprint, render_template, request, redirect, url_for
from models import Customer
from models.customer import (
    MAX_NAME_LENGTH,
    MAX_PHONE_LENGTH,
    PHONE_MIN_DIGITS,
    PHONE_MAX_DIGITS,
    MAX_ALLERGY_LENGTH,
    MAX_NOTES_LENGTH,
)

# 電話番号の許可文字（半角数字と半角ハイフンのみ）
ALLOWED_PHONE_CHARS = '0123456789-'

# Blueprintの作成
customer_bp = Blueprint('customer', __name__, url_prefix='/customers')


def _extract_customer_form(form):
    # 電話番号のハイフンは除去・統一せず、入力形式のまま保存する
    return {
        'name': form.get('name', '').strip(),
        'phone_number': form.get('phone_number', '').strip(),
        'allergy': form.get('allergy', '').strip(),
        'notes': form.get('notes', '').strip(),
    }


def _validate_phone_number(phone_number):
    if not phone_number:
        return ['電話番号を入力してください。']

    errors = []
    if len(phone_number) > MAX_PHONE_LENGTH:
        errors.append(f'電話番号は{MAX_PHONE_LENGTH}文字以内で入力してください。')

    # isdigit() は全角数字を許容するため、許可文字（半角数字と半角ハイフン）のみに限定する
    for char in phone_number:
        if char not in ALLOWED_PHONE_CHARS:
            errors.append('電話番号は半角数字と半角ハイフンのみで入力してください。')
            return errors

    digits = phone_number.replace('-', '')
    if not (PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS):
        errors.append(
            f'電話番号の数字部分は{PHONE_MIN_DIGITS}〜{PHONE_MAX_DIGITS}桁で入力してください。'
        )
    return errors


def _validate_customer_input(form_data):
    errors = []

    name = form_data['name']
    if not name:
        errors.append('氏名を入力してください。')
    elif len(name) > MAX_NAME_LENGTH:
        errors.append(f'氏名は{MAX_NAME_LENGTH}文字以内で入力してください。')

    errors.extend(_validate_phone_number(form_data['phone_number']))

    if len(form_data['allergy']) > MAX_ALLERGY_LENGTH:
        errors.append(f'アレルギーは{MAX_ALLERGY_LENGTH}文字以内で入力してください。')

    if len(form_data['notes']) > MAX_NOTES_LENGTH:
        errors.append(f'備考は{MAX_NOTES_LENGTH}文字以内で入力してください。')

    return errors


@customer_bp.route('/')
def list():

    # データ取得（表示順を安定させるため ID 昇順）
    customers = Customer.select().order_by(Customer.id)

    return render_template('customer_list.html', title='顧客一覧', items=customers)


@customer_bp.route('/add', methods=['GET', 'POST'])
def add():

    if request.method == 'POST':
        form_data = _extract_customer_form(request.form)
        errors = _validate_customer_input(form_data)
        if errors:
            return render_template('customer_add.html', errors=errors, form_data=form_data)

        Customer.create(
            name=form_data['name'],
            phone_number=form_data['phone_number'],
            allergy=form_data['allergy'],
            notes=form_data['notes'],
        )
        return redirect(url_for('customer.list'))

    return render_template('customer_add.html')


@customer_bp.route('/edit/<int:customer_id>', methods=['GET', 'POST'])
def edit(customer_id):
    customer = Customer.get_or_none(Customer.id == customer_id)
    if not customer:
        return redirect(url_for('customer.list'))

    if request.method == 'POST':
        form_data = _extract_customer_form(request.form)
        errors = _validate_customer_input(form_data)
        if errors:
            return render_template(
                'customer_edit.html',
                customer=customer,
                errors=errors,
                form_data=form_data,
            )

        customer.name = form_data['name']
        customer.phone_number = form_data['phone_number']
        customer.allergy = form_data['allergy']
        customer.notes = form_data['notes']
        customer.save()
        return redirect(url_for('customer.list'))

    return render_template('customer_edit.html', customer=customer)

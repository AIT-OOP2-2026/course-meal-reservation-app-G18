from peewee import Model, CharField, TextField
from .db import db

# 入力チェック（ルート側）と共有するための上限・下限の定数
MAX_NAME_LENGTH = 50
MAX_PHONE_LENGTH = 20
PHONE_MIN_DIGITS = 10
PHONE_MAX_DIGITS = 11
MAX_ALLERGY_LENGTH = 200
MAX_NOTES_LENGTH = 500


class Customer(Model):
    name = CharField(max_length=MAX_NAME_LENGTH, null=False)
    # 先頭の 0 が落ちないよう文字列型で保存する。家族での共用を考慮し重複は許容する
    phone_number = CharField(max_length=MAX_PHONE_LENGTH, null=False, unique=False)
    allergy = CharField(max_length=MAX_ALLERGY_LENGTH, null=False, default='')
    notes = TextField(null=False, default='')

    class Meta:
        database = db

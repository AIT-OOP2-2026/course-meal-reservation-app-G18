from peewee import Model, CharField, TextField
from .db import db

# 顧客モデルの文字数・桁数制約を管理する定数
MAX_NAME_LENGTH = 50
MAX_PHONE_LENGTH = 20
PHONE_MIN_DIGITS = 10
PHONE_MAX_DIGITS = 11
MAX_ALLERGY_LENGTH = 200
MAX_NOTES_LENGTH = 500


class Customer(Model):
    name = CharField(max_length=MAX_NAME_LENGTH, null=False)
    phone_number = CharField(max_length=MAX_PHONE_LENGTH, null=False)
    allergy = CharField(max_length=MAX_ALLERGY_LENGTH, null=False, default='')
    notes = TextField(null=False, default='')

    class Meta:
        database = db

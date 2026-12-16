from peewee import Model, CharField, IntegerField, TextField
from .db import db

# 区分の値。ルートや第11回の集計ではここから import して参照する
CATEGORY_LUNCH = 'lunch'
CATEGORY_DINNER = 'dinner'
CATEGORY_OTHER = 'other'

MAX_NAME_LENGTH = 50
MAX_CATEGORY_LENGTH = 20
MIN_PRICE = 0
MAX_PRICE = 1_000_000
MAX_DESCRIPTION_LENGTH = 500


class Course(Model):
    # ランチ／ディナーでの同名展開があり得るため、コース名の重複は許容する
    name = CharField(max_length=MAX_NAME_LENGTH, null=False, unique=False)
    category = CharField(max_length=MAX_CATEGORY_LENGTH, null=False)
    price_per_person = IntegerField(null=False, default=MIN_PRICE)
    description = TextField(null=False, default='')

    class Meta:
        database = db

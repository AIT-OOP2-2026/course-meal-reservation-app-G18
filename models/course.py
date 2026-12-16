from peewee import CharField, IntegerField, Model, TextField
from .db import db

MAX_NAME_LENGTH = 50
MAX_CATEGORY_LENGTH = 20
MAX_DESCRIPTION_LENGTH = 500
MIN_PRICE_PER_PERSON = 0
MAX_PRICE_PER_PERSON = 1_000_000

CATEGORY_LUNCH = "lunch"
CATEGORY_DINNER = "dinner"
CATEGORY_OTHER = "other"
ALLOWED_CATEGORIES = (
    CATEGORY_LUNCH,
    CATEGORY_DINNER,
    CATEGORY_OTHER,
)
CATEGORY_LABELS = {
    CATEGORY_LUNCH: "ランチ",
    CATEGORY_DINNER: "ディナー",
    CATEGORY_OTHER: "その他",
}


class Course(Model):
    # ランチ・ディナーでの同名展開や改定を許容するため重複は許可する
    name = CharField(max_length=MAX_NAME_LENGTH, null=False, unique=False)
    # 表記揺れを防ぐため区分は定数で定義された値のみを扱う
    category = CharField(max_length=MAX_CATEGORY_LENGTH, null=False)
    # 第11回の売上集計（コース料金×人数）で参照する1人あたり料金
    price_per_person = IntegerField(null=False, default=MIN_PRICE_PER_PERSON)
    # 未入力時は空文字とし、最大文字数はアプリ側で検証する
    description = TextField(null=False, default="")

    class Meta:
        database = db

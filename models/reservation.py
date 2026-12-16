from peewee import Model, ForeignKeyField, DateTimeField, IntegerField, CharField
from .db import db
from .customer import Customer
from .course import Course

# 予約状況の値。ルートや第11回の集計ではここから import して参照する
STATUS_RESERVED = 'reserved'
STATUS_VISITED = 'visited'
STATUS_CANCELLED = 'cancelled'

MAX_STATUS_LENGTH = 20
MIN_PARTY_SIZE = 1
MAX_PARTY_SIZE = 20


class Reservation(Model):
    # 予約履歴と売上データを守るため、参照されている顧客・コースは削除不可にする
    customer = ForeignKeyField(
        Customer, backref='reservations', null=False, on_delete='RESTRICT'
    )
    course = ForeignKeyField(
        Course, backref='reservations', null=False, on_delete='RESTRICT'
    )
    # タイムゾーンなし（naive）の日本時間の datetime を渡すこと
    reserved_at = DateTimeField(null=False)
    party_size = IntegerField(null=False)
    status = CharField(
        max_length=MAX_STATUS_LENGTH, null=False, default=STATUS_RESERVED
    )

    class Meta:
        database = db

from peewee import SqliteDatabase
from .db import db
from .user import User
from .customer import Customer
from .course import Course
from .product import Product
from .order import Order
from .reservation import Reservation

# モデルのリストを定義しておくと、後でまとめて登録しやすくなります
MODELS = [
    User,
    Customer,
    Course,
    Product,
    Order,
    Reservation,
]


# データベースの初期化関数
def initialize_database():
    db.connect()
    db.create_tables(MODELS, safe=True)
    db.close()

from .user import user_bp
from .customer import customer_bp
from .product import product_bp
from .order import order_bp
from .course import course_bp

# Blueprintをリストとしてまとめる
blueprints = [
  user_bp,
  customer_bp,
  product_bp,
  order_bp,
  course_bp
]

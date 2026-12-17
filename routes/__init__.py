from .customer import customer_bp
from .course import course_bp
from .reservation import reservation_bp

# Blueprintをリストとしてまとめる
blueprints = [
  customer_bp,
  course_bp,
  reservation_bp
]

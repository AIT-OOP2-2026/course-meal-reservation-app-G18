from datetime import datetime

from flask import Flask, render_template
from models import initialize_database
from routes import blueprints
from services.stats import JST, get_current_stats, get_future_forecast

app = Flask(__name__)

# データベースの初期化
initialize_database()

# 各Blueprintをアプリケーションに登録
for blueprint in blueprints:
    app.register_blueprint(blueprint)

# ホームページのルート（集計ダッシュボード）
@app.route('/')
def index():
    # 日付が変わる瞬間に 2 つの集計の基準日がずれないよう、基準日を 1 回だけ決めて両方に渡す
    base_date = datetime.now(JST).date()
    return render_template(
        'index.html',
        current_stats=get_current_stats(base_date),
        future_forecast=get_future_forecast(base_date),
    )

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080, debug=True)

# 機能実装 詳細設計書: コース料理管理

> AI ツールを使う場合は [docs/rules.md](rules.md) および [docs/db_course.md](db_course.md) とあわせて参照してください。

---

## 1. 基本情報

| 項目 | 記入内容 |
| --- | --- |
| 機能名 | コース料理データの登録・一覧・編集 |
| 担当者 | `@rrrrr6776` |
| 作業ブランチ名 | `feat/course-crud` |
| 関連 Issue / PR | `#2` |
| ステータス | レビュー待ち |
| 機能の概要・目的 | 店舗予約管理 Web アプリケーションにおいて、コース料理（`Course`）の登録・一覧表示・編集を行えるようにする。第11回の見込み売上（コース料金 × 人数）や人気コース集計の土台となるデータを管理する。 |

---

## 2. スコープと完了条件

### 今回実装すること
- コース料理の一覧表示画面（`/courses/`）を作成する
- コース料理の新規登録画面（`/courses/add`）と登録処理を実装する
- 登録済みコース料理の編集画面（`/courses/edit/<int:course_id>`）と更新処理を実装する

### 今回は対象外とすること
- コース料理の削除機能は第10回の対象外とする
- 第11回予定のダッシュボード集計・グラフ表示は対象外とする

### 完了条件（Acceptance Criteria）
> 何ができれば実装完了とみなすか、動作確認できる形で記入します。

- [ ] `/courses/` にアクセスすると登録済みコース料理の一覧が表示される（0件時もエラーにならない）
- [ ] `/courses/add` から新規登録すると DB に保存され、一覧画面に反映される
- [ ] `/courses/edit/<id>` から既存データを更新すると変更内容が保存・反映される
- [ ] 不正な入力や存在しない ID 指定時にアプリがクラッシュせず想定どおり動作する

---

## 3. データ設計（モデル・DB）

- データベース: SQLite（`models/db.py` の `my_database.db`） / ORM: Peewee
- 対象区分: `[x] 新規モデル作成` / `[ ] 既存モデルの変更` / `[ ] 既存モデルの参照のみ`

### 3.1 モデル定義（新規作成・変更がある場合）

- **モデルクラス名**: `Course`
- **ファイルパス**: `models/course.py`
- **共通登録先**: `models/__init__.py` の `MODELS` リストへ追加（リーダー `@Icchann` と連携）

| フィールド名（英語） | 表示名（日本語） | Peewee 型 | 制約・初期値 | 外部キー参照先 | 説明・入力例 |
| --- | --- | --- | --- | --- | --- |
| `id` | ID | AutoField（自動） | PK | - | Peewee が自動採番 |
| `name` | コース名 | `CharField` | 必須（最大 50 文字・定数管理） | - | 季節の旬彩コース |
| `category` | 区分 | `CharField` | 必須（`lunch` / `dinner` / `other`） | - | ランチ（`lunch`）、ディナー（`dinner`）、その他（`other`） |
| `price_per_person` | 1人あたり料金 | `IntegerField` | 必須（初期値 `0`、0 以上・上限 1,000,000 を定数管理） | - | 第11回の売上計算に利用（例: 5000） |
| `description` | 内容メモ | `TextField` | 任意（初期値 `""`、最大 500 文字・定数管理） | - | 前菜・メイン・デザート等のメモ |

> **よく使う Peewee 型**: `CharField`（文字列） / `IntegerField`（整数） / `DecimalField`・`FloatField`（小数） / `DateField`・`DateTimeField`（日付・日時） / `BooleanField`（真偽値） / `ForeignKeyField`（リレーション）

### 3.2 既存モデルの参照・集計条件（既存データを使う場合）

- **参照するモデル**: なし（`Course` モデルの CRUD のみ）
- **取得・絞り込み・並び替え・集計の条件**:
  - 一覧画面では `Course.select().order_by(Course.id)` で取得する
  - 第11回集計機能では `price_per_person` と予約人数を用いた集計を想定

---

## 4. 画面・ルーティング（Blueprint）設計

- **Blueprint 名 / `url_prefix`**: `course` / `/courses`
- **ルートファイルパス**: `routes/course.py`（登録先: `routes/__init__.py`）

### 4.1 エンドポイント一覧

| URL パス | HTTP メソッド | ルート関数名 | 使用テンプレート | 処理概要 |
| --- | --- | --- | --- | --- |
| `/courses/` | `GET` | `list` | `templates/course_list.html` | コース料理一覧を表示する |
| `/courses/add` | `GET`, `POST` | `add` | `templates/course_add.html` | 登録画面の表示・新規コース料理の登録処理 |
| `/courses/edit/<int:course_id>` | `GET`, `POST` | `edit` | `templates/course_edit.html` | 編集画面の表示・既存コース料理の更新処理 |

### 4.2 画面ごとの詳細

#### 画面 1: `コース料理一覧`（`templates/course_list.html`）
- **表示する項目**: 編集リンク、コース名、区分、1人あたり料金、内容メモ
- **リンク・ボタンと遷移先**:
  - 「新規コース追加」→ `/courses/add`
  - 「編集」→ `/courses/edit/<id>`
  - 「HOME」→ `/`
- **データ 0 件時の表示**: 「登録されているコース料理はありません。」と表示

#### 画面 2: `コース料理追加`（`templates/course_add.html`）
- **フォーム入力項目**:

| ラベル（表示名） | HTML `name` 属性 | 入力種別（`input` / `select` 等） | 必須・制約 | 選択肢の取得元 / 備考 |
| --- | --- | --- | --- | --- |
| コース名 | `name` | `<input type="text">` | 必須（最大 50 文字） | 自由入力 |
| 区分 | `category` | `<select>` | 必須 | `lunch`（ランチ）/ `dinner`（ディナー）/ `other`（その他） |
| 1人あたり料金 | `price_per_person` | `<input type="number">` | 必須（整数・0 以上・上限 1,000,000） | 数値入力 |
| 内容メモ | `description` | `<textarea>` | 任意（最大 500 文字） | 自由入力 |

- **送信先・成功時の遷移**: `POST /courses/add` → 保存後に `/courses/` へリダイレクト

#### 画面 3: `コース料理編集`（`templates/course_edit.html`）
- **初期表示する値**: 対象レコードの現在の値（`name`、`category`、`price_per_person`、`description`）を各入力欄（`<select>` の `selected` を含む）に初期表示
- **編集可能な項目**: 画面 2 と同様（コース名・区分・1人あたり料金・内容メモ）
- **送信先・成功時の遷移**: `POST /courses/edit/<id>` → 更新後に `/courses/` へリダイレクト

---

## 5. 処理フロー・入力チェック・エラー処理

### 5.1 処理の流れ（正常系）
1. `GET /courses/add` で新規登録画面を表示する
2. `POST /courses/add` でフォーム値を受け取り、入力チェックを行う
3. `Course.create(...)` で DB に保存し、`url_for('course.list')` へリダイレクトする

### 5.2 バリデーション・境界値・エラー時の挙動

| 想定ケース | 期待する挙動 |
| --- | --- |
| 必須項目が空・未選択、または文字数上限超過 | コース名（最大 50 文字）・内容メモ（最大 500 文字）の上限超過、または必須項目が空・不正な区分の場合は登録・更新せずエラーメッセージを表示し、入力画面を再表示する |
| 数値・日付の形式不正、負の数・0・上限超過などの境界値 | 0 および上限 1,000,000（定数管理）までは許容する。整数変換できない値、負の数、上限超過の場合は登録・更新せずエラーメッセージを表示する |
| 編集画面で存在しない ID を指定 | `Course.get_or_none(Course.id == course_id)` で判定し、`course.list` へリダイレクトする |
| 外部キー参照先のデータが 0 件のとき | 該当なし（`Course` は外部キーを持たない） |

---

## 6. 変更・作成するファイルと外部依存

### 6.1 担当ファイル（新規作成・変更）
- [ ] `models/course.py`（新規）
- [ ] `routes/course.py`（新規）
- [ ] `templates/course_list.html`（新規）
- [ ] `templates/course_add.html`（新規）
- [ ] `templates/course_edit.html`（新規）

### 6.2 共通ファイルへの影響（競合しやすいファイル）
> 編集が必要なものにチェックを入れ、リーダーまたはチームへ事前共有してください。

- [x] `models/__init__.py`（`MODELS` へのモデル追加）
- [x] `routes/__init__.py`（`blueprints` への Blueprint 追加）
- [x] `templates/index.html`（トップページへのリンク・ダッシュボード要素の追加）
- [ ] `app.py`
- [ ] `static/base-style.css`
- [ ] `requirements.txt`

### 6.3 追加パッケージ（必要な場合のみ）
> 追加する場合は、事前にパッケージ名・バージョン・理由をチームへ共有して承認を得てください（[docs/rules.md](rules.md) 参照）。

- なし

---

## 7. 動作確認チェックリスト

- **確認環境・起動コマンド**: `python app.py` → `http://localhost:8080`

### 機能確認
- [ ] 一覧画面がエラーなく表示される（データ 0 件・複数件の両方）
- [ ] 新規登録で DB に保存され、一覧画面に正しく表示される
- [ ] 編集画面に既存値が表示され、更新結果が一覧画面に反映される
- [ ] 5.2 に記載した異常系・境界値ケースが想定どおり動作する
- [ ] 既存の他画面（トップページや他メンバーの機能）が壊れていない

### PR 作成前チェック
- [ ] ブランチ名とコミットメッセージに `feat` / `fix` / `docs` / `delete` のプレフィックスを付け、内容が直感的に分かるようにした（例: ブランチ `feat/course-crud`、コミット `docs: コース料理管理の詳細設計書を追加`）
- [ ] 最新の `main` を取り込んでいる
- [ ] `git status` / `git diff` を確認し、不要ファイル（`my_database.db` や講義資料等）が含まれていない
- [ ] **【厳守】PR の作成先が自分たちのグループリポジトリであり、fork 元（`AIT-OOP2-2026/webapp-G00`）ではないことを確認した**
- [ ] PR 作成後、GitHub Actions の CI（`.github/workflows/ci.yml`）が成功していることを確認してからマージする

---

## 8. 備考・引き継ぎメモ

- 現行サンプルの `product.py` / `product_*.html` を参考に `course` 系のモデル・ルート・テンプレートを構成する。
- `models/__init__.py`、`routes/__init__.py`、`templates/index.html` への反映は `@Icchann` と連携して進める。
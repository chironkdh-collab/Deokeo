"""커뮤니티 게시판 — Flask + SQLite.

회원가입/로그인과 공지·질문·자유 게시판 3개를 갖춘 작은 커뮤니티 웹앱.
무료 클라우드 호스팅(Render 등)에 그대로 올릴 수 있도록 단일 앱으로 구성했다.
"""

from __future__ import annotations

import math
import os
import re
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KST = timezone(timedelta(hours=9))

SITE_NAME = os.environ.get("SITE_NAME", "커뮤니티 게시판")

# 게시판 정의: 키는 주소에 쓰이고, 값은 화면에 보이는 이름이다.
BOARDS = {
    "notice": {
        "name": "공지 게시판",
        "nav": "공지",
        "desc": "운영 공지와 안내를 모아 둡니다.",
    },
    "qna": {
        "name": "질문 게시판",
        "nav": "질문",
        "desc": "궁금한 것을 묻고 답하는 공간입니다.",
    },
    "free": {
        "name": "자유 게시판",
        "nav": "자유",
        "desc": "주제 없이 자유롭게 이야기를 나눕니다.",
    },
}

PER_PAGE = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
TITLE_MAX = 100
CONTENT_MAX = 10000


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _database_path() -> str:
    """DATABASE_PATH 환경변수를 우선 쓰고, 없으면 앱 폴더의 app.db."""
    path = os.environ.get("DATABASE_PATH") or os.path.join(BASE_DIR, "app.db")
    return os.path.abspath(path)


def _secret_key() -> str:
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    # 개발용 임시 키. 운영 환경에서는 반드시 SECRET_KEY를 지정해야 한다.
    if os.environ.get("RENDER") or _env_flag("PRODUCTION"):
        print(
            "[경고] SECRET_KEY가 설정되지 않았습니다. 재시작할 때마다 로그인이 풀립니다.",
            file=sys.stderr,
        )
    return "dev-only-insecure-secret-key-change-me"


def create_app(database_path: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=_secret_key(),
        DATABASE_PATH=database_path or _database_path(),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Render는 https로 서비스하므로 쿠키를 https에서만 보낸다.
        SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")) or _env_flag("COOKIE_SECURE"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )

    register_db(app)
    register_security(app)
    register_filters(app)
    register_routes(app)
    register_errors(app)

    with app.app_context():
        init_db()

    return app


# ---------------------------------------------------------------------------
# 데이터베이스
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nickname      TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id   TEXT NOT NULL,
    user_id    INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_posts_board ON posts (board_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_posts_user ON posts (user_id);
"""


def init_db() -> None:
    path = current_db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def current_db_path() -> str:
    from flask import current_app

    return current_app.config["DATABASE_PATH"]


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(current_db_path())
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def register_db(app: Flask) -> None:
    @app.teardown_appcontext
    def close_db(exception=None):  # noqa: ANN001
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()


# ---------------------------------------------------------------------------
# 보안: CSRF 토큰과 로그인 상태
# ---------------------------------------------------------------------------

def csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def register_security(app: Flask) -> None:
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def load_user():
        user_id = session.get("user_id")
        g.user = None
        if user_id is not None:
            g.user = get_db().execute(
                "SELECT id, username, nickname, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if g.user is None:
                session.pop("user_id", None)

    @app.before_request
    def protect_post_requests():
        if request.method != "POST":
            return None
        expected = session.get("_csrf", "")
        sent = request.form.get("_csrf", "")
        if not expected or not sent or not secrets.compare_digest(sent, expected):
            abort(400, description="요청이 만료되었거나 올바르지 않습니다. 페이지를 새로고침한 뒤 다시 시도해 주세요.")
        return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            next_url = request.full_path if request.method == "GET" else None
            flash("로그인한 뒤에 이용할 수 있습니다.", "info")
            return redirect(url_for("login", next=next_url or ""))
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# 표시 형식
# ---------------------------------------------------------------------------

def _parse_ts(value) -> datetime | None:  # noqa: ANN001
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def register_filters(app: Flask) -> None:
    @app.template_filter("date")
    def date_filter(value):  # noqa: ANN001
        dt = _parse_ts(value)
        return dt.astimezone(KST).strftime("%Y.%m.%d") if dt else ""

    @app.template_filter("datetime")
    def datetime_filter(value):  # noqa: ANN001
        dt = _parse_ts(value)
        return dt.astimezone(KST).strftime("%Y.%m.%d %H:%M") if dt else ""

    @app.template_filter("relative")
    def relative_filter(value):  # noqa: ANN001
        dt = _parse_ts(value)
        if dt is None:
            return ""
        diff = (datetime.now(timezone.utc) - dt).total_seconds()
        if diff < 60:
            return "방금 전"
        if diff < 3600:
            return f"{int(diff // 60)}분 전"
        if diff < 86400:
            return f"{int(diff // 3600)}시간 전"
        if diff < 86400 * 7:
            return f"{int(diff // 86400)}일 전"
        return dt.astimezone(KST).strftime("%Y.%m.%d")


# ---------------------------------------------------------------------------
# 라우트
# ---------------------------------------------------------------------------

def board_or_404(board_id: str) -> dict:
    board = BOARDS.get(board_id)
    if board is None:
        abort(404)
    return board


def safe_next(target: str | None) -> str | None:
    """로그인 후 돌아갈 주소. 외부 사이트로 넘어가지 않도록 막는다."""
    if not target:
        return None
    if not target.startswith("/") or target.startswith("//"):
        return None
    return target


def register_routes(app: Flask) -> None:
    @app.context_processor
    def inject_globals():
        return {
            "site_name": SITE_NAME,
            "boards": BOARDS,
            "active_board": None,
        }

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}, 200

    @app.get("/")
    def index():
        db = get_db()
        counts = {
            row["board_id"]: row["total"]
            for row in db.execute(
                "SELECT board_id, COUNT(*) AS total FROM posts GROUP BY board_id"
            )
        }
        recent = db.execute(
            """
            SELECT p.id, p.board_id, p.title, p.created_at, u.nickname
            FROM posts p JOIN users u ON u.id = p.user_id
            ORDER BY p.id DESC LIMIT 6
            """
        ).fetchall()
        return render_template(
            "index.html",
            title=SITE_NAME,
            counts=counts,
            recent=recent,
        )

    @app.get("/b/<board_id>")
    def board_list(board_id: str):
        board = board_or_404(board_id)
        db = get_db()
        total = db.execute(
            "SELECT COUNT(*) AS c FROM posts WHERE board_id = ?", (board_id,)
        ).fetchone()["c"]
        total_pages = max(1, math.ceil(total / PER_PAGE))
        try:
            page = max(1, int(request.args.get("page", 1)))
        except ValueError:
            page = 1
        page = min(page, total_pages)
        posts = db.execute(
            """
            SELECT p.id, p.title, p.created_at, p.updated_at, u.nickname
            FROM posts p JOIN users u ON u.id = p.user_id
            WHERE p.board_id = ?
            ORDER BY p.id DESC LIMIT ? OFFSET ?
            """,
            (board_id, PER_PAGE, (page - 1) * PER_PAGE),
        ).fetchall()
        return render_template(
            "board.html",
            active_board=board_id,
            board_id=board_id,
            board=board,
            title=f"{board['name']} · {SITE_NAME}",
            posts=posts,
            total=total,
            page=page,
            total_pages=total_pages,
            per_page=PER_PAGE,
        )

    @app.route("/b/<board_id>/new", methods=["GET", "POST"])
    @login_required
    def post_new(board_id: str):
        board = board_or_404(board_id)
        form = {"title": "", "content": ""}
        if request.method == "POST":
            form["title"] = (request.form.get("title") or "").strip()
            form["content"] = (request.form.get("content") or "").strip()
            error = validate_post(form)
            if error:
                flash(error, "error")
            else:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                db = get_db()
                cur = db.execute(
                    """
                    INSERT INTO posts (board_id, user_id, title, content, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (board_id, g.user["id"], form["title"], form["content"], now, now),
                )
                db.commit()
                flash("글을 등록했습니다.", "success")
                return redirect(url_for("post_detail", board_id=board_id, post_id=cur.lastrowid))
        return render_template(
            "post_form.html",
            active_board=board_id,
            board_id=board_id,
            board=board,
            title=f"글쓰기 · {board['name']} · {SITE_NAME}",
            mode="new",
            post=None,
            form=form,
        )

    @app.get("/b/<board_id>/<int:post_id>")
    def post_detail(board_id: str, post_id: int):
        board = board_or_404(board_id)
        post = fetch_post(board_id, post_id)
        return render_template(
            "post_detail.html",
            active_board=board_id,
            board_id=board_id,
            board=board,
            post=post,
            title=f"{post['title']} · {board['name']} · {SITE_NAME}",
        )

    @app.route("/b/<board_id>/<int:post_id>/edit", methods=["GET", "POST"])
    @login_required
    def post_edit(board_id: str, post_id: int):
        board = board_or_404(board_id)
        post = fetch_post(board_id, post_id)
        if post["user_id"] != g.user["id"]:
            abort(403)
        form = {"title": post["title"], "content": post["content"]}
        if request.method == "POST":
            form["title"] = (request.form.get("title") or "").strip()
            form["content"] = (request.form.get("content") or "").strip()
            error = validate_post(form)
            if error:
                flash(error, "error")
            else:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                db = get_db()
                db.execute(
                    "UPDATE posts SET title = ?, content = ?, updated_at = ? WHERE id = ?",
                    (form["title"], form["content"], now, post_id),
                )
                db.commit()
                flash("글을 수정했습니다.", "success")
                return redirect(url_for("post_detail", board_id=board_id, post_id=post_id))
        return render_template(
            "post_form.html",
            active_board=board_id,
            board_id=board_id,
            board=board,
            title=f"글 수정 · {board['name']} · {SITE_NAME}",
            mode="edit",
            post=post,
            form=form,
        )

    @app.post("/b/<board_id>/<int:post_id>/delete")
    @login_required
    def post_delete(board_id: str, post_id: int):
        board_or_404(board_id)
        post = fetch_post(board_id, post_id)
        if post["user_id"] != g.user["id"]:
            abort(403)
        db = get_db()
        db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        db.commit()
        flash("글을 삭제했습니다.", "success")
        return redirect(url_for("board_list", board_id=board_id))

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if g.user is not None:
            return redirect(url_for("index"))
        form = {"username": "", "nickname": ""}
        if request.method == "POST":
            form["username"] = (request.form.get("username") or "").strip()
            form["nickname"] = (request.form.get("nickname") or "").strip()
            password = request.form.get("password") or ""
            password_confirm = request.form.get("password_confirm") or ""

            error = validate_signup(form, password, password_confirm)
            if error is None:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                db = get_db()
                try:
                    cur = db.execute(
                        """
                        INSERT INTO users (username, nickname, password_hash, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            form["username"],
                            form["nickname"] or form["username"],
                            generate_password_hash(password),
                            now,
                        ),
                    )
                    db.commit()
                except sqlite3.IntegrityError:
                    error = "이미 사용 중인 아이디입니다."
                else:
                    session.clear()
                    session["user_id"] = cur.lastrowid
                    session.permanent = True
                    csrf_token()
                    flash("회원가입이 완료되었습니다. 환영합니다.", "success")
                    return redirect(url_for("index"))
            flash(error, "error")
        return render_template(
            "auth.html",
            mode="signup",
            title=f"회원가입 · {SITE_NAME}",
            form=form,
        )

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user is not None:
            return redirect(url_for("index"))
        form = {"username": ""}
        next_url = safe_next(request.args.get("next") or request.form.get("next"))
        if request.method == "POST":
            form["username"] = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""
            user = get_db().execute(
                "SELECT * FROM users WHERE username = ?", (form["username"],)
            ).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                flash("아이디 또는 비밀번호가 올바르지 않습니다.", "error")
            else:
                session.clear()
                session["user_id"] = user["id"]
                session.permanent = True
                csrf_token()
                flash(f"{user['nickname']}님, 반갑습니다.", "success")
                return redirect(next_url or url_for("index"))
        return render_template(
            "auth.html",
            mode="login",
            title=f"로그인 · {SITE_NAME}",
            form=form,
            next_url=next_url or "",
        )

    @app.post("/logout")
    def logout():
        session.clear()
        flash("로그아웃했습니다.", "info")
        return redirect(url_for("index"))


def validate_post(form: dict) -> str | None:
    if not form["title"]:
        return "제목을 입력해 주세요."
    if len(form["title"]) > TITLE_MAX:
        return f"제목은 {TITLE_MAX}자까지 쓸 수 있습니다."
    if not form["content"]:
        return "내용을 입력해 주세요."
    if len(form["content"]) > CONTENT_MAX:
        return f"내용은 {CONTENT_MAX}자까지 쓸 수 있습니다."
    return None


def validate_signup(form: dict, password: str, password_confirm: str) -> str | None:
    if not form["username"]:
        return "아이디를 입력해 주세요."
    if not USERNAME_RE.match(form["username"]):
        return "아이디는 영문·숫자·밑줄(_)로 3~20자여야 합니다."
    if len(form["nickname"]) > 20:
        return "닉네임은 20자까지 쓸 수 있습니다."
    if len(password) < 8:
        return "비밀번호는 8자 이상으로 정해 주세요."
    if len(password) > 128:
        return "비밀번호가 너무 깁니다."
    if password != password_confirm:
        return "비밀번호 확인이 일치하지 않습니다."
    return None


def fetch_post(board_id: str, post_id: int) -> sqlite3.Row:
    post = get_db().execute(
        """
        SELECT p.*, u.nickname, u.username
        FROM posts p JOIN users u ON u.id = p.user_id
        WHERE p.id = ? AND p.board_id = ?
        """,
        (post_id, board_id),
    ).fetchone()
    if post is None:
        abort(404)
    return post


def register_errors(app: Flask) -> None:
    @app.errorhandler(400)
    def bad_request(error):  # noqa: ANN001
        return render_template(
            "error.html", code=400, message=getattr(error, "description", "잘못된 요청입니다."), title="잘못된 요청"
        ), 400

    @app.errorhandler(403)
    def forbidden(error):  # noqa: ANN001
        return render_template(
            "error.html", code=403, message="이 글을 고칠 권한이 없습니다.", title="권한 없음"
        ), 403

    @app.errorhandler(404)
    def not_found(error):  # noqa: ANN001
        return render_template(
            "error.html", code=404, message="찾으시는 페이지가 없습니다.", title="페이지 없음"
        ), 404

    @app.errorhandler(413)
    def too_large(error):  # noqa: ANN001
        return render_template(
            "error.html", code=413, message="보낸 내용이 너무 큽니다.", title="요청이 너무 큼"
        ), 413


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(
        host="0.0.0.0",
        port=port,
        debug=_env_flag("FLASK_DEBUG"),
    )

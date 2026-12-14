"""커뮤니티 게시판 자동 테스트.

실행: 프로젝트 폴더에서 `python -m unittest discover -s tests -v`
필요한 추가 패키지 없이 표준 라이브러리 unittest로만 돌아간다.
"""

import os
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone

# app 모듈은 import 시점에 기본 DB를 만든다. 테스트가 작업 폴더를 더럽히지 않도록
# 임시 경로와 임시 키를 먼저 지정한다.
_IMPORT_TMP = tempfile.mkdtemp(prefix="board-import-")
os.environ.setdefault("DATABASE_PATH", os.path.join(_IMPORT_TMP, "app.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app import create_app  # noqa: E402

CSRF_RE = re.compile(r'name="_csrf" value="([^"]+)"')


class BoardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="board-test-")
        self.db_path = os.path.join(self.tmp, "app.db")
        self.app = create_app(self.db_path)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def tearDown(self):
        for root, _dirs, files in os.walk(self.tmp, topdown=False):
            for name in files:
                os.unlink(os.path.join(root, name))
            for name in _dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(self.tmp)

    # -- 도우미 ---------------------------------------------------------
    def csrf(self, client, path="/"):
        resp = client.get(path)
        self.assertEqual(resp.status_code, 200, f"GET {path} 실패")
        match = CSRF_RE.search(resp.get_data(as_text=True))
        self.assertIsNotNone(match, f"{path} 페이지에 CSRF 토큰이 없습니다")
        return match.group(1)

    def signup(self, client=None, username="tester", password="password123", nickname="테스터"):
        client = client or self.client
        token = self.csrf(client, "/signup")
        return client.post(
            "/signup",
            data={
                "_csrf": token,
                "username": username,
                "nickname": nickname,
                "password": password,
                "password_confirm": password,
            },
            follow_redirects=False,
        )

    def login(self, client=None, username="tester", password="password123"):
        client = client or self.client
        token = self.csrf(client, "/login")
        return client.post(
            "/login",
            data={"_csrf": token, "username": username, "password": password},
            follow_redirects=False,
        )

    def create_post(self, client=None, board="free", title="첫 글", content="본문입니다."):
        client = client or self.client
        token = self.csrf(client, f"/b/{board}/new")
        return client.post(
            f"/b/{board}/new",
            data={"_csrf": token, "title": title, "content": content},
            follow_redirects=False,
        )

    def text(self, resp):
        return resp.get_data(as_text=True)

    # -- 기본 화면 ------------------------------------------------------
    def test_homepage_loads(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        body = self.text(resp)
        self.assertIn("커뮤니티 게시판", body)
        self.assertIn("공지 게시판", body)
        self.assertIn("질문 게시판", body)
        self.assertIn("자유 게시판", body)
        self.assertIn("아직 올라온 글이 없습니다.", body)

    def test_three_boards_start_empty(self):
        for board, name in (("notice", "공지 게시판"), ("qna", "질문 게시판"), ("free", "자유 게시판")):
            with self.subTest(board=board):
                resp = self.client.get(f"/b/{board}")
                self.assertEqual(resp.status_code, 200)
                body = self.text(resp)
                self.assertIn(name, body)
                self.assertIn("아직 등록된 글이 없습니다.", body)
                self.assertIn("첫 글 쓰기", body)

        # 홈의 게시판 카드도 모두 '새 게시판' 상태여야 한다.
        self.assertIn("새 게시판", self.text(self.client.get("/")))

    def test_health_and_404(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/b/unknown").status_code, 404)
        self.assertEqual(self.client.get("/b/free/999").status_code, 404)

    # -- 회원가입·로그인 -------------------------------------------------
    def test_signup_logs_in_and_shows_nickname(self):
        resp = self.signup()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers["Location"], "/")

        home = self.client.get("/")
        self.assertIn("테스터", self.text(home))

        # 아이디는 대소문자 구분 없이 중복을 막는다.
        other = self.app.test_client()
        dup = self.signup(other, username="TESTER", nickname="다른이름")
        self.assertEqual(dup.status_code, 200)
        self.assertIn("이미 사용 중인 아이디입니다.", self.text(dup))

    def test_signup_validation(self):
        short = self.signup(username="tester", password="short")
        self.assertIn("비밀번호는 8자 이상", self.text(short))

        token = self.csrf(self.app.test_client(), "/signup")
        client = self.app.test_client()
        token = self.csrf(client, "/signup")
        bad_name = client.post(
            "/signup",
            data={
                "_csrf": token,
                "username": "한글아이디",
                "nickname": "",
                "password": "password123",
                "password_confirm": "password123",
            },
        )
        self.assertIn("영문·숫자·밑줄", self.text(bad_name))

        mismatch = client.post(
            "/signup",
            data={
                "_csrf": token,
                "username": "tester2",
                "nickname": "",
                "password": "password123",
                "password_confirm": "password124",
            },
        )
        self.assertIn("비밀번호 확인이 일치하지 않습니다.", self.text(mismatch))

    def test_login_and_logout(self):
        self.signup()
        token = self.csrf(self.client, "/")
        logout = self.client.post("/logout", data={"_csrf": token}, follow_redirects=True)
        self.assertEqual(logout.status_code, 200)
        self.assertIn("로그아웃했습니다.", self.text(logout))

        wrong = self.login(password="wrong-password")
        self.assertEqual(wrong.status_code, 200)
        self.assertIn("아이디 또는 비밀번호가 올바르지 않습니다.", self.text(wrong))

        ok = self.login()
        self.assertEqual(ok.status_code, 302)

        home = self.text(self.client.get("/"))
        self.assertIn("테스터", home)
        self.assertNotIn("회원가입</a>", home)

    def test_login_returns_to_requested_page(self):
        self.signup()
        token = self.csrf(self.client, "/")
        self.client.post("/logout", data={"_csrf": token})

        client = self.app.test_client()
        guarded = client.get("/b/qna/new", follow_redirects=False)
        self.assertEqual(guarded.status_code, 302)
        self.assertIn("/login", guarded.headers["Location"])

        token = self.csrf(client, "/login")
        resp = client.post(
            "/login",
            data={
                "_csrf": token,
                "username": "tester",
                "password": "password123",
                "next": "/b/qna/new",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers["Location"], "/b/qna/new")

    # -- 글쓰기 권한 -----------------------------------------------------
    def test_anonymous_is_redirected_to_login(self):
        resp = self.client.get("/b/free/new", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp.headers["Location"])

        # 토큰 없이 POST하면 CSRF 검사에서 먼저 막힌다.
        posted = self.client.post("/b/free/new", data={"title": "몰래", "content": "글"})
        self.assertEqual(posted.status_code, 400)

    # -- 글 작성·조회·수정·삭제 ------------------------------------------
    def test_post_crud(self):
        self.signup()

        created = self.create_post(board="free", title="안녕하세요", content="첫 글입니다.\n반갑습니다.")
        self.assertEqual(created.status_code, 302)
        location = created.headers["Location"]
        self.assertRegex(location, r"^/b/free/\d+$")

        detail = self.client.get(location)
        self.assertEqual(detail.status_code, 200)
        body = self.text(detail)
        self.assertIn("안녕하세요", body)
        self.assertIn("첫 글입니다.", body)
        self.assertIn("테스터", body)

        listing = self.text(self.client.get("/b/free"))
        self.assertIn("안녕하세요", listing)
        self.assertNotIn("아직 등록된 글이 없습니다.", listing)

        # 홈 카드에 글 수가 반영된다.
        self.assertIn("글 1개", self.text(self.client.get("/")))

        post_id = location.rsplit("/", 1)[-1]
        token = self.csrf(self.client, f"/b/free/{post_id}/edit")
        edited = self.client.post(
            f"/b/free/{post_id}/edit",
            data={"_csrf": token, "title": "제목 고침", "content": "내용도 고쳤습니다."},
            follow_redirects=False,
        )
        self.assertEqual(edited.status_code, 302)
        detail = self.text(self.client.get(location))
        self.assertIn("제목 고침", detail)
        self.assertIn("내용도 고쳤습니다.", detail)
        self.assertIn("수정", detail)

        token = self.csrf(self.client, location)
        deleted = self.client.post(
            f"/b/free/{post_id}/delete", data={"_csrf": token}, follow_redirects=False
        )
        self.assertEqual(deleted.status_code, 302)
        self.assertEqual(deleted.headers["Location"], "/b/free")

        after = self.text(self.client.get("/b/free"))
        self.assertIn("아직 등록된 글이 없습니다.", after)
        self.assertEqual(self.client.get(location).status_code, 404)

    def test_only_author_can_edit_or_delete(self):
        self.signup()
        created = self.create_post(title="내 글", content="내용")
        location = created.headers["Location"]
        post_id = location.rsplit("/", 1)[-1]

        other = self.app.test_client()
        self.signup(other, username="other1", nickname="다른사람")

        self.assertEqual(other.get(f"/b/free/{post_id}/edit").status_code, 403)
        token = self.csrf(other, "/b/free")
        resp = other.post(f"/b/free/{post_id}/delete", data={"_csrf": token})
        self.assertEqual(resp.status_code, 403)

        # 글이 그대로 남아 있다.
        self.assertEqual(self.client.get(location).status_code, 200)

    def test_post_validation(self):
        self.signup()
        token = self.csrf(self.client, "/b/notice/new")
        blank = self.client.post(
            "/b/notice/new", data={"_csrf": token, "title": "  ", "content": "  "}
        )
        self.assertEqual(blank.status_code, 200)
        self.assertIn("제목을 입력해 주세요.", self.text(blank))

        long_title = "가" * 101
        token = self.csrf(self.client, "/b/notice/new")
        too_long = self.client.post(
            "/b/notice/new", data={"_csrf": token, "title": long_title, "content": "내용"}
        )
        self.assertIn("제목은 100자까지 쓸 수 있습니다.", self.text(too_long))

    def test_post_text_is_escaped(self):
        self.signup()
        payload = '<script>alert("x")</script>'
        created = self.create_post(board="qna", title=payload, content=payload)
        detail = self.text(self.client.get(created.headers["Location"]))
        self.assertNotIn("<script>alert", detail)
        self.assertIn("&lt;script&gt;", detail)

    def test_pagination_splits_posts(self):
        self.signup()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn = sqlite3.connect(self.db_path)
        try:
            user_id = conn.execute("SELECT id FROM users").fetchone()[0]
            conn.executemany(
                "INSERT INTO posts (board_id, user_id, title, content, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [("free", user_id, f"글 {i:02d}", "본문", now, now) for i in range(1, 14)],
            )
            conn.commit()
        finally:
            conn.close()

        first = self.text(self.client.get("/b/free"))
        self.assertIn("글 13", first)
        self.assertIn("글 02", first)
        self.assertNotIn("글 01", first)
        self.assertIn("1 / 2", first)

        second = self.text(self.client.get("/b/free?page=2"))
        self.assertIn("글 01", second)
        self.assertNotIn("글 13", second)


if __name__ == "__main__":
    unittest.main(verbosity=2)

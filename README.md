# 커뮤니티 게시판

회원가입·로그인과 공지/질문/자유 게시판 3개를 갖춘 작은 커뮤니티 웹앱입니다.
Flask + SQLite로 만들어져 무료 클라우드 호스팅(Render)에 그대로 올릴 수 있습니다.

## 기능

- **회원가입 / 로그인 / 로그아웃** — 비밀번호는 `werkzeug.security`로 해시해 저장하고, 로그인 상태는 서명된 세션 쿠키로 유지합니다.
- **게시판 3개** — 공지(`notice`), 질문(`qna`), 자유(`free`). 처음에는 모두 빈 상태로 시작합니다.
- **글 목록 · 상세 · 작성 · 수정 · 삭제** — 목록은 최신순 12개씩 페이지로 나뉘고, 빈 게시판은 안내 문구와 글쓰기 버튼을 보여 줍니다.
- **권한** — 로그인하지 않으면 글쓰기 화면에서 로그인으로 안내하고, 수정·삭제는 글쓴이만 할 수 있습니다.
- **모바일 대응** — 휴대폰과 데스크톱 모두에서 읽기 편한 회색·흰색 톤의 화면.

## 폴더 구조

```
community-board/
├── app.py                 # Flask 앱 (라우트·DB·보안)
├── requirements.txt       # Flask, Werkzeug, gunicorn
├── Procfile               # gunicorn 실행 명령
├── render.yaml            # Render Blueprint (자동 배포 설정)
├── runtime.txt            # Python 3.12.6
├── .gitignore
├── templates/
│   ├── base.html          # 머리말·꼬리말·알림
│   ├── index.html         # 홈 (게시판 카드 + 최근 글)
│   ├── board.html         # 게시판 글 목록
│   ├── post_detail.html   # 글 상세
│   ├── post_form.html     # 글쓰기·수정
│   ├── auth.html          # 로그인·회원가입
│   └── error.html         # 400·403·404·413
├── static/
│   └── style.css
└── tests/
    └── test_app.py        # 표준 라이브러리 unittest 13개
```

## 로컬에서 실행

```bash
cd community-board
python3 -m venv .venv
source .venv/bin/activate          # Windows는 .venv\Scripts\activate
pip install -r requirements.txt
python app.py                      # http://127.0.0.1:5000
```

첫 실행 시 `app.db`가 자동으로 만들어지고 테이블이 준비됩니다.
다른 곳에 DB를 두고 싶으면 `DATABASE_PATH=/경로/app.db python app.py`처럼 지정합니다.

## 테스트

```bash
python -m unittest discover -s tests -v
```

확인하는 내용: 홈·게시판 3개가 처음에 비어 있는지, 회원가입·중복 아이디·비밀번호 검증, 로그인·로그아웃,
로그인 후 원래 가려던 화면으로 돌아오는지, 비로그인 글쓰기 차단, 글 작성·조회·수정·삭제,
남의 글 수정·삭제 차단(403), CSRF 토큰 없는 요청 차단(400), HTML 이스케이프, 페이지 나눔.

## Render에 배포

### 방법 A — Blueprint (가장 간단)

1. 이 폴더를 GitHub 저장소에 올립니다.
2. Render 대시보드 → **New → Blueprint** → 저장소 선택 → **Apply**.
3. `render.yaml`이 서비스를 만들고 `SECRET_KEY`도 자동 생성합니다.
4. 배포가 끝나면 `https://community-board-xxxx.onrender.com` 주소가 생깁니다.

### 방법 B — 수동으로 Web Service 만들기

| 항목 | 값 |
| --- | --- |
| Runtime | Python 3 |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60` |
| Health Check Path | `/healthz` |

환경변수는 Environment 탭에서 넣습니다.

| 이름 | 필수 | 설명 |
| --- | --- | --- |
| `SECRET_KEY` | 운영 시 필수 | 세션 쿠키 서명 키. 길고 무작위인 값(예: `python -c "import secrets;print(secrets.token_hex(32))"`). 없으면 재시작 때마다 로그인이 풀립니다. |
| `DATABASE_PATH` | 선택 | SQLite 파일 경로. 기본값은 앱 폴더의 `app.db`. |
| `SITE_NAME` | 선택 | 화면에 보이는 사이트 이름. 기본값 `커뮤니티 게시판`. |
| `COOKIE_SECURE` | 선택 | `1`이면 세션 쿠키를 https에서만 보냅니다(Render에서는 자동 적용). |
| `PYTHON_VERSION` | 선택 | 예: `3.12.6` (`runtime.txt`와 같은 값). |

### 무료 플랜에서 꼭 알아 둘 점

무료 플랜은 **디스크를 붙일 수 없어** `DATABASE_PATH`가 가리키는 SQLite 파일이
재배포·재시작 때 초기화될 수 있습니다. 그러면 가입한 계정과 글이 사라집니다.
글이 오래 남아야 한다면 Render **Starter 플랜 + Persistent Disk**를 쓰고
`render.yaml`의 `disks` 주석을 풀거나, 대시보드에서 디스크를 `/var/data`에 붙인 뒤
`DATABASE_PATH=/var/data/app.db`로 지정하세요.
무료 플랜에서도 잠시 써 보는 용도로는 충분합니다.

### 백업

```bash
sqlite3 app.db ".backup backup-$(date +%Y%m%d).db"
```

## 보안 메모

- 비밀번호는 평문으로 저장하지 않고 `generate_password_hash`(scrypt) 결과만 저장합니다.
- 모든 POST 요청(글쓰기·수정·삭제·로그인·로그아웃)은 세션의 CSRF 토큰을 검사합니다.
- 세션 쿠키는 `HttpOnly`, `SameSite=Lax`, https 환경에서는 `Secure`.
- 화면 출력은 Jinja2 자동 이스케이프를 거치므로 글에 HTML을 넣어도 코드로 실행되지 않습니다.

## 다음에 붙이면 좋은 것

- 공지 게시판은 지금 모든 로그인 사용자가 쓸 수 있습니다. 운영자만 쓰게 하려면 `users`에 `is_admin` 열을 더하고 `post_new`에서 검사하면 됩니다.
- 비밀번호 재설정(메일 발송), 글 검색, 댓글, 신고·차단, 가입 시 이메일 인증.
- SQLite 대신 PostgreSQL로 옮기면 여러 명이 동시에 써도 안전합니다(Render Postgres 무료 티어).

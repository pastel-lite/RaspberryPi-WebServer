"""Reset a local account password from the Raspberry Pi terminal."""
import argparse
import getpass
import secrets
import sqlite3
from pathlib import Path
from app import Freezer

parser = argparse.ArgumentParser(description="로컬 계정의 비밀번호를 재설정합니다.")
parser.add_argument("username", help="계정 아이디")
parser.add_argument("--database", default=str(Path(__file__).resolve().parent / "data" / "icecream.db"))
args = parser.parse_args()
password = getpass.getpass("새 비밀번호 (8~128자): ")
if len(password) < 8 or len(password) > 128:
    raise SystemExit("비밀번호는 8~128자로 입력해주세요.")
if getpass.getpass("새 비밀번호 확인: ") != password:
    raise SystemExit("비밀번호가 일치하지 않습니다.")
salt = secrets.token_hex(16)
with sqlite3.connect(args.database) as db:
    row = db.execute("SELECT id FROM users WHERE username=?", (args.username.strip().lower(),)).fetchone()
    if not row:
        raise SystemExit("해당 아이디를 찾을 수 없습니다.")
    db.execute("UPDATE users SET salt=?, password_hash=? WHERE id=?", (salt, Freezer.password_hash(password, salt), row[0]))
    db.execute("DELETE FROM sessions WHERE user_id=?", (row[0],))
print("비밀번호가 변경되었고 기존 로그인 세션이 종료되었습니다.")

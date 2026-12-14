"""냉동고 웹 화면. Python 표준 라이브러리만 사용한다."""
import argparse
import hashlib
import hmac
import secrets
import subprocess
import os
import logging
from http.cookies import SimpleCookie
import json
import math
import mimetypes
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import re

ROOT = Path(__file__).resolve().parent
DEFAULTS = {"name": "매장 냉동고 01", "min_temp": -22, "max_temp": -15,
            "door_delay": 120, "temp_delay": 120, "stale_after": 15}


class Freezer:
    def __init__(self, database, live=False, sensor_root=None, door_gpio=None, push_enabled=False):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.login_lock = threading.Lock()
        self.login_failures = {}
        self.sensor_root = Path(sensor_root or "/sys/bus/w1/devices")
        self.door_gpio = door_gpio
        self.pairing_file = self.database.parent / "pairing-code"
        if not self.pairing_file.exists():
            try:
                fd = os.open(str(self.pairing_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f: f.write(secrets.token_urlsafe(18))
            except FileExistsError:
                pass
        self.mode = "live" if live else "demo"
        self.scenario = "normal"
        self.error = None
        self.last_sample = None
        self.last_good = None
        self.door = None
        self.conditions = {}
        self.stop = threading.Event()
        self.push = None
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS readings (
                  id INTEGER PRIMARY KEY, source TEXT NOT NULL, at REAL NOT NULL,
                  temperature REAL, door TEXT);
                CREATE INDEX IF NOT EXISTS reading_time ON readings(source,at);
                CREATE TABLE IF NOT EXISTS events (
                  id INTEGER PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL,
                  started REAL NOT NULL, alerted REAL NOT NULL, acknowledged REAL, resolved REAL);
            """)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pending_conditions (source TEXT NOT NULL, kind TEXT NOT NULL, started REAL NOT NULL, last_seen REAL NOT NULL, PRIMARY KEY(source,kind));
                CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt TEXT NOT NULL, password_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS stores (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS devices (id INTEGER PRIMARY KEY CHECK(id=1), user_id INTEGER NOT NULL, store_id INTEGER NOT NULL, name TEXT NOT NULL);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(events)")}
            if "settings_snapshot" not in columns:
                db.execute("ALTER TABLE events ADD COLUMN settings_snapshot TEXT")
            row = db.execute("SELECT body FROM settings WHERE id=1").fetchone()
            self.settings = {**DEFAULTS, **(json.loads(row[0]) if row else {})}
            db.execute("INSERT OR IGNORE INTO settings VALUES (1,?)", (json.dumps(self.settings),))
        if push_enabled:
            from push_service import PushService
            self.push = PushService(self)
        self.seed_demo()
        self.restore_latest()
        with self.db() as db:
            for row in db.execute("SELECT kind,started,last_seen FROM pending_conditions WHERE source=?", (self.mode,)):
                if 0 <= time.time() - row["last_seen"] <= self.settings["stale_after"]:
                    self.conditions[row["kind"]] = row["started"]
        self.sample()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def seed_demo(self):
        with self.db() as db:
            if db.execute("SELECT 1 FROM readings WHERE source='demo' LIMIT 1").fetchone():
                return
            now = time.time()
            for i in range(61):
                age = 1800 - i * 30
                opened = 720 <= age <= 1200
                if opened:
                    temp = -18.4 + (1200 - age) / 480 * 6.5
                elif 420 < age < 720:
                    temp = -11.9 - (720 - age) / 300 * 6.5
                else:
                    temp = -18.4 + math.sin(i * .4) * .15
                db.execute("INSERT INTO readings(source,at,temperature,door) VALUES('demo',?,?,?)",
                           (now-age, temp, "open" if opened else "closed"))
            db.execute("INSERT INTO events(source,kind,started,alerted,acknowledged,resolved,settings_snapshot) VALUES('demo','door',?,?,?,?,?)",
                       (now-1200, now-1080, now-1030, now-720, json.dumps(self.settings)))

    def restore_latest(self):
        self.last_sample = self.last_good = None
        with self.db() as db:
            row = db.execute("SELECT at,temperature FROM readings WHERE source=? AND temperature IS NOT NULL ORDER BY at DESC LIMIT 1", (self.mode,)).fetchone()
            if row:
                self.last_good = dict(row)

    def read_sensor(self):
        sensors = sorted(self.sensor_root.glob("28-*/w1_slave"))
        if not sensors:
            raise OSError("온도 센서가 연결되지 않았어요")
        lines = sensors[0].read_text().splitlines()
        if len(lines) < 2 or not lines[0].strip().endswith("YES") or "t=" not in lines[1]:
            raise ValueError("센서 응답을 확인할 수 없어요")
        value = int(lines[1].split("t=", 1)[1]) / 1000
        if not -55 <= value <= 125:
            raise ValueError("센서 측정 범위를 벗어났어요")
        return value

    def read_door(self):
        if self.door_gpio is None: return None
        try:
            result = subprocess.run(["sudo", "-n", "gpioget", "-B", "pull-up", "gpiochip0", str(self.door_gpio)], capture_output=True, text=True, timeout=2, check=True)
            return {"0": "closed", "1": "open"}.get(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            return None

    def sample(self):
        with self.lock:
            now = time.time()
            self.door = self.read_door() if self.mode == "live" else ("open" if self.scenario == "door" else "closed")
            try:
                if self.mode == "live":
                    value = self.read_sensor()
                elif self.scenario == "offline":
                    raise OSError("예시 센서의 연결을 끊었어요")
                else:
                    base = -10.8 if self.scenario == "hot" else (-13.2 if self.scenario == "door" else -18.4)
                    value = round(base + math.sin(now / 23) * .14, 3)
                self.error = None
                self.last_good = {"at": now, "temperature": value}
            except (OSError, ValueError) as error:
                value = None
                self.error = str(error)
            self.last_sample = now
            with self.db() as db:
                db.execute("INSERT INTO readings(source,at,temperature,door) VALUES(?,?,?,?)", (self.mode, now, value, self.door))
                # 데이터 누락을 정상 복귀로 처리하지 않는다.
                active = {}
                if value is None:
                    self.conditions.pop("temperature", None)
                else:
                    active["temperature"] = value < self.settings["min_temp"] or value >= self.settings["max_temp"]
                if self.door is None:
                    self.conditions.pop("door", None)
                else:
                    active["door"] = self.door == "open"
                for kind, condition in active.items():
                    if condition:
                        started = self.conditions.setdefault(kind, now)
                        delay = self.settings["door_delay" if kind == "door" else "temp_delay"]
                        existing = db.execute("SELECT id FROM events WHERE source=? AND kind=? AND resolved IS NULL", (self.mode, kind)).fetchone()
                        if now-started >= delay and not existing:
                            event_id = db.execute("INSERT INTO events(source,kind,started,alerted,settings_snapshot) VALUES(?,?,?,?,?)", (self.mode, kind, started, now, json.dumps(self.settings))).lastrowid
                            if self.push: self.push.enqueue_event(db, event_id, kind)
                    else:
                        self.conditions.pop(kind, None)
                        db.execute("UPDATE events SET resolved=? WHERE source=? AND kind=? AND resolved IS NULL", (now, self.mode, kind))
                db.execute("DELETE FROM pending_conditions WHERE source=?", (self.mode,))
                for kind, started in self.conditions.items():
                    db.execute("INSERT INTO pending_conditions VALUES(?,?,?,?)", (self.mode, kind, started, now))

    def run(self):
        while not self.stop.wait(2):
            try:
                self.sample()
            except Exception:
                logging.exception("센서 측정 또는 기록 저장 실패; 다시 시도합니다")
                self.error = "측정값을 저장하거나 읽을 수 없어요"

    def status(self):
        with self.lock, self.db() as db:
            online = self.last_good is not None and time.time()-self.last_good["at"] <= self.settings["stale_after"]
            events = [dict(row) for row in db.execute("SELECT * FROM events WHERE source=? AND alerted>=? ORDER BY alerted DESC", (self.mode, time.time()-86400))]
            # 하루가 지난 경고도 아직 진행 중이면 현황에 유지한다.
            known = {event["id"] for event in events}
            for row in db.execute("SELECT * FROM events WHERE source=? AND resolved IS NULL ORDER BY alerted DESC", (self.mode,)):
                if row["id"] not in known:
                    events.append(dict(row))
            history = [dict(row) for row in db.execute("SELECT at,temperature,door FROM readings WHERE source=? AND at>=? ORDER BY at", (self.mode, time.time()-1800))]
            return {"mode": self.mode, "scenario": self.scenario, "online": online,
                    "temperature": self.last_good["temperature"] if self.last_good else None,
                    "received_at": self.last_good["at"] if self.last_good else None,
                    "door": self.door, "error": self.error,
                    "settings": self.settings, "events": events, "history": history,
                    "now": time.time()}

    def event_detail(self, event_id):
        """선택한 사건의 전후 5분을 같은 출처의 기록에서 조회한다."""
        with self.lock, self.db() as db:
            row = db.execute("SELECT * FROM events WHERE id=? AND source=?", (event_id, self.mode)).fetchone()
            if row is None:
                raise KeyError("선택한 데이터의 경고를 찾을 수 없어요")
            event = dict(row)
            now = time.time()
            start = max(0, event["started"]-300)
            end = min(now, event["resolved"]+300) if event["resolved"] else now
            snapshot = json.loads(event["settings_snapshot"]) if event["settings_snapshot"] else None
            settings = snapshot or self.settings
            gap_after = max(40 if event["source"] == "demo" else 10, settings["stale_after"])
            rows = db.execute("SELECT at,temperature,door FROM readings WHERE source=? AND at>=? AND at<=? ORDER BY at,id", (event["source"], start, end)).fetchall()
            points, gaps = [], []
            segment = 0
            previous = None
            missing_since = None
            invalid_count = 0
            for reading in rows:
                point = dict(reading)
                if point["temperature"] is None:
                    invalid_count += 1
                    if missing_since is None:
                        missing_since = previous["at"] if previous else point["at"]
                    continue
                if previous and (missing_since is not None or point["at"]-previous["at"] > gap_after):
                    gaps.append({"start": missing_since if missing_since is not None else previous["at"], "end": point["at"]})
                    segment += 1
                elif missing_since is not None:
                    gaps.append({"start": missing_since, "end": point["at"]})
                    segment += 1
                point["segment"] = segment
                points.append(point)
                previous = point
                missing_since = None
            if missing_since is not None:
                gaps.append({"start": missing_since, "end": end})
            elif previous and end-previous["at"] > gap_after:
                gaps.append({"start": previous["at"], "end": end})
            # 긴 기록은 최고·최저값과 단절 지점을 남기고 표시 점수를 줄인다.
            stride = max(1, math.ceil(len(points)/800))
            display = {}
            for offset in range(0, len(points), stride):
                chunk = points[offset:offset+stride]
                candidates = [chunk[0], chunk[-1], min(chunk, key=lambda p:p["temperature"]), max(chunk, key=lambda p:p["temperature"])]
                for index, point in enumerate(chunk):
                    if index == 0 or point["segment"] != chunk[index-1]["segment"]:
                        candidates.append(point)
                        if index:
                            candidates.append(chunk[index-1])
                for point in candidates:
                    display[point["at"]] = point
            return {"event": event, "mode": event["source"], "now": now,
                    "window": {"start": start, "end": end},
                    "settings": settings, "historical_settings": snapshot is not None,
                    "history": sorted(display.values(), key=lambda p:p["at"]), "gaps": gaps,
                    "summary": {"duration": (event["resolved"] or now)-event["started"],
                                "minimum": min((p["temperature"] for p in points), default=None),
                                "maximum": max((p["temperature"] for p in points), default=None),
                                "reading_count": len(points), "invalid_count": invalid_count}}

    def update(self, path, data):
        with self.lock:
            if path == "/api/settings":
                new = dict(self.settings)
                name = data.get("name")
                if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
                    raise ValueError("냉동고 이름을 1~40자로 입력해주세요")
                new["name"] = name.strip()
                for key in ("min_temp", "max_temp", "door_delay", "temp_delay", "stale_after"):
                    raw = data.get(key)
                    if isinstance(raw, bool):
                        raise ValueError("숫자를 입력해주세요")
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError("숫자를 입력해주세요")
                    new[key] = value
                if not -55 <= new["min_temp"] < new["max_temp"] <= 125:
                    raise ValueError("최저 온도는 최고 온도보다 낮아야 해요 (−55~125°C)")
                if not all(1 <= new[key] <= 86400 for key in ("door_delay", "temp_delay", "stale_after")):
                    raise ValueError("시간은 1~86400초로 입력해주세요")
                with self.db() as db:
                    db.execute("UPDATE settings SET body=? WHERE id=1", (json.dumps(new),))
                    db.execute("UPDATE devices SET name=? WHERE id=1", (new["name"],))
                if new["min_temp"] != self.settings["min_temp"] or new["max_temp"] != self.settings["max_temp"]:
                    self.conditions.pop("temperature", None)
                self.settings = new
            elif path == "/api/mode":
                mode = data.get("mode")
                if mode not in ("live", "demo"):
                    raise ValueError("데이터 모드를 확인해주세요")
                self.mode = mode
                self.scenario = "normal"
                self.error = None
                self.door = None
                self.conditions.clear()
                self.restore_latest()
            elif path == "/api/scenario":
                if self.mode != "demo":
                    raise ValueError("예시 데이터에서만 사용할 수 있어요")
                scenario = data.get("scenario")
                if scenario not in ("normal", "door", "hot", "offline"):
                    raise ValueError("상황을 확인해주세요")
                self.scenario = scenario
                # 예시 상황 버튼은 대기 시간이 지난 상태를 재현한다.
                if scenario in ("door", "hot"):
                    kind = "door" if scenario == "door" else "temperature"
                    delay = self.settings["door_delay" if kind == "door" else "temp_delay"]
                    self.conditions[kind] = time.time()-delay-1
            elif path == "/api/ack":
                event_id = data.get("id")
                with self.db() as db:
                    row = db.execute("SELECT id FROM events WHERE id=? AND source=?", (event_id, self.mode)).fetchone()
                    if row is None:
                        raise ValueError("경고를 찾을 수 없어요")
                    db.execute("UPDATE events SET acknowledged=COALESCE(acknowledged,?) WHERE id=?", (time.time(), event_id))
            else:
                raise ValueError("지원하지 않는 요청이에요")
            self.sample()
            return self.status()


    @staticmethod
    def password_hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310000).hex()

    def account(self, path, data, user_id=None):
        with self.lock, self.db() as db:
            if path in ("/api/signup", "/api/login"):
                username = data.get("username", "")
                password = data.get("password", "")
                if not isinstance(username, str): raise ValueError("아이디를 확인해주세요")
                username = username.strip().lower()
                if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username) or not isinstance(password, str) or not 8 <= len(password) <= 128:
                    raise ValueError("아이디는 영문·숫자와 . _ - 로 3~32자, 비밀번호는 8~128자로 입력해주세요")
                row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if path == "/api/signup":
                    if row: raise ValueError("이미 사용 중인 아이디예요")
                    salt = secrets.token_hex(16)
                    user_id = db.execute("INSERT INTO users(username,salt,password_hash) VALUES(?,?,?)", (username,salt,self.password_hash(password,salt))).lastrowid
                else:
                    if not row or not hmac.compare_digest(row["password_hash"], self.password_hash(password,row["salt"])):
                        raise ValueError("아이디 또는 비밀번호를 확인해주세요")
                    user_id = row["id"]
                token = secrets.token_urlsafe(32)
                db.execute("INSERT INTO sessions VALUES(?,?,?)", (hashlib.sha256(token.encode()).hexdigest(),user_id,time.time()+86400*7))
                return {"username":username}, token
            if path == "/api/stores":
                name = data.get("name", "")
                if not isinstance(name,str) or not 1 <= len(name.strip()) <= 40: raise ValueError("매장 이름은 1~40자로 입력해주세요")
                db.execute("INSERT INTO stores(user_id,name) VALUES(?,?)",(user_id,name.strip()))
            elif path in ("/api/store/rename", "/api/store/delete"):
                store = data.get("store_id")
                if not db.execute("SELECT 1 FROM stores WHERE id=? AND user_id=?", (store, user_id)).fetchone(): raise ValueError("매장을 찾을 수 없어요")
                if path.endswith("rename"):
                    name = data.get("name", "")
                    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40: raise ValueError("매장 이름은 1~40자로 입력해주세요")
                    db.execute("UPDATE stores SET name=? WHERE id=? AND user_id=?", (name.strip(), store, user_id))
                else:
                    if db.execute("SELECT 1 FROM devices WHERE store_id=?", (store,)).fetchone(): raise ValueError("냉동고가 등록된 매장은 삭제할 수 없어요")
                    db.execute("DELETE FROM stores WHERE id=? AND user_id=?", (store, user_id))
            elif path == "/api/device/move":
                store = data.get("store_id")
                if not db.execute("SELECT 1 FROM stores WHERE id=? AND user_id=?", (store, user_id)).fetchone(): raise ValueError("매장을 선택해주세요")
                if not db.execute("SELECT 1 FROM devices WHERE id=1 AND user_id=?", (user_id,)).fetchone(): raise ValueError("냉동고를 찾을 수 없어요")
                db.execute("UPDATE devices SET store_id=? WHERE id=1 AND user_id=?", (store, user_id))
            elif path == "/api/device":
                name, store = data.get("name", ""), data.get("store_id")
                if not isinstance(name,str) or not 1 <= len(name.strip()) <= 40: raise ValueError("냉동고 이름은 1~40자로 입력해주세요")
                if not db.execute("SELECT 1 FROM stores WHERE id=? AND user_id=?",(store,user_id)).fetchone(): raise ValueError("매장을 선택해주세요")
                if db.execute("SELECT 1 FROM devices WHERE id=1").fetchone(): raise ValueError("이 장비는 이미 등록되어 있어요")
                code = data.get("pairing_code", "")
                if not isinstance(code, str) or not hmac.compare_digest(code, self.pairing_file.read_text().strip()):
                    raise ValueError("장비 등록 코드를 확인해주세요")
                db.execute("INSERT INTO devices VALUES(1,?,?,?)",(user_id,store,name.strip()))
                self.settings["name"] = name.strip()
                db.execute("UPDATE settings SET body=? WHERE id=1", (json.dumps(self.settings),))
            return {}, None

    def user_for_token(self, token):
        if not token: return None
        with self.db() as db:
            row = db.execute("SELECT users.id,users.username FROM sessions JOIN users ON users.id=sessions.user_id WHERE token_hash=? AND expires>?", (hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
            return dict(row) if row else None

    def overview(self, user_id):
        with self.db() as db:
            stores = [dict(r) for r in db.execute("SELECT id,name FROM stores WHERE user_id=? ORDER BY id",(user_id,))]
            device = db.execute("SELECT id,store_id,name FROM devices WHERE user_id=?",(user_id,)).fetchone()
            return {"stores": stores, "device": dict(device) if device else None,
                    "device_available": not bool(db.execute("SELECT 1 FROM devices WHERE id=1").fetchone())}


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        def current_user(self):
            cookie = SimpleCookie()
            try: cookie.load(self.headers.get("Cookie", ""))
            except Exception: return None
            return app.user_for_token(cookie["session"].value if "session" in cookie else None)

        def json_response(self, status, data, cookie=None):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if cookie is not None: self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            user = self.current_user()
            if path == "/api/session":
                self.json_response(200, {"user": user})
                return
            if path.startswith("/api/") and not user:
                self.json_response(401, {"error": "로그인이 필요해요"})
                return
            if path == "/api/overview":
                self.json_response(200, app.overview(user["id"]))
                return
            if path.startswith("/api/") and not app.overview(user["id"])["device"]:
                self.json_response(403, {"error": "냉동고를 먼저 등록해주세요"})
                return
            if path == "/api/push/key":
                self.json_response(200, {"enabled": app.push is not None, "public_key": app.push.public_key if app.push else None})
                return
            if path == "/api/status":
                self.json_response(200, app.status())
                return
            event_match = re.fullmatch(r"/api/events/([0-9]+)", path)
            if event_match:
                try:
                    self.json_response(200, app.event_detail(int(event_match.group(1))))
                except KeyError as error:
                    self.json_response(404, {"error": error.args[0]})
                return
            files = {"/": "index.html", "/index.html": "index.html", "/style.css": "style.css", "/app.js": "app.js", "/sw.js": "sw.js"}
            if path not in files:
                self.send_error(404)
                return
            target = ROOT / "static" / files[path]
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", (mimetypes.guess_type(str(target))[0] or "text/plain")+"; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            # 같은 화면에서 보낸 요청만 상태를 변경할 수 있다.
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self.json_response(403, {"error": "다른 주소에서 보낸 요청이에요"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError("요청 크기를 확인해주세요")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("입력 형식을 확인해주세요")
                path = urlparse(self.path).path
                user = self.current_user()
                if path in ("/api/signup", "/api/login"):
                    address = self.client_address[0]
                    if path == "/api/login":
                        with app.login_lock:
                            failures = [t for t in app.login_failures.get(address, []) if t > time.time()-300]
                            app.login_failures[address] = failures
                            if len(failures) >= 5:
                                self.json_response(429, {"error": "로그인 시도가 많아요. 잠시 후 다시 시도해주세요"})
                                return
                    try:
                        result, token = app.account(path, data)
                    except ValueError:
                        if path == "/api/login":
                            with app.login_lock: app.login_failures.setdefault(address, []).append(time.time())
                        raise
                    if path == "/api/login":
                        with app.login_lock: app.login_failures.pop(address, None)
                    secure = "; Secure" if self.client_address[0] in ("127.0.0.1", "::1") and self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                    self.json_response(200, result, f"session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800{secure}")
                elif path == "/api/logout":
                    if user:
                        cookie = SimpleCookie(); cookie.load(self.headers.get("Cookie", ""))
                        if "session" in cookie:
                            with app.db() as db: db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(cookie["session"].value.encode()).hexdigest(),))
                    self.json_response(200, {}, "session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                elif not user:
                    self.json_response(401, {"error": "로그인이 필요해요"})
                elif path in ("/api/stores", "/api/device", "/api/device/move", "/api/store/rename", "/api/store/delete"):
                    app.account(path, data, user["id"])
                    self.json_response(200, app.overview(user["id"]))
                elif not app.overview(user["id"])["device"]:
                    self.json_response(403, {"error": "냉동고를 먼저 등록해주세요"})
                elif path in ("/api/push/subscribe", "/api/push/unsubscribe", "/api/push/test"):
                    if not app.push: raise ValueError("푸시 알림 서버가 아직 설정되지 않았어요")
                    if path.endswith("subscribe") and not path.endswith("unsubscribe"): app.push.subscribe(user["id"], data.get("subscription"))
                    elif path.endswith("unsubscribe"): app.push.unsubscribe(user["id"], data.get("endpoint", ""))
                    else: app.push.enqueue_test(user["id"], data.get("endpoint", ""))
                    self.json_response(200, {"ok": True})
                else:
                    self.json_response(200, app.update(path, data))
            except (ValueError, TypeError) as error:
                self.json_response(400, {"error": str(error)})

    return Handler


def main():
    parser = argparse.ArgumentParser(description="아이스크림을 지켜라! 웹 서버")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--live", action="store_true", help="실제 DS18B20 사용 (기본: 예시 데이터)")
    parser.add_argument("--database", default=str(ROOT / "data" / "icecream.db"))
    parser.add_argument("--door-gpio", type=int, help="문 센서 GPIO 번호 (BCM)")
    parser.add_argument("--push", action="store_true", help="Web Push 알림 활성화 (추가 패키지 필요)")
    args = parser.parse_args()
    app = Freezer(args.database, live=args.live, door_gpio=args.door_gpio, push_enabled=args.push)
    push_worker = None
    if app.push:
        push_worker = threading.Thread(target=app.push.run, daemon=True)
        push_worker.start()
    worker = threading.Thread(target=app.run, daemon=True)
    worker.start()
    server = ThreadingHTTPServer((args.host, args.port), handler(app))
    print(f"냉동고 웹 화면: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop.set()
        server.server_close()
        worker.join(timeout=3)
        if push_worker: push_worker.join(timeout=12)


if __name__ == "__main__":
    main()

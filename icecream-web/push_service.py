"""Optional Android Chrome Web Push delivery with a persistent retry queue."""
import base64
import json
import os
import time
from urllib.parse import urlparse
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import webpush, WebPushException

class PushService:
    def __init__(self, app):
        self.app = app
        self.key_path = app.database.parent / 'vapid-private.pem'
        if not self.key_path.exists():
            key = ec.generate_private_key(ec.SECP256R1())
            content = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            try:
                fd = os.open(str(self.key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as f: f.write(content)
            except FileExistsError:
                pass
        with open(self.key_path, 'rb') as f: private = serialization.load_pem_private_key(f.read(), password=None)
        public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.public_key = base64.urlsafe_b64encode(public).rstrip(b'=').decode('ascii')
        with self.app.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS push_subscriptions (endpoint TEXT PRIMARY KEY, user_id INTEGER NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS push_outbox (event_id INTEGER NOT NULL, endpoint TEXT NOT NULL, payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL, created REAL NOT NULL, PRIMARY KEY(event_id,endpoint));''')

    def subscribe(self, user_id, subscription):
        if not isinstance(subscription, dict): raise ValueError('알림 등록 정보를 확인해주세요')
        endpoint = subscription.get('endpoint', '')
        if not isinstance(endpoint, str): raise ValueError('알림 주소를 확인해주세요')
        parsed = urlparse(endpoint)
        if parsed.scheme != 'https' or parsed.hostname != 'fcm.googleapis.com' or parsed.port not in (None, 443) or parsed.username or parsed.password:
            raise ValueError('안드로이드 Chrome의 알림 주소가 필요해요')
        keys = subscription.get('keys')
        if not isinstance(keys, dict) or any(not isinstance(keys.get(k), str) or not 1 <= len(keys[k]) <= 512 for k in ('p256dh', 'auth')) or len(endpoint) > 2048:
            raise ValueError('알림 등록 정보를 확인해주세요')
        with self.app.db() as db:
            existing = db.execute('SELECT user_id FROM push_subscriptions WHERE endpoint=?', (endpoint,)).fetchone()
            if existing and existing['user_id'] != user_id: raise ValueError('이 기기는 다른 계정의 알림에 연결되어 있어요')
            db.execute('INSERT OR REPLACE INTO push_subscriptions VALUES(?,?,?)', (endpoint, user_id, json.dumps(subscription)))

    def unsubscribe(self, user_id, endpoint):
        with self.app.db() as db:
            db.execute('DELETE FROM push_outbox WHERE endpoint IN (SELECT endpoint FROM push_subscriptions WHERE endpoint=? AND user_id=?)', (endpoint, user_id))
            db.execute('DELETE FROM push_subscriptions WHERE endpoint=? AND user_id=?', (endpoint, user_id))

    def enqueue_event(self, db, event_id, kind):
        owner = db.execute('SELECT user_id FROM devices WHERE id=1').fetchone()
        if owner is None: return
        message = {'title': '냉동고 경고', 'body': '냉동고 문이 열려 있어요.' if kind == 'door' else '냉동고 온도를 확인해주세요.'}
        now = time.time()
        for sub in db.execute('SELECT endpoint FROM push_subscriptions WHERE user_id=?', (owner['user_id'],)).fetchall():
            db.execute('INSERT OR IGNORE INTO push_outbox(event_id,endpoint,payload,next_at,created) VALUES(?,?,?,?,?)', (event_id, sub['endpoint'], json.dumps(message, ensure_ascii=False), now, now))

    def enqueue_test(self, user_id, endpoint):
        with self.app.db() as db:
            if not db.execute('SELECT 1 FROM push_subscriptions WHERE user_id=? AND endpoint=?', (user_id, endpoint)).fetchone(): raise ValueError('이 기기의 알림을 먼저 켜주세요')
            now = time.time()
            db.execute('INSERT OR REPLACE INTO push_outbox(event_id,endpoint,payload,next_at,created) VALUES(0,?,?,?,?)', (endpoint, json.dumps({'title':'알림 연결 확인','body':'냉동고 알림이 연결되었어요.'}, ensure_ascii=False), now, now))

    def deliver_once(self):
        now = time.time()
        with self.app.db() as db:
            db.execute('DELETE FROM push_outbox WHERE created<?', (now-86400,))
            rows = db.execute('SELECT o.*,s.body FROM push_outbox o JOIN push_subscriptions s ON s.endpoint=o.endpoint WHERE o.next_at<=? ORDER BY o.created LIMIT 10', (now,)).fetchall()
        for row in rows:
            try:
                webpush(subscription_info=json.loads(row['body']), data=row['payload'], vapid_private_key=str(self.key_path), vapid_claims={'sub': os.environ.get('VAPID_SUBJECT', 'https://localhost')}, timeout=10, ttl=3600)
            except WebPushException as exc:
                status = exc.response.status_code if exc.response is not None else None
                with self.app.db() as db:
                    if status in (404, 410):
                        db.execute('DELETE FROM push_outbox WHERE endpoint=?', (row['endpoint'],)); db.execute('DELETE FROM push_subscriptions WHERE endpoint=?', (row['endpoint'],))
                    else:
                        db.execute('UPDATE push_outbox SET attempts=attempts+1,next_at=? WHERE event_id=? AND endpoint=?', (now+min(1800,30*(2**min(row['attempts'],6))),row['event_id'],row['endpoint']))
            except Exception:
                with self.app.db() as db:
                    db.execute('UPDATE push_outbox SET attempts=attempts+1,next_at=? WHERE event_id=? AND endpoint=?', (now+60,row['event_id'],row['endpoint']))
            else:
                with self.app.db() as db: db.execute('DELETE FROM push_outbox WHERE event_id=? AND endpoint=?', (row['event_id'],row['endpoint']))

    def run(self):
        while not self.app.stop.wait(5): self.deliver_once()

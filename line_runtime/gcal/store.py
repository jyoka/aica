"""カレンダーの接続と予定の案の置き場(data/calendar.db。SQLite)。

- connections: 人ごとに 1 行。リフレッシュトークンと本人のカレンダーのアドレスは、1 つにまとめて暗号化して置く
  (AES-256-GCM。鍵は環境変数 AICA_CALENDAR_TOKEN_KEY から HKDF で作る)。ユーザーIDを認証の対象(AAD)に入れるので、
  ほかの人の行に写しても開けない。アクセストークンは置かない(service がメモリに持つ)
- proposals: エージェントが出した予定の案と、その後(本人が承認したか、作れた予定の event ID)。
  状態は pending(本人の返事を待つ)→ creating → created か unknown(作れたか分からない)。やめたら rejected

消す(forget)は鍵が無くてもできる(鍵を外した後でも「すべて消す」で消えるように)。
ファイルが壊れて開けないときは、ファイルごと消して作り直す(reset_if_broken。中のトークンはもう読めず、残すと消したことにならない)。
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MIN_KEY_BYTES = 32  # AICA_CALENDAR_TOKEN_KEY の長さの下限(UTF-8 のバイト数。AICA_ID_KEY と同じ)
ACTIVE, EXPIRED = "active", "expired"  # 接続の状態。expired = Google がトークンを断った(つなぎ直しが要る。トークンは消してある)
PENDING, CREATING, CREATED, REJECTED, UNKNOWN = "pending", "creating", "created", "rejected", "unknown"

BROKEN = {sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT}

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    user_id TEXT PRIMARY KEY,
    secret BLOB,
    status TEXT NOT NULL,
    connected_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    location TEXT NOT NULL,
    status TEXT NOT NULL,
    event_id TEXT,
    untold INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS proposals_of_user ON proposals (user_id);
"""


class TokenBox:
    """接続の秘密(dict)を暗号化する。"""

    def __init__(self, key: str) -> None:
        raw = key.strip().encode()
        if len(raw) < MIN_KEY_BYTES:
            raise ValueError(f"トークンの鍵は {MIN_KEY_BYTES} バイト以上にしてください")
        self._aead = AESGCM(HKDF(hashes.SHA256(), 32, None, b"aica-calendar-token").derive(raw))

    def seal(self, user_id: str, value: dict) -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self._aead.encrypt(nonce, json.dumps(value).encode(), user_id.encode())

    def open(self, user_id: str, blob: bytes) -> dict | None:
        """開けなければ None(鍵を替えた、行が壊れた、ほかの人の行)。"""
        try:
            return json.loads(self._aead.decrypt(blob[:12], blob[12:], user_id.encode()))
        except (InvalidTag, ValueError):
            return None


class CalendarStore:
    def __init__(self, path: Path, box: TokenBox | None) -> None:
        self.path, self.box = path, box

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))  # ほかのユーザーに読ませない
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete = ON")  # 消した行を、ファイルの空き領域に残さない
            db.executescript(SCHEMA)
            with db:
                yield db

    def reset_if_broken(self, e: sqlite3.Error) -> bool:
        """ファイルが壊れているなら消す(全員がつなぎ直しになる)。鍵のかかり(ロック)などの一時の失敗では消さない。"""
        if getattr(e, "sqlite_errorcode", None) not in BROKEN:
            return False
        for tail in ("", "-journal", "-wal", "-shm"):
            Path(f"{self.path}{tail}").unlink(missing_ok=True)
        return True

    # ------------------------- 接続 -------------------------

    def connect(self, user_id: str, secret: dict, at: datetime) -> None:
        if self.box is None:
            raise RuntimeError("トークンの鍵が無いので、カレンダーの接続を保存しません")
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO connections VALUES (?, ?, ?, ?)",
                       (user_id, self.box.seal(user_id, secret), ACTIVE, at.isoformat(timespec="seconds")))

    def connection(self, user_id: str) -> dict | None:
        """{status, connected_at, secret}。接続が無ければ None。鍵が替わって開けない行は expired と同じ扱い(secret は None)。"""
        if not self.path.exists():
            return None
        with self._db() as db:
            row = db.execute("SELECT * FROM connections WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        secret = self.box.open(user_id, row["secret"]) if self.box and row["secret"] else None
        return {"status": row["status"] if secret else EXPIRED, "connected_at": row["connected_at"], "secret": secret}

    def update_secret(self, user_id: str, secret: dict) -> None:
        with self._db() as db:
            db.execute("UPDATE connections SET secret = ? WHERE user_id = ?", (self.box.seal(user_id, secret), user_id))

    def expire(self, user_id: str) -> None:
        """Google がリフレッシュトークンを断った: トークンを消し、つなぎ直しが要る印だけを残す。"""
        with self._db() as db:
            db.execute("UPDATE connections SET secret = NULL, status = ? WHERE user_id = ?", (EXPIRED, user_id))

    def users(self) -> list[str]:
        """接続か予定の案がある人。"""
        if not self.path.exists():
            return []
        with self._db() as db:
            return [r[0] for r in db.execute("SELECT user_id FROM connections UNION SELECT user_id FROM proposals ORDER BY 1")]

    def forget(self, user_id: str) -> None:
        """その人の接続(トークン)と予定の案を消す。"""
        if not self.path.exists():
            return
        with self._db() as db:
            db.execute("DELETE FROM connections WHERE user_id = ?", (user_id,))
            db.execute("DELETE FROM proposals WHERE user_id = ?", (user_id,))

    # ------------------------- 予定の案 -------------------------

    def add_proposal(self, user_id: str, title: str, start: datetime, end: datetime, location: str, at: datetime) -> str:
        pid = secrets.token_urlsafe(12)
        with self._db() as db:
            db.execute("INSERT INTO proposals VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, ?)",
                       (pid, user_id, title, start.isoformat(), end.isoformat(), location, PENDING, at.isoformat(timespec="seconds")))
        return pid

    def proposal(self, user_id: str, pid: str) -> dict | None:
        """その人の案だけを返す(ほかの人の番号は、無いのと同じ)。"""
        if not self.path.exists():
            return None
        with self._db() as db:
            row = db.execute("SELECT * FROM proposals WHERE id = ? AND user_id = ?", (pid, user_id)).fetchone()
        return dict(row) if row else None

    def proposals(self, user_id: str) -> list[dict]:
        if not self.path.exists():
            return []
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM proposals WHERE user_id = ? ORDER BY created_at", (user_id,))]

    def move(self, user_id: str, pid: str, before: str, after: str, event_id: str | None = None) -> bool:
        """状態が before のときだけ after にする(二度押しや 2 つのタブで、同じ予定を 2 件作らない)。変えたら True。
        決まった結果(created、rejected、unknown)は、次のターンの前に AI へ伝える(untold)。"""
        untold = int(after in (CREATED, REJECTED, UNKNOWN))
        with self._db() as db:
            cur = db.execute("UPDATE proposals SET status = ?, event_id = COALESCE(?, event_id), untold = ? "
                             "WHERE id = ? AND user_id = ? AND status = ?", (after, event_id, untold, pid, user_id, before))
            return cur.rowcount == 1

    def told(self, user_id: str, pids: list[str]) -> None:
        with self._db() as db:
            db.executemany("UPDATE proposals SET untold = 0 WHERE id = ? AND user_id = ?", [(p, user_id) for p in pids])

    def interrupted(self) -> None:
        """起動のとき: 作っている途中で落ちた案は、作れたか分からない(もう一度は作らない)。"""
        if self.path.exists():
            with self._db() as db:
                db.execute("UPDATE proposals SET status = ?, untold = 1 WHERE status = ?", (UNKNOWN, CREATING))

    def sweep(self, cutoff: datetime) -> int:
        """cutoff より前の案を片付ける: 予定にならなかった案は消し、作った予定は event ID だけを残す(題と場所を消す)。"""
        if not self.path.exists():
            return 0
        old = cutoff.isoformat(timespec="seconds")
        with self._db() as db:
            gone = db.execute("DELETE FROM proposals WHERE created_at < ? AND status <> ?", (old, CREATED)).rowcount
            db.execute("UPDATE proposals SET title = '', location = '', untold = 0 WHERE created_at < ?", (old,))
        return gone

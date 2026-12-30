"""カレンダーの接続、空き時間、予定の案、承認後の作成(task 452)。Web プロセスに 1 つ。

守ること:
- 予定を作る(create_event)のは approve だけ。approve は、本人が押したボタンの API(server)だけが呼ぶ。エージェントの道具からは
  呼べない(道具は check と propose の 2 つで、propose は案を保存するだけ)
- エージェントに返すのは空いている時間の始まりと終わりだけ。Google の答えのほかの部分は渡さない
- 失敗しても相談のターンを落とさない。道具の失敗は、例外にせず、本人に見せる一文(failed)で返す。ターンとプロフィールの画面が読む口
  (connected、view、stored、overlay、notice、told)は、calendar.db を読めなければ、つないでいないときと同じ答えを返す

同じ人の操作(ターンの中の道具、承認、接続、切断)は、呼び出し元が LineRuntime.user_lock の中で呼ぶ。
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from line_runtime.gcal import (
    CHECK_TOOL,
    CLIENT_ID_ENV,
    CLIENT_SECRET_ENV,
    PROPOSE_TOOL,
    SECRET_ENVS,
    TOKEN_KEY_ENV,
    TOOLS,
    mcp,
    oauth,
    store,
)
from line_runtime.gcal.mcp import CalendarError, CalendarMcp
from line_runtime.gcal.oauth import GoogleOAuth, OAuthError, ScopeMissing, TokenRejected
from line_runtime.gcal.store import CalendarStore, TokenBox
from provider_mcp.data import JST

# uvicorn が INFO を出すロガーの子にする(line_runtime.purge と同じ)。1 日の枠(5,000)に近づいたかを、行の数で数える
log = logging.getLogger("uvicorn.error").getChild("calendar")

CALLBACK_PATH = "/calendar/callback"
PENDING_TTL = timedelta(minutes=10)  # Google の画面に行ってから戻るまで
MAX_RANGE = timedelta(days=31)  # 1 回に見る空き時間の幅
MAX_AHEAD = timedelta(days=366)  # 予定の案の日時(今から)
MAX_LENGTH = timedelta(hours=24)  # 予定の案の長さ
MAX_TITLE, MAX_LOCATION = 100, 200
SLOTS = 10
TIME_ZONE = "Asia/Tokyo"  # aica の日時はどれも日本時間。Google のカレンダーの設定に任せず、いつも渡す
WEEKDAYS = "月火水木金土日"

UNAVAILABLE = "Google カレンダーを確認できませんでした。カレンダーなしで相談を続けます。"
RECONNECT = "Google カレンダーの接続が切れています。プロフィール画面からつなぎ直してください。"
CHOOSE = "空き時間を見るには、プロフィール画面の「Google カレンダー」で、ご自身のアドレスを選んでください。"
RECONSENT = "Google カレンダーの同意の内容が新しくなりました。プロフィール画面で確かめてください。"
NOT_CONNECTED = "Google カレンダーがつながっていません。プロフィール画面からつなげます。"
APPROVED = "Google カレンダーに入れました。"
DECLINED = "カレンダーには入れませんでした。"
NOT_CREATED = "Google カレンダーに入れられませんでした。予定は作られていません。少し時間をおいて、もう一度お試しください。"
MAYBE_CREATED = "予定を作れたか確かめられませんでした。二重に入らないよう、Google カレンダーを開いて確かめてください。"
PASSED = "この予定の時刻は過ぎたので、入れられません。"
GONE = "この予定の案は、もう使えません。"


class CalendarProblem(Exception):
    """本人に見せる一文(message)つきの失敗。maybe_done: 予定を作れたかもしれない。"""

    def __init__(self, message: str, *, maybe_done: bool = False) -> None:
        super().__init__(message)
        self.message, self.maybe_done = message, maybe_done


@dataclass
class _Login:
    """Google の画面に行っている本人の、戻ってくるまでの控え(メモリだけ)。"""

    state: str
    verifier: str = field(repr=False)
    until: datetime


def clock() -> datetime:
    """今の時刻(テストで差し替える)。"""
    return datetime.now(UTC)


def configured() -> bool:
    """設定がそろっているか。トークンの鍵が短いときも開かない(平文や弱い鍵で置かないように)。"""
    return (all(os.environ.get(k, "").strip() for k in SECRET_ENVS)
            and len(os.environ[TOKEN_KEY_ENV].strip().encode()) >= store.MIN_KEY_BYTES)


def label(start: datetime, end: datetime) -> str:
    """「1/7(木) 10:00〜11:00」(日本時間)。"""
    a, b = start.astimezone(JST), end.astimezone(JST)
    until = f"{b:%H:%M}" if a.date() == b.date() else f"{b.month}/{b.day}({WEEKDAYS[b.weekday()]}) {b:%H:%M}"
    return f"{a.month}/{a.day}({WEEKDAYS[a.weekday()]}) {a:%H:%M}〜{until}"


def _parse(value: str) -> datetime:
    """道具の日時(ISO)。時差が無ければ日本時間。"""
    d = datetime.fromisoformat(value.strip())
    return d.replace(tzinfo=JST) if d.tzinfo is None else d.astimezone(JST)


def _local(d: datetime) -> str:
    """MCP に渡す日時(時差を付けない現地の時刻。公式の説明のとおり、時差は timeZone で渡す)。"""
    return d.astimezone(JST).strftime("%Y-%m-%dT%H:%M:%S")


def _is_own_address(calendar_id: str) -> bool:
    """人のカレンダーのアドレスか(祝日、共有、取り込みのカレンダーは …@group.calendar.google.com などで、本人のものではない)。"""
    return "@" in calendar_id and not calendar_id.lower().endswith("calendar.google.com")


class CheckArgs(BaseModel):
    line_user_id: str
    start_date: str = Field(description="調べる最初の日(YYYY-MM-DD)")
    end_date: str = Field(description="調べる最後の日(YYYY-MM-DD。最初の日から 31 日まで)")
    minutes: int = Field(default=60, ge=15, le=480, description="要る長さ(分)")
    from_time: str = Field(default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="1 日のうち何時から(HH:MM)")
    to_time: str = Field(default="20:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="1 日のうち何時まで(HH:MM)")


class ProposeArgs(BaseModel):
    line_user_id: str
    title: str = Field(description="予定の題(例: 面接 ○○カフェ)")
    start: str = Field(description="始まり(YYYY-MM-DDTHH:MM。日本時間)")
    end: str = Field(description="終わり(YYYY-MM-DDTHH:MM。日本時間)")
    location: str = Field(default="", description="場所(決まっていれば)")


class CalendarService:
    """google と box が無い(設定が無い)ときは available が False で、消すことだけができる。"""

    def __init__(self, st: CalendarStore, google: GoogleOAuth | None, client: CalendarMcp | None = None) -> None:
        self.store, self.google, self.mcp = st, google, client or CalendarMcp()
        self._logins: dict[str, _Login] = {}
        self._access: dict[str, tuple[str, float]] = {}  # ユーザー → (アクセストークン, 使える時刻の終わり)。メモリだけ
        # カレンダーの同意が今の版か(server が line_runtime.consent につなぐ)。版が上がったら、取り直すまで使わない
        self.consented: Callable[[str], bool] = lambda _user_id: True
        self._read(st.interrupted, None)

    def _read(self, work: Callable, default):
        """calendar.db を読む。読めなければ default(つないでいない人の相談まで止めない)。壊れていたら作り直す。"""
        try:
            return work()
        except sqlite3.Error as e:
            log.error("calendar.db を使えません: %s", type(e).__name__)
            if self.store.reset_if_broken(e):
                log.error("壊れた calendar.db を消しました。つないだ人は、つなぎ直しになります")
            return default

    @property
    def available(self) -> bool:
        return self.google is not None and self.store.box is not None

    # ------------------------- 接続と切断 -------------------------

    def start(self, user_id: str) -> str:
        """接続を始める: 本人を送る Google の画面の URL。前に始めた分は使えなくなる。
        つないだままつなぎ直させない(前のトークンが、取り消されないまま Google の側に残るため)。先に外してもらう。"""
        if (c := self.store.connection(user_id)) and c["secret"]:
            raise CalendarProblem("もう Google カレンダーをつないでいます。つなぎ直すときは、先に「接続を外す」を押してください。")
        now = clock()
        self._logins = {u: x for u, x in self._logins.items() if x.until > now}
        x = self._logins[user_id] = _Login(secrets.token_urlsafe(32), secrets.token_urlsafe(48), now + PENDING_TTL)
        return self.google.auth_url(x.state, x.verifier)

    async def finish(self, user_id: str, state: str, code: str, error: str = "") -> str:
        """Google から戻ってきた: 本人が始めた接続か(state)を確かめ、トークンを暗号化して置く。1 回だけ使える。
        本人に見せる文を返す。つなげなければ CalendarProblem。"""
        x = self._logins.get(user_id)
        if x is None or x.until <= clock() or not secrets.compare_digest(x.state.encode(), state.encode()):
            raise CalendarProblem("接続の手続きの期限が切れたか、別の画面で始めた手続きです。プロフィール画面から、もう一度つないでください。")
        del self._logins[user_id]
        if error or not code:
            raise CalendarProblem("Google カレンダーをつなぎませんでした。今は、運営者が登録したテスト用のアカウントだけがつなげます。")
        try:
            t = await self.google.exchange(code, x.verifier)
        except ScopeMissing:
            raise CalendarProblem("許可が足りないので、つなぎませんでした。Google の画面で、3 つの許可をすべて選んでください。") from None
        except OAuthError as e:
            log.warning("カレンダーの接続に失敗しました: %s", type(e).__name__)
            raise CalendarProblem("Google カレンダーをつなげませんでした。少し時間をおいて、もう一度お試しください。") from None
        self.store.connect(user_id, {"refresh": t.refresh, "account": "", "choices": []}, clock())
        self._keep(user_id, t)
        try:
            await self._account(user_id)
        except CalendarProblem as e:  # つなぐことはできた。アドレスは、空き時間を見るときにもう一度調べる
            return "Google カレンダーをつなぎました。" + (CHOOSE if e.message == CHOOSE else "")
        return "Google カレンダーをつなぎました。"

    async def forget(self, user_id: str) -> bool:
        """接続を外す(切断、「すべて消す」、期間で消す掃除): トークンと予定の案を消し、Google の側でも取り消す。
        先に手元を消すので、取り消しに失敗しても、以後はカレンダーを呼べない。Google の側に残っていないと分かれば True。"""
        self._logins.pop(user_id, None)
        self._access.pop(user_id, None)
        try:
            c = self.store.connection(user_id)
            self.store.forget(user_id)
        except sqlite3.Error as e:
            if not self.store.reset_if_broken(e):
                raise  # 消せていない: 呼び出し元も「消した」と言わない(もう一度押せばやり直せる)
            log.error("壊れた calendar.db を消しました。つないだ人は、つなぎ直しになります")
            return False
        if c is None or c["secret"] is None:
            return c is None
        ok = await self.google.revoke(c["secret"]["refresh"])
        if not ok:
            log.warning("Google の側でカレンダーの接続を取り消せませんでした")
        return ok

    def connected(self, user_id: str) -> bool:
        if not self.available:
            return False
        c = self._read(lambda: self.store.connection(user_id), None)
        return c is not None and c["status"] == store.ACTIVE and self.consented(user_id)

    def view(self, user_id: str) -> dict | None:
        """プロフィール画面に出す形(トークンは入れない)。設定も接続も無ければ None(画面に出さない)。"""
        c = self._read(lambda: self.store.connection(user_id), None)
        if c is None:
            return {"status": "none"} if self.available else None
        s = c["secret"] or {}
        return {"status": c["status"] if self.available else store.EXPIRED, "connected_at": c["connected_at"],
                "account": s.get("account", ""), "choices": s.get("choices", []), "available": self.available,
                "consented": self.consented(user_id)}

    def stored(self, user_id: str) -> dict:
        """「データを書き出す」の分: 接続(トークンのほか)と、予定の案。"""
        keep = ("title", "start_at", "end_at", "location", "status", "event_id", "created_at")
        c = self._read(lambda: self.store.connection(user_id), None)
        return {"connection": None if c is None else {"status": c["status"], "connected_at": c["connected_at"],
                                                      "account": (c["secret"] or {}).get("account", "")},
                "events": [{k: p[k] for k in keep} for p in self._read(lambda: self.store.proposals(user_id), [])]}

    def choose(self, user_id: str, account: str) -> bool:
        """本人のアドレスが 1 つに決まらなかったとき、本人が選んだもの。"""
        c = self.store.connection(user_id)
        if not c or not c["secret"] or account not in c["secret"].get("choices", []):
            return False
        self.store.update_secret(user_id, c["secret"] | {"account": account, "choices": []})
        return True

    # ------------------------- MCP の呼び出し -------------------------

    def _keep(self, user_id: str, t: oauth.Tokens) -> str:
        self._access[user_id] = (t.access, time.monotonic() + t.expires_in - 60)
        return t.access

    def _secret(self, user_id: str) -> dict:
        c = self.store.connection(user_id) if self.available else None
        if c is None:
            raise CalendarProblem(NOT_CONNECTED)
        if c["secret"] is None:
            raise CalendarProblem(RECONNECT)
        if not self.consented(user_id):
            raise CalendarProblem(RECONSENT)
        return c["secret"]

    async def _token(self, user_id: str) -> str:
        secret = self._secret(user_id)
        token, until = self._access.get(user_id, ("", 0.0))
        if token and time.monotonic() < until:
            return token
        try:
            return self._keep(user_id, await self.google.refresh(secret["refresh"]))
        except TokenRejected:
            self._access.pop(user_id, None)
            self.store.expire(user_id)
            raise CalendarProblem(RECONNECT) from None
        except OAuthError as e:
            log.warning("カレンダーのトークンを更新できませんでした: %s", type(e).__name__)
            raise CalendarProblem(UNAVAILABLE) from None

    async def _call(self, user_id: str, tool: str, args: dict) -> dict:
        """その人のトークンで道具を呼ぶ。トークンが断られたら(401。道具は動いていない)、更新して 1 回だけやり直す。"""
        for again in (True, False):
            token = await self._token(user_id)
            try:
                out = await self.mcp.call(token, tool, args)
            except CalendarError as e:
                log.warning("カレンダーの %s に失敗しました: %s", tool, e.reason)
                if e.auth and again:
                    self._access.pop(user_id, None)
                    continue
                raise CalendarProblem(UNAVAILABLE, maybe_done=e.maybe_done) from None
            log.info("カレンダーの %s を呼びました", tool)
            return out
        raise AssertionError("ここには来ない")

    async def _account(self, user_id: str) -> str:
        """本人のカレンダーのアドレス(suggest_time に要る)。まだ分からなければ list_calendars で調べて覚える。
        公式の答えにはどれが本人のものかの印が無いので、人のアドレスが 2 つ以上あれば本人に選んでもらう。題と説明は見ない。"""
        secret = self._secret(user_id)
        if secret.get("account"):
            return secret["account"]
        if not secret.get("choices"):
            found = await self._call(user_id, mcp.LIST_CALENDARS, {"pageSize": 250})
            ids = [c.get("id") for c in found.get("calendars") or [] if isinstance(c, dict)]
            own = sorted({i for i in ids if isinstance(i, str) and _is_own_address(i)})
            if not own:
                log.warning("カレンダーの一覧に、本人のアドレスがありませんでした")
                raise CalendarProblem(UNAVAILABLE)
            secret |= {"account": own[0]} if len(own) == 1 else {"choices": own}
            self.store.update_secret(user_id, secret)
            if len(own) == 1:
                return own[0]
        raise CalendarProblem(CHOOSE)

    # ------------------------- エージェントの道具 -------------------------

    def tools(self) -> list[BaseTool]:
        """トークの AI に渡す道具。line_user_id は PinUserMiddleware がこの会話のユーザーに置き換える。"""
        return [
            StructuredTool.from_function(
                coroutine=self._check_tool, name=CHECK_TOOL, args_schema=CheckArgs,
                description="本人の Google カレンダーで、空いている時間を調べる(日本時間)。返すのは空いている時間だけで、予定の中身は分からない。"),
            StructuredTool.from_function(
                coroutine=self._propose_tool, name=PROPOSE_TOOL, args_schema=ProposeArgs,
                description="本人の Google カレンダーに入れる予定の案を 1 件、画面に出す。予定はまだ作られない。本人が画面のボタンで承認したときだけ作られる。"),
        ]

    async def _check_tool(self, line_user_id: str, start_date: str, end_date: str, minutes: int = 60, from_time: str = "09:00",
                          to_time: str = "20:00") -> str:
        return _json(await self._guarded(self.check(line_user_id, start_date, end_date, minutes, from_time, to_time)))

    async def _propose_tool(self, line_user_id: str, title: str, start: str, end: str, location: str = "") -> str:
        return _json(await self._guarded(self.propose(line_user_id, title, start, end, location)))

    async def _guarded(self, work) -> dict:
        """道具の失敗を、ターンを落とさずに結果にする。failed は本人に見せる一文(runtime.render が吹き出しに足す)。"""
        try:
            return await work
        except CalendarProblem as e:
            return {"error": "calendar_failed", "failed": e.message}
        except Exception as e:  # noqa: BLE001  カレンダーの不具合で相談を止めない
            log.error("カレンダーの道具が失敗しました: %s", type(e).__name__)
            return {"error": "calendar_failed", "failed": UNAVAILABLE}

    async def check(self, user_id: str, start_date: str, end_date: str, minutes: int, from_time: str, to_time: str) -> dict:
        now = clock().astimezone(JST)
        try:
            first = _parse(start_date).replace(hour=0, minute=0, second=0, microsecond=0)
            last = _parse(end_date).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        except (ValueError, OverflowError):
            return _bad("日付は YYYY-MM-DD で渡す", now)
        first = max(first, now.replace(second=0, microsecond=0) + timedelta(minutes=1))
        if first >= last or last - first > MAX_RANGE or from_time >= to_time:
            return _bad("今日から先の 31 日までの範囲と、from_time より後の to_time を渡す", now)
        account = await self._account(user_id)
        r = await self._call(user_id, mcp.SUGGEST_TIME, {
            "attendeeEmails": [account], "startTime": _local(first), "endTime": _local(last), "timeZone": TIME_ZONE,
            "durationMinutes": minutes, "preferences": {"startHour": from_time, "endHour": to_time, "pageSize": SLOTS}})
        if r.get("omittedAttendees"):  # 本人の予定を見られていない: 返ってきた時間は、空いているとは言えない
            log.warning("suggest_time が本人のカレンダーを見られませんでした")
            raise CalendarProblem(UNAVAILABLE)
        slots = r.get("timeSlots") or []
        free = [s for s in map(_slot, slots) if s]
        if slots and not free:  # 1 件も読めない: 「空きが無い」と取り違えない
            log.warning("suggest_time の答えを読めませんでした")
            raise CalendarProblem(UNAVAILABLE)
        return {"free": [{"start": _local(a), "end": _local(b), "label": label(a, b)} for a, b in free[:SLOTS]],
                "now": _local(now), "note": f"空いている時間のうち、最大 {SLOTS} 件。日本時間"}

    async def propose(self, user_id: str, title: str, start: str, end: str, location: str) -> dict:
        now = clock().astimezone(JST)
        title, location = " ".join(title.split()), " ".join(location.split())
        try:
            a, b = _parse(start), _parse(end)
        except (ValueError, OverflowError):
            return _bad("日時は YYYY-MM-DDTHH:MM で渡す", now)
        if not title or len(title) > MAX_TITLE or len(location) > MAX_LOCATION:
            return _bad(f"題は 1〜{MAX_TITLE} 字、場所は {MAX_LOCATION} 字まで", now)
        if not now < a < b or b - a > MAX_LENGTH or a - now > MAX_AHEAD:
            return _bad("これから 1 年のうちの、24 時間までの予定にする", now)
        self._secret(user_id)  # つながっていなければ、案を出さない
        pid = self.store.add_proposal(user_id, title, a, b, location, clock())
        return {"proposal": {"id": pid, "title": title, "when": label(a, b), "location": location},
                "note": "画面にボタンつきで出した。本人が押すまで、予定は作られていない"}

    # ------------------------- 本人の承認 -------------------------

    async def approve(self, user_id: str, pid: str) -> dict:
        """本人が「カレンダーに入れる」を押した: プライマリカレンダーに 1 件作る。{status, message}。
        calendarId は渡さない(公式の決まりで、省くとプライマリになる)。招待も通知のメールも出さない。"""
        p = self.store.proposal(user_id, pid)
        if p is None:
            return {"status": "gone", "message": GONE}
        if p["status"] != store.PENDING:
            return self._result(p)
        a, b = datetime.fromisoformat(p["start_at"]), datetime.fromisoformat(p["end_at"])
        if a <= clock():
            return self._result(p)
        if not self.store.move(user_id, pid, store.PENDING, store.CREATING):
            return self._result(self.store.proposal(user_id, pid) or p)
        args = {"summary": p["title"], "startTime": _local(a), "endTime": _local(b), "timeZone": TIME_ZONE,
                "notificationLevel": "NONE"}
        if p["location"]:
            args["location"] = p["location"]
        after, event_id, message = store.UNKNOWN, None, ""
        try:
            made = (await self._call(user_id, mcp.CREATE_EVENT, args)).get("id")
            if isinstance(made, str) and made:
                after, event_id = store.CREATED, made
        except CalendarProblem as e:
            if not e.maybe_done:  # 作られていないと分かっている: もう一度押せる
                after, message = store.PENDING, NOT_CREATED if e.message == UNAVAILABLE else e.message
        finally:  # 取り消しや予想外の失敗でも、creating のまま残さない(作れたか分からない扱い)
            self.store.move(user_id, pid, store.CREATING, after, event_id)
        return {"status": after, "message": message} if message else self._result({**p, "status": after})

    def reject(self, user_id: str, pid: str) -> dict:
        """本人が「やめる」を押した: 何も書かない。"""
        self.store.move(user_id, pid, store.PENDING, store.REJECTED)
        p = self.store.proposal(user_id, pid)
        return self._result(p) if p else {"status": "gone", "message": GONE}

    def _result(self, p: dict) -> dict:
        """案の今の状態と、画面に出す文(返事を待っているなら文は無い)。"""
        if p["status"] == store.PENDING:
            passed = datetime.fromisoformat(p["start_at"]) <= clock()
            return {"status": "passed", "message": PASSED} if passed else {"status": store.PENDING, "message": ""}
        return {"status": p["status"], "message": {store.CREATED: APPROVED, store.REJECTED: DECLINED}.get(p["status"], MAYBE_CREATED)}

    def overlay(self, user_id: str, reply: dict | None) -> None:
        """返信(と描き直す履歴)の予定の案に、今の状態を足す。"""
        for shown in (reply or {}).get("calendar_proposals") or []:
            p = self._read(lambda pid=shown["id"]: self.store.proposal(user_id, pid), None)
            shown.update(self._result(p) if p else {"status": "gone", "message": GONE})

    def notice(self, user_id: str) -> tuple[list[str], str | None]:
        """まだ AI に伝えていない、本人の返事: (案の番号, 次のターンの前に渡す知らせ)。"""
        ps = [p for p in self._read(lambda: self.store.proposals(user_id), []) if p["untold"]]
        if not ps:
            return [], None
        what = {store.CREATED: "承認し、Google カレンダーに入った", store.REJECTED: "やめた(予定は入っていない)",
                store.UNKNOWN: "承認したが、入ったか確かめられていない(本人に Google カレンダーを見るよう伝えた)"}
        rows = [f"「{p['title']}」{label(datetime.fromisoformat(p['start_at']), datetime.fromisoformat(p['end_at']))}: "
                f"{what.get(p['status'], p['status'])}" for p in ps]
        return [p["id"] for p in ps], f"[お知らせ: 本人が画面のボタンで、予定の案に返事をしました] {' / '.join(rows)}。同じ案を出し直さない。"


    def told(self, user_id: str, pids: list[str]) -> None:
        """notice の知らせを AI に渡し終えた。"""
        self._read(lambda: self.store.told(user_id, pids), None)


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False)


def _bad(message: str, now: datetime) -> dict:
    """引数の誤り(AI が直して呼び直す。本人には見せない)。"""
    return {"error": message, "now": _local(now)}


def _slot(s: object) -> tuple[datetime, datetime] | None:
    """suggest_time の 1 件から、始まりと終わりだけを読む(読めなければ None)。"""
    if not isinstance(s, dict):
        return None
    try:
        a, b = (_parse(str((s.get(k) or {}).get("dateTime") or s.get(f"{k}Time") or "")) for k in ("start", "end"))
    except (ValueError, AttributeError):
        return None
    return (a, b) if a < b else None


def results(turn_tools: list[dict]) -> tuple[list[dict], str | None]:
    """1 ターンの道具の結果から、画面に出すもの: (予定の案, 本人に見せる失敗の一文)。
    失敗の一文を消すのは、同じ道具がその後にうまくいったときだけ。空き時間を見られないまま案を出したときも、見られなかったと伝える。
    引数の誤り(error だけ)は、うまくいったことにも、本人に見せる失敗にもしない。"""
    got = [(t["name"], t["result"]) for t in turn_tools if t["name"] in TOOLS and isinstance(t["result"], dict)]
    failed: dict[str, str] = {}
    for name, r in got:
        if r.get("failed"):
            failed[name] = r["failed"]
        elif "error" not in r:
            failed.pop(name, None)
    return [dict(r["proposal"]) for _, r in got if isinstance(r.get("proposal"), dict)], next(iter(failed.values()), None)


def from_env(data_dir: Path, public_url: str, port: str) -> CalendarService:
    """環境変数から作る。設定がそろわなければ、消すことだけができるもの(available が False)。
    戻り先(リダイレクト URI)は、公開 URL があればその下、無ければ手元の 127.0.0.1。Google Cloud に同じ URI を登録する。"""
    if not configured():
        if any(os.environ.get(k, "").strip() for k in SECRET_ENVS):
            log.warning("カレンダー連携の設定がそろっていない(か、%s が %d バイトより短い)ので、開きません",
                        TOKEN_KEY_ENV, store.MIN_KEY_BYTES)
        return CalendarService(CalendarStore(data_dir / "calendar.db", None), None)
    base = public_url or f"http://127.0.0.1:{port}"
    google = GoogleOAuth(os.environ[CLIENT_ID_ENV].strip(), os.environ[CLIENT_SECRET_ENV].strip(), base + CALLBACK_PATH)
    return CalendarService(CalendarStore(data_dir / "calendar.db", TokenBox(os.environ[TOKEN_KEY_ENV])), google)

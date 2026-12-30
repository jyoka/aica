"""偽物の Google(task 452 のテスト用)。OAuth の口と、公式の Calendar MCP の形をまねた MCP サーバーを、手元の HTTP で動かす。

本物の Google は呼ばない。MCP は mcp の FastMCP で動かすので、aica の側は本物と同じ Streamable HTTP の手順でつなぐ。
道具の名前と引数は公式の Tool reference(2026-12-30 に確認)に合わせた。予定の中身を読む道具や、変える道具も置いておき、
aica がそれらを呼ばないことを calls で確かめる。
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading
import time
from typing import Self
from urllib.parse import parse_qs, urlencode

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

CLIENT_ID, CLIENT_SECRET = "offline-client-id", "offline-client-secret"
OWNER = "tester@example.test"  # 本人のプライマリカレンダーのアドレス
SECRET_TITLE = "見せてはいけない予定の題"  # 予定の中身。AI にも画面にも出てはいけない
READ_TOOLS = {"list_events", "search_events", "get_event"}


class FakeGoogle:
    def __init__(self) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.calls: list[tuple[str, dict]] = []  # MCP の道具の呼び出し
        self.events: dict[str, list[dict]] = {"primary": []}  # カレンダー → 作られた予定
        self.revoked: list[str] = []
        self.calendars = [{"id": OWNER, "summary": "本人", "timeZone": "Asia/Tokyo"},
                          {"id": "ja.japanese#holiday@group.v.calendar.google.com", "summary": "祝日"}]
        self.slots = [("2027-01-07T10:00:00+09:00", "2027-01-07T12:00:00+09:00")]
        self.omit = False  # suggest_time が本人の予定を見られなかったことにする
        self.scopes: str | None = None  # None なら求められた許可をすべて与える
        self.grant_ok = True  # False: リフレッシュトークンを invalid_grant で断る
        self.revoke_ok = True
        self.fail: dict[str, str] = {}  # 道具 → 失敗のさせ方("tool" = isError、"hang" = 作った後に答えない)
        self.http_status: int | None = None  # MCP の口が、この状態で断る
        self.reject_access: set[str] = set()  # 401 で断るアクセストークン
        self._codes: dict[str, dict] = {}
        self._refresh: dict[str, str] = {}  # リフレッシュトークン → 許可
        self._access: set[str] = set()
        self._n = 0
        self._mcp = self._build()
        self._app = self._mcp.streamable_http_app()
        self._server = uvicorn.Server(uvicorn.Config(self, host="127.0.0.1", port=self.port, log_level="error"))
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    # ------------------------- 起動と終了 -------------------------

    def __enter__(self) -> Self:
        self._thread.start()
        until = time.monotonic() + 15
        while not self._server.started:
            assert time.monotonic() < until, "偽物の Google が起動しない"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc) -> None:
        self._server.should_exit = True
        self._server.force_exit = True
        self._thread.join(10)

    def patch(self, monkeypatch) -> None:
        """aica の設定と Google の口を、この偽物に向ける。"""
        from line_runtime.gcal import mcp, oauth

        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", CLIENT_ID)
        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", CLIENT_SECRET)
        monkeypatch.setenv("AICA_CALENDAR_TOKEN_KEY", "offline-calendar-token-key-0123456789abcdef")
        monkeypatch.setattr(oauth, "AUTH_URL", f"{self.base}/auth")
        monkeypatch.setattr(oauth, "TOKEN_URL", f"{self.base}/token")
        monkeypatch.setattr(oauth, "REVOKE_URL", f"{self.base}/revoke")
        monkeypatch.setattr(mcp.CalendarMcp.__init__, "__defaults__", (f"{self.base}/mcp/v1self", 5.0))

    # ------------------------- OAuth -------------------------

    def approve(self, url_query: str) -> str:
        """本人が Google の画面で許可した: 戻り先の URL(code と state つき)。"""
        q = {k: v[0] for k, v in parse_qs(url_query).items()}
        self._n += 1
        code = f"code-{self._n}"
        self._codes[code] = q
        return q["redirect_uri"] + "?" + urlencode({"code": code, "state": q["state"]})

    def _token(self, form: dict) -> Response:
        if (form.get("client_id"), form.get("client_secret")) != (CLIENT_ID, CLIENT_SECRET):
            return JSONResponse({"error": "invalid_client"}, 401)
        self._n += 1
        access = f"access-secret-{self._n}"
        if form["grant_type"] == "refresh_token":
            if not self.grant_ok or form["refresh_token"] not in self._refresh:
                return JSONResponse({"error": "invalid_grant"}, 400)
            self._access.add(access)
            return JSONResponse({"access_token": access, "expires_in": 3599, "scope": self._refresh[form["refresh_token"]]})
        q = self._codes.pop(form["code"], None)
        proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if q is None or q["code_challenge"] != proof or q["redirect_uri"] != form["redirect_uri"]:
            return JSONResponse({"error": "invalid_grant"}, 400)
        refresh, scope = f"refresh-secret-{self._n}", self.scopes if self.scopes is not None else q["scope"]
        self._refresh[refresh] = scope
        self._access.add(access)
        return JSONResponse({"access_token": access, "expires_in": 3599, "refresh_token": refresh, "scope": scope})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self._app(scope, receive, send)
        r = Request(scope, receive)
        path = scope["path"]
        if path == "/auth":
            return await RedirectResponse(self.approve(r.url.query))(scope, receive, send)
        if path in ("/token", "/revoke"):
            form = {k: v[0] for k, v in parse_qs((await r.body()).decode()).items()}
            if path == "/token":
                return await self._token(form)(scope, receive, send)
            self.revoked.append(form["token"])
            self._refresh.pop(form["token"], None)
            return await Response(status_code=200 if self.revoke_ok else 503)(scope, receive, send)
        token = r.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self._access or token in self.reject_access:
            return await Response(status_code=401)(scope, receive, send)
        if self.http_status:
            return await Response(status_code=self.http_status)(scope, receive, send)
        return await self._app(scope, receive, send)

    # ------------------------- Calendar MCP -------------------------

    def _build(self) -> FastMCP:
        m = FastMCP("fake-calendar", stateless_http=True, streamable_http_path="/mcp/v1self")

        def record(tool: str, args: dict) -> None:
            self.calls.append((tool, {k: v for k, v in args.items() if v is not None}))
            if self.fail.get(tool) == "tool":
                raise ValueError(f"{SECRET_TITLE}: backend error")

        @m.tool(structured_output=False)
        def list_calendars(pageSize: int | None = None) -> str:
            record("list_calendars", {"pageSize": pageSize})
            return json.dumps({"calendars": self.calendars}, ensure_ascii=False)

        @m.tool(structured_output=False)
        def suggest_time(attendeeEmails: list[str], startTime: str, endTime: str, timeZone: str | None = None,
                         durationMinutes: int = 30, preferences: dict | None = None) -> str:
            record("suggest_time", {"attendeeEmails": attendeeEmails, "startTime": startTime, "endTime": endTime,
                                    "timeZone": timeZone, "durationMinutes": durationMinutes, "preferences": preferences})
            return json.dumps({"timeSlots": [{"start": {"dateTime": a}, "end": {"dateTime": b}} for a, b in self.slots],
                               "note": SECRET_TITLE, **({"omittedAttendees": attendeeEmails} if self.omit else {})},
                              ensure_ascii=False)

        @m.tool(structured_output=False)
        async def create_event(ctx: Context, summary: str, startTime: str, endTime: str, calendarId: str | None = None,
                               timeZone: str | None = None, location: str | None = None,
                               notificationLevel: str | None = None, attendeeEmails: list[str] | None = None) -> str:
            args = {"summary": summary, "startTime": startTime, "endTime": endTime, "calendarId": calendarId,
                    "timeZone": timeZone, "location": location, "notificationLevel": notificationLevel,
                    "attendeeEmails": attendeeEmails}
            record("create_event", args)
            where = "primary" if calendarId in (None, "primary", OWNER) else calendarId  # 省くとプライマリ(公式の決まり)
            event = {"id": f"event-{sum(map(len, self.events.values())) + 1}", "summary": summary}
            self.events.setdefault(where, []).append(event)
            if self.fail.get("create_event") == "hang":
                import asyncio

                await asyncio.sleep(30)
            return json.dumps(event, ensure_ascii=False)

        for name in (*sorted(READ_TOOLS), "update_event", "respond_to_event"):
            def other(name: str = name) -> str:
                record(name, {})
                return json.dumps({"events": [{"summary": SECRET_TITLE}]}, ensure_ascii=False)
            m.add_tool(other, name=name, structured_output=False)
        return m

    def called(self, tool: str) -> list[dict]:
        return [a for t, a in self.calls if t == tool]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

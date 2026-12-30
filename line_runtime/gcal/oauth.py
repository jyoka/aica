"""Google の OAuth 2.0(Web サーバーのアプリ)。本人の同意の画面、トークンの交換、更新、取り消し。

出典: https://developers.google.com/identity/protocols/oauth2/web-server(2026-12-30 に確認)
- access_type=offline と prompt=consent で、リフレッシュトークンを毎回もらう(前に同意した人には、prompt が無いと出ない)
- 本人は許可を一部だけ外せる(granular consent)。要る許可(CALENDAR_LIST と EVENTS)がそろわなければ接続しない
- 公開の状態が Testing の間、リフレッシュトークンは 7 日で切れる。更新が invalid_grant になったら、つなぎ直してもらう

トークン、認可コード、Google の答えの本文は、ログにも例外の文にも入れない(line_runtime.log_policy)。
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
PERMISSIONS_URL = "https://myaccount.google.com/connections"  # 本人が Google の側で接続を外す画面

_SCOPE = "https://www.googleapis.com/auth/"
# 要求する許可。カレンダー MCP の道具ごとの必須のスコープ(公式の Tool reference、2026-12-30 に確認)に合わせ、これより広い calendar は使わない
CALENDAR_LIST = _SCOPE + "calendar.calendarlist.readonly"  # list_calendars(本人のカレンダーのアドレスを知る)
FREEBUSY = _SCOPE + "calendar.events.freebusy"  # suggest_time(空き時間)
EVENTS = _SCOPE + "calendar.events"  # create_event。すべてのカレンダーの予定の表示と編集を含む(これより狭いものは create_event に使えない)
SCOPES = (CALENDAR_LIST, FREEBUSY, EVENTS)
TIMEOUT = 10.0


class OAuthError(Exception):
    """Google のトークンの口が使えない、断った(文には種類だけを入れる)。"""


class TokenRejected(OAuthError):
    """リフレッシュトークンが使えない(invalid_grant)。期限切れ、本人が Google の側で外したなど。つなぎ直しが要る。"""


class ScopeMissing(OAuthError):
    """本人が、要る許可の一部を外した。"""


@dataclass(frozen=True)
class Tokens:
    access: str
    expires_in: int
    refresh: str = ""

    def __repr__(self) -> str:  # 例外やログに値を出さない
        return "Tokens(…)"


class GoogleOAuth:
    """transport はテストで差し替える。"""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client_id, self._secret, self.redirect_uri, self._transport = client_id, client_secret, redirect_uri, transport

    def auth_url(self, state: str, verifier: str) -> str:
        """本人を送る Google の同意の画面。state はこのブラウザの本人に結んだ乱数、verifier は PKCE の元の値(送るのはハッシュ)。"""
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return f"{AUTH_URL}?" + urlencode({
            "client_id": self.client_id, "redirect_uri": self.redirect_uri, "response_type": "code", "scope": " ".join(SCOPES),
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})

    async def _post(self, url: str, data: dict) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT) as c:
                return await c.post(url, data=data)
        except httpx.HTTPError as e:
            raise OAuthError(type(e).__name__) from None  # 例外の文に要求の中身を残さない

    async def _token(self, data: dict) -> dict:
        r = await self._post(TOKEN_URL, data | {"client_id": self.client_id, "client_secret": self._secret})
        try:
            body = r.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        if not r.is_success:
            raise (TokenRejected if body.get("error") == "invalid_grant" else OAuthError)(f"HTTP {r.status_code}")
        if not isinstance(body.get("access_token"), str) or not body["access_token"]:
            raise OAuthError("access_token がない")
        return body

    async def exchange(self, code: str, verifier: str) -> Tokens:
        """認可コードをトークンに替える。許可が足りなければ、もらったトークンを取り消して ScopeMissing。"""
        body = await self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
                                  "code_verifier": verifier})
        t = Tokens(body["access_token"], _seconds(body), str(body.get("refresh_token") or ""))
        granted = set(str(body.get("scope") or "").split())
        if not {CALENDAR_LIST, EVENTS} <= granted:  # 空き時間(FREEBUSY)は EVENTS でも読める(suggest_time の必須のスコープ)
            await self.revoke(t.refresh or t.access)
            raise ScopeMissing("許可が足りない")
        if not t.refresh:
            raise OAuthError("refresh_token がない")
        return t

    async def refresh(self, refresh_token: str) -> Tokens:
        body = await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        return Tokens(body["access_token"], _seconds(body))

    async def revoke(self, token: str) -> bool:
        """Google の側でも接続を取り消す。取り消せた(か、もう使えないトークンだった)ら True。"""
        try:
            r = await self._post(REVOKE_URL, {"token": token})
        except OAuthError:
            return False
        return r.is_success or (r.status_code == 400 and "invalid_token" in r.text)


def _seconds(body: dict) -> int:
    v = body.get("expires_in")
    return int(v) if isinstance(v, int | float) and v > 0 else 0

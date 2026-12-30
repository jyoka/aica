"""Google 公式のリモートの Calendar MCP の呼び出し(Streamable HTTP)。

出典(2026-12-30 に確認): https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server と、その Tool reference
- 口は /mcp/v1self。form elicitation(確認の画面をサーバーが求める仕組み)に対応しないクライアント向けで、delete_event を含まない。
  確認の画面は aica のトークが持つ
- 使う道具は ALLOWED の 3 つだけ。予定の中身を読む道具(list_events、search_events、get_event)は、コードからも呼べない
- 1 回ごとに、その人のトークンでつなぎ、終わったら閉じる(事業者の MCP のように張りっぱなしにしない)

失敗は CalendarError。maybe_done のときは「書いたかもしれない」(送った後に答えが来なかったなど)なので、やり直さない。
Google の答えの文は、ログにも例外にも入れない。
"""

from __future__ import annotations

import asyncio
import json

import httpx
from mcp import ClientSession, McpError, types
from mcp.client.streamable_http import streamable_http_client

URL = "https://calendarmcp.googleapis.com/mcp/v1self"
LIST_CALENDARS, SUGGEST_TIME, CREATE_EVENT = "list_calendars", "suggest_time", "create_event"
ALLOWED = frozenset({LIST_CALENDARS, SUGGEST_TIME, CREATE_EVENT})
TIMEOUT = 20.0  # 1 回の呼び出し(つなぐところから閉じるまで)の上限(秒)。ターンを待たせすぎない
NOT_RUN = {400, 401, 403, 404, 429}  # 道具を動かす前に断った HTTP の状態
MAYBE_RUN = {types.CONNECTION_CLOSED, types.INTERNAL_ERROR, httpx.codes.REQUEST_TIMEOUT}  # 動かした後かもしれない JSON-RPC のエラー


class CalendarError(Exception):
    """カレンダーを呼べなかった。reason はログに出してよい種類だけ。
    auth: トークンが断られた。maybe_done: 送った後の失敗で、道具が動いたかもしれない。"""

    def __init__(self, reason: str, *, auth: bool = False, maybe_done: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.auth, self.maybe_done = reason, auth, maybe_done


class CalendarMcp:
    def __init__(self, url: str = URL, timeout: float = TIMEOUT) -> None:
        self.url, self.timeout = url, timeout

    async def call(self, access_token: str, tool: str, args: dict) -> dict:
        """道具を 1 つ呼び、結果の JSON を返す。"""
        if tool not in ALLOWED:
            raise ValueError(f"使わない道具です: {tool}")
        sent, statuses, result = False, [], None

        async def note(r: httpx.Response) -> None:
            if r.request.method == "POST" and r.status_code >= 400:
                statuses.append(r.status_code)

        try:
            async with (asyncio.timeout(self.timeout),
                        httpx.AsyncClient(headers={"Authorization": f"Bearer {access_token}"}, timeout=self.timeout,
                                          event_hooks={"response": [note]}) as http,
                        streamable_http_client(self.url, http_client=http) as (read, write, _),
                        ClientSession(read, write) as session):
                await session.initialize()
                sent = True
                # session.call_tool は結果の後に list_tools を呼び、形が違うと例外にする。予定を作った後に失敗に見えないよう、直に送る
                result = await session.send_request(
                    types.ClientRequest(types.CallToolRequest(params=types.CallToolRequestParams(name=tool, arguments=args))),
                    types.CallToolResult)
        except Exception as e:  # noqa: BLE001  SDK は HTTP の失敗を例外の束にする。種類だけを見る
            if result is None:
                raise _error(e, sent, statuses) from None
        if result.isError:
            raise CalendarError("tool_error", maybe_done=True)  # 道具の中の失敗。書く前か後かは、答えからは決められない
        return _payload(result)


def _error(e: Exception, sent: bool, statuses: list[int]) -> CalendarError:
    if statuses:
        code = statuses[-1]
        return CalendarError(f"HTTP {code}", auth=code == 401, maybe_done=sent and code not in NOT_RUN)
    if isinstance(e, McpError):
        return CalendarError(f"MCP {e.error.code}", maybe_done=sent and e.error.code in MAYBE_RUN)
    return CalendarError(type(e).__name__, maybe_done=sent)


def _payload(result: types.CallToolResult) -> dict:
    """結果の JSON(structuredContent か、テキストのブロック)。空の一覧は項目ごと省かれうる({} は「無い」)。
    JSON として読めなければ、空と取り違えないように失敗にする(道具は動いた後)。"""
    if isinstance(result.structuredContent, dict):
        return result.structuredContent
    text = "".join(c.text for c in result.content if isinstance(c, types.TextContent))
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise CalendarError("unreadable", maybe_done=True)
    return body

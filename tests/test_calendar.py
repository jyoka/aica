"""本人の Google カレンダー(task 452。line_runtime.gcal、docs/design/google-calendar.md)の台本テスト。

実 LLM も本物の Google も呼ばない: モデルは決められた順に返す偽物、Google は tests/fake_google.py(手元の HTTP の OAuth と MCP)、
事業者の MCP は本物。確かめること:
(1) Web でつなぎ、外せる。リフレッシュトークンは暗号化して置き、平文はどのファイルにもログにも無い
(2) AI に見える道具は、空き時間と予定の案だけ。つないでいない人のツールとプロンプトは、つなぐ前と同じ
(3) 承認の前は書く道具を呼ばない。承認で、プライマリに 1 件だけ作る。やめたら 0 件
(4) カレンダーが失敗しても相談は続き、失敗は本人に見える
(5) 外した後と「すべて消す」の後は、トークンが無く、カレンダーを呼べない
"""

from __future__ import annotations

import asyncio
import json
import logging
import stat
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from langchain_core.outputs import ChatGeneration, ChatResult

from line_runtime import gcal, line_channel, log_policy, purge
from line_runtime.gcal import mcp, oauth, service, store
from tests.fake_google import OWNER, READ_TOOLS, SECRET_TITLE, FakeGoogle
from tests.test_handle import ScriptedModel, call, reply
from tests.test_line_webhook import RAW_USER, REPLY, _event, _post, line_id_key  # noqa: F401  鍵のフィクスチャ(autouse)
from tests.test_line_webhook import _server as _line_server
from tests.test_talk_actions import _free_port, browser  # noqa: F401  フィクスチャ
from tests.test_talk_page import app, open_talk, stream  # noqa: F401  app はフィクスチャ

NOW = datetime(2027, 1, 4, 0, 0, tzinfo=UTC)  # 月曜の 9:00(日本時間)
HELLO = reply(["こんにちは。"])
CHECK = {"line_user_id": "me", "start_date": "2027-01-05", "end_date": "2027-01-08"}
EVENT = {"line_user_id": "me", "title": "面接 テストカフェ", "start": "2027-01-07T10:00", "end": "2027-01-07T11:00", "location": "渋谷駅"}


class Model(ScriptedModel):
    """渡されたツールの名前と会話を控える、決められた順に返す偽のモデル。"""

    tools: list = []  # noqa: RUF012
    contexts: list = []  # noqa: RUF012

    def bind_tools(self, tools, **kwargs):
        self.tools.append({getattr(t, "name", None) or t["function"]["name"] for t in tools})
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.contexts.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(service, "clock", lambda: NOW)
    monkeypatch.delenv("AICA_PUBLIC_URL", raising=False)
    with FakeGoogle() as g:
        g.patch(monkeypatch)
        yield g


@pytest.fixture
def talk(app, google, monkeypatch):  # noqa: F811
    """偽の Google につながる設定の server。talk(script) で偽のモデルを差し込む。"""
    from line_runtime import runtime

    def use(*script) -> Model:
        model = Model(script=list(script), tools=[], contexts=[])
        monkeypatch.setattr(app, "LineRuntime", lambda **kw: runtime.LineRuntime(model=model, in_memory=True, **kw))
        return model

    return SimpleNamespace(use=use, app=app, google=google)


def connect(client, google) -> object:
    r = client.post("/api/calendar/connect")
    assert r.status_code == 200, r.text
    back = urlsplit(google.approve(urlsplit(r.json()["url"]).query))
    return client.get(f"{back.path}?{back.query}")


def say(client, opened, greeting, text="お願い") -> dict:
    return stream(client, opened["user"], "message", greeting["thread"], text)[-1]


def stored_bytes(tmp_path) -> bytes:
    return b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def service_of(tmp_path, monkeypatch=None) -> service.CalendarService:
    return service.from_env(tmp_path, "", "8030")


async def linked(tmp_path, google, user="w-1") -> service.CalendarService:
    svc = service_of(tmp_path)
    q = parse_qs(urlsplit(google.approve(urlsplit(svc.start(user)).query)).query)
    await svc.finish(user, q["state"][0], q["code"][0])
    return svc


# ----------------------------- (1) つなぐ -----------------------------


def test_connecting_asks_google_for_the_narrow_scopes_and_encrypts_the_token(talk, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    for name in log_policy.SDK_LOGGERS:  # 本番の起動と同じ(server.main の quiet_sdk_loggers)。テストの後に戻す
        caplog.set_level(logging.WARNING, logger=name)
    talk.use(HELLO)
    with TestClient(talk.app.app) as client:
        open_talk(client)
        assert client.get("/api/profile").json()["calendar"] == {"status": "none"}
        url = urlsplit(client.post("/api/calendar/connect").json()["url"])
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert q["access_type"] == "offline" and q["prompt"] == "consent" and q["code_challenge_method"] == "S256"
        scopes = q["scope"].split()
        assert scopes == list(oauth.SCOPES) and "https://www.googleapis.com/auth/calendar" not in scopes
        r = connect(client, talk.google)
        assert r.status_code == 200 and "つなぎました" in r.text and r.headers["cache-control"] == "no-store"
        view = client.get("/api/profile").json()["calendar"]
        assert view["status"] == "active" and view["account"] == OWNER
    db = tmp_path / "calendar.db"
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    held = stored_bytes(tmp_path)
    for secret in (b"refresh-secret", b"access-secret", b"offline-client-secret", OWNER.encode()):
        assert secret not in held
        assert secret.decode() not in caplog.text
    # 別の人の行に写しても、鍵が違っても開けない
    box = store.TokenBox("offline-calendar-token-key-0123456789abcdef")
    blob = box.seal("w-a", {"refresh": "x"})
    assert box.open("w-a", blob) == {"refresh": "x"} and box.open("w-b", blob) is None
    assert store.TokenBox("another-calendar-token-key-0123456789abcdef").open("w-a", blob) is None


@pytest.mark.parametrize("keep", [(oauth.CALENDAR_LIST,), (oauth.EVENTS,), (oauth.CALENDAR_LIST, oauth.FREEBUSY)])
def test_a_partial_grant_is_not_connected_and_is_revoked(talk, keep):
    talk.use(HELLO)
    talk.google.scopes = " ".join(keep)
    with TestClient(talk.app.app) as client:
        open_talk(client)
        r = connect(client, talk.google)
        assert r.status_code == 400 and "許可が足りない" in r.text
        assert client.get("/api/profile").json()["calendar"] == {"status": "none"}
    assert len(talk.google.revoked) == 1


def test_the_callback_only_accepts_the_login_this_browser_started(talk):
    talk.use(HELLO, HELLO)
    with TestClient(talk.app.app) as client:
        open_talk(client)
        url = urlsplit(client.post("/api/calendar/connect").json()["url"])
        back = urlsplit(talk.google.approve(url.query))
        victim = TestClient(talk.app.app)
        victim.get("/")
        assert victim.get(f"{back.path}?{back.query}").status_code == 400  # ほかの人のブラウザで開いても、つながらない
        assert client.get(f"{back.path}?code=x&state=wrong").status_code == 400
        assert client.get(f"{back.path}?{back.query}").status_code == 200
        assert client.get(f"{back.path}?{back.query}").status_code == 400  # 2 回は使えない
        assert client.post("/api/calendar/connect").status_code == 409  # つないだまま、つなぎ直させない(前のトークンが残る)
        assert victim.get("/api/profile").json()["calendar"] == {"status": "none"}
        assert TestClient(talk.app.app).get(back.path).status_code == 401  # Cookie なし


def test_declining_at_google_or_a_late_return_does_not_connect(google, tmp_path, monkeypatch):
    async def go():
        svc = service_of(tmp_path)
        state = parse_qs(urlsplit(svc.start("w-1")).query)["state"][0]
        with pytest.raises(service.CalendarProblem):
            await svc.finish("w-1", state, "", "access_denied")
        state = parse_qs(urlsplit(svc.start("w-1")).query)["state"][0]
        monkeypatch.setattr(service, "clock", lambda: NOW + service.PENDING_TTL)
        with pytest.raises(service.CalendarProblem, match="期限"):
            await svc.finish("w-1", state, "code")
        assert not svc.connected("w-1")

    asyncio.run(go())


@pytest.mark.consent
def test_connecting_needs_its_own_consent(talk):
    from line_runtime import consent

    talk.use()
    with TestClient(talk.app.app) as client:
        client.get("/")
        opened = client.post("/api/talk/open").json()
        assert "calendar" in opened["consent"]["needed"]
        assert client.post("/api/consent", json={"kind": "terms", "version": consent.tag()}).status_code == 200
        assert client.post("/api/calendar/connect").status_code == 403
        assert client.post("/api/consent", json={"kind": "calendar", "version": consent.tag()}).status_code == 200
        assert client.post("/api/calendar/connect").status_code == 200


@pytest.mark.consent
def test_a_new_policy_version_pauses_the_calendar_until_agreed_again(talk, monkeypatch):
    from line_runtime import consent, legal

    talk.use(HELLO)

    def agree(client, *kinds):
        for kind in kinds:
            assert client.post("/api/consent", json={"kind": kind, "version": consent.tag()}).status_code == 200

    with TestClient(talk.app.app) as client:
        client.get("/")
        agree(client, "terms", "calendar")
        opened, _ = open_talk(client)
        connect(client, talk.google)
        svc, uid = client.app.state.calendar, opened["user"]
        assert svc.connected(uid)
        monkeypatch.setattr(legal, "versions", lambda: {"terms": "9.9", "privacy": "9.9"})
        agree(client, "terms")
        assert not svc.connected(uid) and client.get("/api/profile").json()["calendar"]["consented"] is False
        with pytest.raises(service.CalendarProblem, match="同意"):
            asyncio.run(svc.check(uid, "2027-01-05", "2027-01-08", 60, "09:00", "20:00"))
        agree(client, "calendar")
        assert svc.connected(uid)


@pytest.mark.consent
def test_connecting_while_everything_is_being_deleted_leaves_no_connection(talk):
    """「すべて消す」が Google の取り消しを待つ間に、別のタブで始めた接続は、同意も消えているので通らない。"""
    from line_runtime import consent

    talk.use(HELLO)
    with TestClient(talk.app.app) as client:
        client.get("/")
        for kind in ("terms", "calendar"):
            client.post("/api/consent", json={"kind": kind, "version": consent.tag()})
        opened, _ = open_talk(client)
        connect(client, talk.google)
        svc, began, late = client.app.state.calendar, threading.Event(), {}
        revoke = svc.google.revoke

        async def slow(token):
            began.set()
            await asyncio.sleep(0.5)
            return await revoke(token)

        svc.google.revoke = slow
        tab = threading.Thread(target=lambda: (began.wait(5), late.update(r=client.post("/api/calendar/connect"))))
        tab.start()
        assert client.post("/api/profile/forget").status_code == 200
        tab.join(10)
        assert late["r"].status_code == 403 and svc.store.users() == [] and opened["user"] not in svc._logins


def test_without_the_settings_nothing_changes(app, monkeypatch):  # noqa: F811
    for k in gcal.SECRET_ENVS:
        monkeypatch.delenv(k, raising=False)
    from line_runtime import consent, runtime

    model = Model(script=[HELLO], tools=[], contexts=[])
    monkeypatch.setattr(app, "LineRuntime", lambda **kw: runtime.LineRuntime(model=model, in_memory=True, **kw))
    with TestClient(app.app) as client:
        open_talk(client)
        assert "calendar" not in client.get("/api/profile").json()
        assert client.post("/api/calendar/connect").status_code == 503
        assert "calendar" not in consent.view(app.state, "w-1")["needed"]
    assert not set(gcal.TOOLS) & model.tools[0]
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "a")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "b")
    monkeypatch.setenv("AICA_CALENDAR_TOKEN_KEY", "short")  # 短い鍵では開かない
    assert not service.configured()


# ----------------------------- (2) AI に見えるもの -----------------------------


def test_the_ai_sees_only_free_time_and_the_proposal_tool(talk):
    model = talk.use(HELLO, reply(["はい。"]), call(gcal.CHECK_TOOL, CHECK), reply(["7日の10時が空いています。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        say(client, opened, g)
        before = model.tools[-1]
        assert not set(gcal.TOOLS) & before and "Google カレンダー" not in model.contexts[-1][0].content
        connect(client, talk.google)
        r = say(client, opened, g, "いつ空いてる?")
        assert r["bubbles"] == ["7日の10時が空いています。"]
    after = model.tools[-1]
    assert after == before | set(gcal.TOOLS)  # 増えるのは 2 つだけ
    assert not after & (READ_TOOLS | {"suggest_time", "create_event", "list_calendars", "update_event", "respond_to_event"})
    result = json.loads(next(m.content for m in reversed(model.contexts[-1]) if m.type == "tool"))
    assert result["free"] == [{"start": "2027-01-07T10:00:00", "end": "2027-01-07T12:00:00", "label": "1/7(木) 10:00〜12:00"}]
    assert SECRET_TITLE not in str(model.contexts) and "secret" not in str(model.contexts) and OWNER not in str(model.contexts)
    assert {t for t, _ in talk.google.calls} == {"list_calendars", "suggest_time"}
    (asked,) = talk.google.called("suggest_time")
    assert asked["attendeeEmails"] == [OWNER] and asked["timeZone"] == "Asia/Tokyo"
    assert asked["startTime"] == "2027-01-05T00:00:00" and asked["endTime"] == "2027-01-09T00:00:00"


@pytest.mark.parametrize("tool, args, wrong", [
    (gcal.CHECK_TOOL, CHECK | {"minutes": 10}, "minutes: "), (gcal.CHECK_TOOL, CHECK | {"from_time": "9:00"}, "from_time: "),
    (gcal.CHECK_TOOL, CHECK | {"to_time": "24:00"}, "to_time: "),
    (gcal.PROPOSE_TOOL, {k: v for k, v in EVENT.items() if k != "start"}, "start: "), (gcal.PROPOSE_TOOL, EVENT | {"title": 7}, "title: ")])
def test_bad_arguments_go_back_to_the_ai_without_the_user_id(talk, tool, args, wrong):
    """引数の検証で落ちたエラーの文に、置き換えた後の本人のユーザーID(Web では Cookie の値)を載せない。どの引数が誤りかは伝える。"""
    model = talk.use(HELLO, call(tool, args), reply(["もう一度調べますね。"]), reply(["はい。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        r = say(client, opened, g, "いつ空いてる?")
        say(client, opened, g, "お願い")  # 次のターンは、保存した会話から読む
    assert r["bubbles"] == ["もう一度調べますね。"]
    (error,) = [m for m in model.contexts[-1] if m.type == "tool"]
    assert error.status == "error" and wrong in error.content
    assert opened["user"] not in str(model.contexts) and opened["user"] not in json.dumps(r["tools"], ensure_ascii=False)
    assert talk.google.called("suggest_time") == []


@pytest.mark.parametrize("tool", sorted(READ_TOOLS | {"update_event", "delete_event", "respond_to_event"}))
def test_the_client_refuses_tools_outside_the_three(tool, google):
    with pytest.raises(ValueError, match="使わない道具"):
        asyncio.run(mcp.CalendarMcp().call("x", tool, {}))
    assert google.calls == []


def test_the_result_is_read_from_structured_content_or_text():
    from mcp import types

    text = types.TextContent(type="text", text='{"id": "a"}')
    assert mcp._payload(types.CallToolResult(content=[text])) == {"id": "a"}
    assert mcp._payload(types.CallToolResult(content=[text], structuredContent={"id": "b"})) == {"id": "b"}
    for bad in ("", "作りました", "[]"):
        with pytest.raises(mcp.CalendarError) as e:
            mcp._payload(types.CallToolResult(content=[types.TextContent(type="text", text=bad)]))
        assert e.value.maybe_done


# ----------------------------- (3) 案、承認、やめる -----------------------------


def _proposed(client, talk):
    opened, g = open_talk(client)
    connect(client, talk.google)
    r = say(client, opened, g, "7日の10時に面接を入れて")
    (p,) = r["calendar_proposals"]
    return opened, g, p


def test_approval_creates_exactly_one_event_on_the_primary_calendar(talk):
    model = talk.use(HELLO, call(gcal.PROPOSE_TOOL, EVENT), reply(["案を出しました。"]), reply(["ほかにありますか?"]), reply(["はい。"]))
    with TestClient(talk.app.app) as client:
        opened, g, p = _proposed(client, talk)
        assert p == {"id": p["id"], "title": EVENT["title"], "when": "1/7(木) 10:00〜11:00", "location": "渋谷駅",
                     "status": "pending", "message": ""}
        assert talk.google.called("create_event") == [] and talk.google.events == {"primary": []}  # 承認の前は書かない
        url = f"/api/calendar/proposals/{p['id']}"
        other = TestClient(talk.app.app)
        other.get("/")
        assert other.post(f"{url}/approve").json()["status"] == "gone"  # ほかの人の案は押せない
        assert talk.google.called("create_event") == []

        assert client.post(f"{url}/approve").json() == {"status": "created", "message": service.APPROVED}
        assert client.post(f"{url}/approve").json()["status"] == "created"  # 二度押しても 1 件
        assert client.post(f"{url}/reject").json()["status"] == "created"
        (made,) = talk.google.called("create_event")
        assert made == {"summary": EVENT["title"], "startTime": "2027-01-07T10:00:00", "endTime": "2027-01-07T11:00:00",
                        "timeZone": "Asia/Tokyo", "location": "渋谷駅", "notificationLevel": "NONE"}  # calendarId なし = プライマリ
        assert [len(v) for v in talk.google.events.values()] == [1] and len(talk.google.events["primary"]) == 1
        saved = client.app.state.calendar.store.proposal(opened["user"], p["id"])
        assert saved["event_id"] == talk.google.events["primary"][0]["id"]

        # 描き直した画面にも今の状態が出る。次のターンで 1 回だけ、AI に結果を渡す
        shown = client.get("/api/talk/history").json()["turns"][-1]["bot"]["calendar_proposals"]
        assert shown[0]["status"] == "created"
        say(client, opened, g, "ありがとう")
        assert "Google カレンダーに入った" in str(model.contexts[-1][-3:])
        say(client, opened, g, "またね")
        assert "予定の案に返事をしました" not in str(model.contexts[-1][-1:])
        exported = client.get("/api/profile/export")
        assert "event-1" in exported.text and "refresh-secret" not in exported.text


def test_declining_writes_nothing(talk):
    talk.use(HELLO, call(gcal.PROPOSE_TOOL, EVENT), reply(["案を出しました。"]))
    with TestClient(talk.app.app) as client:
        _, _, p = _proposed(client, talk)
        url = f"/api/calendar/proposals/{p['id']}"
        assert client.post(f"{url}/reject").json() == {"status": "rejected", "message": service.DECLINED}
        assert client.post(f"{url}/approve").json()["status"] == "rejected"  # やめた後には入らない
    assert talk.google.called("create_event") == [] and talk.google.events == {"primary": []}


def test_two_approvals_at_once_create_one_event(google, tmp_path):
    async def go():
        svc = await linked(tmp_path, google)
        pid = (await svc.propose("w-1", "面接", EVENT["start"], EVENT["end"], ""))["proposal"]["id"]
        await asyncio.gather(*(svc.approve("w-1", pid) for _ in range(4)))
        return svc.store.proposal("w-1", pid)["status"]

    assert asyncio.run(go()) == "created"
    assert len(google.events["primary"]) == 1


@pytest.mark.parametrize("change", [{"start": "あした"}, {"title": " "}, {"title": "あ" * 101}, {"end": "2027-01-07T09:00"},
                                    {"start": "2027-01-01T10:00"}, {"end": "2027-01-09T10:00"}, {"location": "あ" * 201}])
def test_a_bad_proposal_goes_back_to_the_ai(google, tmp_path, change):
    async def go():
        svc = await linked(tmp_path, google)
        a = EVENT | change
        return await svc.propose("w-1", a["title"], a["start"], a["end"], a["location"]), svc.store.proposals("w-1")

    out, saved = asyncio.run(go())
    assert "error" in out and "failed" not in out and saved == []


# ----------------------------- (4) 失敗しても相談は続く -----------------------------


@pytest.mark.parametrize("breaks", ["tool", "http", "omitted", "hang", "down"])
def test_a_calendar_failure_does_not_stop_the_consultation(talk, breaks, monkeypatch):
    talk.use(HELLO, call(gcal.CHECK_TOOL, CHECK), reply(["ご都合のよい日はありますか?"]), reply(["わかりました。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        if breaks == "tool":
            talk.google.fail["suggest_time"] = "tool"
        elif breaks == "http":
            talk.google.http_status = 503
        elif breaks == "omitted":
            talk.google.omit = True
        elif breaks == "hang":
            monkeypatch.setattr(client.app.state.calendar.mcp, "timeout", 0.0)
        else:
            monkeypatch.setattr(client.app.state.calendar.mcp, "url", f"http://127.0.0.1:{_free_port()}/mcp")
        r = say(client, opened, g, "いつ空いてる?")
        assert r["bubbles"] == ["ご都合のよい日はありますか?", service.UNAVAILABLE]
        assert SECRET_TITLE not in str(r)
        assert say(client, opened, g, "木曜")["bubbles"] == ["わかりました。"]  # 次のターンも続く


def test_an_expired_grant_asks_to_reconnect(talk, tmp_path):
    talk.use(HELLO, call(gcal.CHECK_TOOL, CHECK), reply(["ご都合は?"]), reply(["はい。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        client.app.state.calendar._access.clear()
        talk.google.grant_ok = False  # 7 日で切れたなど
        assert say(client, opened, g)["bubbles"][-1] == service.RECONNECT
        assert client.get("/api/profile").json()["calendar"]["status"] == "expired"
        assert client.app.state.calendar.store.connection(opened["user"])["secret"] is None
        assert say(client, opened, g)["bubbles"] == ["はい。"]
        talk.google.grant_ok = True
        connect(client, talk.google)
        assert client.get("/api/profile").json()["calendar"]["status"] == "active"


def test_a_refused_access_token_is_refreshed_once(google, tmp_path):
    async def go():
        svc = await linked(tmp_path, google)
        google.reject_access = {svc._access["w-1"][0]}
        out = await svc.check("w-1", "2027-01-05", "2027-01-08", 60, "09:00", "20:00")
        google.reject_access = {f"access-secret-{n}" for n in range(50)}
        with pytest.raises(service.CalendarProblem):
            await svc.check("w-1", "2027-01-05", "2027-01-08", 60, "09:00", "20:00")
        return out

    assert asyncio.run(go())["free"]


@pytest.mark.parametrize("how, status, events", [("http", "pending", 0), ("tool", "unknown", 0), ("hang", "unknown", 1)])
def test_a_failed_approval_never_creates_two_events(google, tmp_path, how, status, events):
    async def go():
        svc = await linked(tmp_path, google)
        pid = (await svc.propose("w-1", "面接", EVENT["start"], EVENT["end"], ""))["proposal"]["id"]
        if how == "http":
            google.http_status = 403
        else:
            google.fail["create_event"] = how
            svc.mcp.timeout = 1.5
        first = await svc.approve("w-1", pid)
        google.http_status, google.fail = None, {}
        return first, await svc.approve("w-1", pid)

    first, again = asyncio.run(go())
    assert first["status"] == status and first["message"]
    if status == "pending":  # 断られた: 作られていないので、もう一度押せる
        assert again["status"] == "created" and len(google.events["primary"]) == 1
    else:  # 作れたか分からない: もう一度は呼ばない
        assert again == first and "確かめ" in first["message"] and len(google.events["primary"]) == events


def test_an_approval_cut_by_a_restart_is_not_repeated(google, tmp_path):
    async def go():
        svc = await linked(tmp_path, google)
        pid = (await svc.propose("w-1", "面接", EVENT["start"], EVENT["end"], ""))["proposal"]["id"]
        svc.store.move("w-1", pid, "pending", "creating")
        return await service_of(tmp_path).approve("w-1", pid)

    assert asyncio.run(go())["status"] == "unknown" and google.events["primary"] == []


def test_the_person_picks_when_several_addresses_look_like_theirs(talk):
    talk.google.calendars.append({"id": "family@example.test", "summary": "家族"})
    talk.use(HELLO, call(gcal.CHECK_TOOL, CHECK), reply(["ご都合は?"]), call(gcal.CHECK_TOOL, CHECK), reply(["空いています。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        assert say(client, opened, g)["bubbles"][-1] == service.CHOOSE and talk.google.called("suggest_time") == []
        assert client.get("/api/profile").json()["calendar"]["choices"] == ["family@example.test", OWNER]
        assert client.put("/api/profile/calendar/account", json={"account": "x@example.test"}).status_code == 400
        assert client.put("/api/profile/calendar/account", json={"account": OWNER}).json()["calendar"]["account"] == OWNER
        assert say(client, opened, g)["bubbles"] == ["空いています。"]
    assert talk.google.called("suggest_time")[0]["attendeeEmails"] == [OWNER]


@pytest.mark.parametrize("then", [call(gcal.PROPOSE_TOOL, EVENT, "t2"), call(gcal.CHECK_TOOL, CHECK | {"end_date": "9999-12-31"}, "t2")])
def test_a_failure_is_told_even_if_the_ai_moves_on(talk, then):
    """空き時間を見られないまま案を出しても、引数を間違えて呼び直しても、見られなかったことは本人に伝わる。"""
    talk.use(HELLO, call(gcal.CHECK_TOOL, CHECK), then, reply(["どうぞ。"]))
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        talk.google.http_status = 503
        assert say(client, opened, g)["bubbles"] == ["どうぞ。", service.UNAVAILABLE]


def test_an_unreadable_answer_is_not_a_full_calendar(google, tmp_path):
    async def go():
        svc = await linked(tmp_path, google)
        google.slots = [("?", "?")]
        with pytest.raises(service.CalendarProblem):
            await svc.check("w-1", "2027-01-05", "2027-01-08", 60, "09:00", "20:00")
        google.slots = []
        return await svc.check("w-1", "2027-01-05", "2027-01-08", 60, "09:00", "20:00")

    assert asyncio.run(go())["free"] == []


@pytest.mark.parametrize("when", ["start", "running"])
def test_a_broken_database_does_not_stop_people_who_never_connected(talk, tmp_path, when):
    talk.use(HELLO, reply(["はい。"]))
    broken = b"not a database " * 100
    if when == "start":
        (tmp_path / "calendar.db").write_bytes(broken)
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        if when == "running":
            (tmp_path / "calendar.db").write_bytes(broken)
        assert say(client, opened, g)["bubbles"] == ["はい。"]
        for path in ("/api/profile", "/api/profile/export", "/api/talk/history"):
            assert client.get(path).status_code == 200
        assert client.post("/api/profile/forget").status_code == 200
        connect(client, talk.google)  # 作り直したファイルで、またつなげる
        assert client.get("/api/profile").json()["calendar"]["status"] == "active"


def test_a_locked_database_keeps_everything_on_forget(talk, monkeypatch):
    """トークンを消せないときは、消したことにしない(会話も残し、もう一度押せる)。"""
    import sqlite3

    talk.use(HELLO)
    with TestClient(talk.app.app, raise_server_exceptions=False) as client:
        opened, _ = open_talk(client)
        connect(client, talk.google)
        svc = client.app.state.calendar

        def locked(_uid):
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as m:
            m.setattr(svc.store, "forget", locked)
            assert client.post("/api/profile/forget").status_code == 500
        assert svc.connected(opened["user"]) and client.get("/api/talk/history").json()["turns"]
        assert client.post("/api/profile/forget").status_code == 200 and not svc.connected(opened["user"])


def test_removing_the_settings_removes_the_note_from_a_running_conversation(talk, tmp_path, monkeypatch):
    from line_runtime import runtime

    script = [HELLO, reply(["はい。"]), reply(["はい。"])]
    model = Model(script=script, tools=[], contexts=[])
    monkeypatch.setattr(talk.app, "LineRuntime", lambda **kw: runtime.LineRuntime(model=model, **kw))  # 会話をファイルに残す
    with TestClient(talk.app.app) as client:
        opened, g = open_talk(client)
        connect(client, talk.google)
        say(client, opened, g)
        assert "本人の Google カレンダー" in model.contexts[-1][0].content
        cookies = dict(client.cookies)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")
    with TestClient(talk.app.app, cookies=cookies) as client:
        say(client, opened, g)
        assert "本人の Google カレンダー" not in model.contexts[-1][0].content and not set(gcal.TOOLS) & model.tools[-1]
        assert client.delete("/api/profile/calendar").json()["calendar_revoke_failed"] is True


# ----------------------------- (5) 外す、すべて消す、期間で消す -----------------------------


@pytest.mark.parametrize("how", ["disconnect", "forget"])
@pytest.mark.parametrize("revoke_ok", [True, False])
def test_disconnecting_and_forgetting_destroy_the_token(talk, tmp_path, how, revoke_ok):
    model = talk.use(HELLO, call(gcal.PROPOSE_TOOL, EVENT), reply(["案です。"]), reply(["はい。"]))
    talk.google.revoke_ok = revoke_ok
    with TestClient(talk.app.app) as client:
        opened, g, p = _proposed(client, talk)
        uid, svc = opened["user"], client.app.state.calendar
        blob = sealed(tmp_path)
        r = client.delete("/api/profile/calendar") if how == "disconnect" else client.post("/api/profile/forget")
        assert r.status_code == 200 and r.json().get("calendar_revoke_failed", False) is not revoke_ok
        assert [t.startswith("refresh-secret") for t in talk.google.revoked] == [True]
        assert svc.store.connection(uid) is None and svc.store.proposals(uid) == [] and uid not in svc._access
        assert blob not in (tmp_path / "calendar.db").read_bytes()  # 暗号文も、ファイルの空き領域に残さない
        assert client.get("/api/profile").json()["calendar"] == {"status": "none"}
        before = len(talk.google.calls)
        assert client.post(f"/api/calendar/proposals/{p['id']}/approve").json()["status"] == "gone"
        with pytest.raises(service.CalendarProblem):
            asyncio.run(svc.check(uid, "2027-01-05", "2027-01-08", 60, "09:00", "20:00"))
        assert len(talk.google.calls) == before and talk.google.events["primary"] == []
        if how == "disconnect":
            say(client, opened, g)
            assert not set(gcal.TOOLS) & model.tools[-1]


def sealed(tmp_path) -> bytes:
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(tmp_path / "calendar.db")) as db:
        return db.execute("SELECT secret FROM connections").fetchone()[0]


def test_the_token_can_be_deleted_after_the_settings_are_removed(google, tmp_path, monkeypatch):
    async def go():
        await linked(tmp_path, google)
        monkeypatch.delenv("AICA_CALENDAR_TOKEN_KEY")
        svc = service_of(tmp_path)
        assert not svc.available and svc.view("w-1")["status"] == "expired"
        assert await svc.forget("w-1") is False  # Google の側は取り消せない(トークンを開けない)
        return svc.view("w-1")

    assert asyncio.run(go()) is None


def test_the_cleanup_revokes_people_who_left_and_scrubs_old_proposals(app, google, tmp_path):  # noqa: F811
    from line_runtime.runtime import LineRuntime

    old = datetime.now(UTC) - timedelta(days=365)

    async def go():
        svc = await linked(tmp_path, google, "w-0000000000000001")
        await linked(tmp_path, google, "w-0000000000000002")
        await linked(tmp_path, google, "w-0000000000000003")  # 事業者の状態に行が無い(残ってしまった接続)
        for u, seen in (("w-0000000000000001", old), ("w-0000000000000002", datetime.now(UTC))):
            app.state.update(u, lambda row, at=seen: row.__setitem__("last_seen_at", at.isoformat(timespec="seconds")))
        ids = [svc.store.add_proposal("w-0000000000000002", "古い案", NOW, NOW + timedelta(hours=1), "渋谷", old) for _ in range(2)]
        svc.store.move("w-0000000000000002", ids[0], "pending", "created", "event-9")
        async with LineRuntime(model=Model(script=[]), in_memory=True) as rt:
            await purge.purge(rt, app.state, scenario_users=[], unread_uploads={}, voice_ready={}, remove_files=lambda _: None,
                              calendar=svc)
        return svc

    svc = asyncio.run(go())
    assert svc.store.connection("w-0000000000000001") is None and len(google.revoked) == 2
    assert svc.store.users() == ["w-0000000000000002"] and svc.connected("w-0000000000000002")
    (kept,) = svc.store.proposals("w-0000000000000002")
    assert (kept["event_id"], kept["title"], kept["location"]) == ("event-9", "", "")


# ----------------------------- ログ、子プロセス、LINE -----------------------------


def test_the_access_log_drops_the_callback_query():
    log_policy.hide_secret_queries()
    log_policy.hide_secret_queries()
    access = logging.getLogger("uvicorn.access")
    for path, want in (("/calendar/callback?code=abc&state=x", "/calendar/callback"), ("/jobs?q=1", "/jobs?q=1")):
        rec = access.makeRecord(access.name, logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("ip", "GET", path, "1.1", 200), None)
        assert access.filter(rec) and want in rec.getMessage() and "abc" not in rec.getMessage()


def test_the_provider_process_does_not_get_the_google_secrets(google):
    from line_runtime.runtime import provider_connection

    assert not set(gcal.SECRET_ENVS) & set(provider_connection()["env"])


def test_line_treats_the_words_as_a_message_without_the_settings(tmp_path, monkeypatch, google):
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")
    server, fake = _line_server(tmp_path, monkeypatch, Model(script=[reply(["ふつうの返事です。"])], tools=[], contexts=[]))
    with TestClient(server.app) as client:
        _post(client, [_event("message", text="カレンダー連携")])
    assert "ふつうの返事です。" in str(fake.sent())


@pytest.mark.parametrize("on", [True, False])
def test_line_only_points_to_the_web(tmp_path, monkeypatch, google, on):
    server, fake = _line_server(tmp_path, monkeypatch, Model(script=[], tools=[], contexts=[]), AICA_PUBLIC_URL="https://aica.example.test/" if on else "")
    with TestClient(server.app) as client:
        assert _post(client, [_event("message", text="カレンダー連携")]).status_code == 200
    ((path, body),) = fake.sent()
    text = body["messages"][0]["text"]
    assert path == REPLY and RAW_USER not in text
    assert ("https://aica.example.test" in text) is on
    assert text == (line_channel.CALENDAR_GUIDE.format(url="https://aica.example.test") if on else line_channel.CALENDAR_OFF_TEXT)
    assert google.calls == []


# ----------------------------- 画面(ブラウザ) -----------------------------


@pytest.fixture
def served(talk):
    import time

    import uvicorn

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(talk.app.app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)

    def start(*script) -> str:
        talk.use(*script)
        th.start()
        until = time.monotonic() + 15
        while not srv.started:
            assert time.monotonic() < until
            time.sleep(0.05)
        return f"http://127.0.0.1:{port}"

    yield SimpleNamespace(start=start, port=port, google=talk.google)
    srv.should_exit = True
    if th.ident:
        th.join(10)


@pytest.mark.consent
def test_browser_connects_approves_and_disconnects(served, browser, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LINE_SIM_PORT", str(served.port))
    base = served.start(HELLO, call(gcal.PROPOSE_TOOL, EVENT), reply(["案を出しました。"]), call(gcal.PROPOSE_TOOL, EVENT | {"title": "見学"}, "t2"),
                        reply(["もう 1 つ出しました。"]))
    page = browser.new_context(viewport={"width": 390, "height": 800}).new_page()
    page.set_default_timeout(15000)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base)
    page.get_by_role("button", name="同意して始める").click()
    page.get_by_text("こんにちは。").wait_for()
    page.locator("button[data-view=profile]").click()
    page.get_by_role("button", name="Google カレンダーをつなぐ").click()
    page.get_by_text("すべてのカレンダーの予定の表示と編集").wait_for()
    page.get_by_role("button", name="同意して Google の画面へ").click()
    page.get_by_text("Google カレンダーをつなぎました。").wait_for()  # 偽物の Google の画面を通って戻る
    page.get_by_role("link", name="トークに戻る").click()
    page.get_by_text("こんにちは。").wait_for()
    box = page.locator("#t")
    for text in ("面接を入れて", "見学も入れて"):
        box.fill(text)
        box.press("Enter")
        page.locator(".cal-card").nth(0 if text.startswith("面接") else 1).get_by_role("button", name="カレンダーに入れる").wait_for()
    assert served.google.called("create_event") == []
    page.locator(".cal-card").nth(0).get_by_role("button", name="カレンダーに入れる").click()
    page.get_by_text(service.APPROVED).wait_for()
    page.locator(".cal-card").nth(1).get_by_role("button", name="やめる").click()
    page.get_by_text(service.DECLINED).wait_for()
    assert len(served.google.events["primary"]) == 1
    page.reload()
    page.get_by_text(service.APPROVED).wait_for()  # 描き直しても、ボタンは出ない
    assert page.locator(".cal-card button").count() == 0
    page.locator("button[data-view=profile]").click()
    page.get_by_text(f"つないでいます({OWNER})").wait_for()
    row = page.locator("[data-key=calendar]")
    row.get_by_role("button", name="接続を外す").click()
    row.get_by_role("button", name="接続を外す").last.click()
    page.get_by_text("つないでいません").wait_for()
    assert len(served.google.revoked) == 1 and errors == []


@pytest.mark.consent
def test_browser_asks_again_when_the_consent_was_lost_elsewhere(served, browser, monkeypatch):  # noqa: F811
    """プロフィール画面を開いたまま、別のタブで「すべて消す」をした: 断られた後にもう一度押すと、同意の画面が出てつなげる。"""
    from line_runtime import consent

    monkeypatch.setenv("LINE_SIM_PORT", str(served.port))
    base = served.start(HELLO, HELLO)
    page = browser.new_context(viewport={"width": 390, "height": 800}).new_page()
    page.set_default_timeout(15000)
    page.goto(base)
    page.get_by_role("button", name="同意して始める").click()
    page.get_by_text("こんにちは。").wait_for()
    assert page.request.post(f"{base}/api/consent", data={"kind": "calendar", "version": consent.tag()}).ok
    page.reload()
    page.get_by_text("こんにちは。").wait_for()
    page.locator("button[data-view=profile]").click()
    go = page.get_by_role("button", name="Google カレンダーをつなぐ")
    go.wait_for()
    assert page.request.post(f"{base}/api/profile/forget").ok
    go.click()
    page.locator("[data-key=calendar] .perr", has_text="同意").wait_for()
    go.click()
    page.get_by_role("button", name="同意して Google の画面へ").click()
    page.get_by_text("Google カレンダーをつなぎました。").wait_for()

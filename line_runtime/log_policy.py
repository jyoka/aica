"""ログに値を出さない決まり(docs/design/privacy.md の 3.4、LLD の 8 章)。Web プロセスと音声ワーカーが共用する。

ログに出してよいのは、ユーザーID、イベントや処理の種類、件数、値があるかないか、例外の型名だけ。
本人の発言、希望、文字起こし、ファイル名、例外の文は出さない(API のエラーの文に、送った本文が入ることがある)。
SDK は INFO や DEBUG で送った本文や応答を出しうるので、本番では SDK のロガーを WARNING にする。
"""

from __future__ import annotations

import logging

# 本番で WARNING にする SDK のロガー(下のロガーも含む)。livekit は livekit-agents の本体とプラグイン。
# aiosqlite(会話の保存)は DEBUG で、読み書きした会話の中身を出す
SDK_LOGGERS = ("livekit", "openai", "anthropic", "httpx", "httpx2", "httpcore", "httpcore2", "aiosqlite",
               "langchain", "langgraph", "langsmith", "mcp")


# 認可コードなどがクエリに付く画面(Google から戻ってくる URL)。uvicorn のアクセスログはクエリも書くので、パスだけにする
SECRET_QUERY_PATHS = ("/calendar/callback",)


class _HideQuery(logging.Filter):
    """uvicorn.access の行(引数は、接続元、メソッド、クエリつきのパス、HTTP の版、状態)から、SECRET_QUERY_PATHS のクエリを外す。"""

    def filter(self, record: logging.LogRecord) -> bool:
        a = record.args
        if isinstance(a, tuple) and len(a) == 5 and str(a[2]).partition("?")[0] in SECRET_QUERY_PATHS:
            record.args = (*a[:2], str(a[2]).partition("?")[0], *a[3:])
        return True


def hide_secret_queries() -> None:
    """Web プロセスの起動のときに呼ぶ(何度呼んでも 1 つ)。"""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HideQuery) for f in access.filters):
        access.addFilter(_HideQuery())


def _is_sdk_logger(name: str) -> bool:
    return any(name == p or name.startswith(p + ".") for p in SDK_LOGGERS)


def quiet_sdk_loggers() -> None:
    """SDK のロガーと、もうある下のロガーを WARNING にする。

    下のロガーにもレベルを付ける: livekit-agents の CLI は、レベルの無い(NOTSET の)自分のロガーとプラグインのロガーを
    起動のレベル(INFO)にするので、親だけ WARNING にしても効かない。"""
    names = [n for n in logging.Logger.manager.loggerDict if _is_sdk_logger(n)]
    for name in (*SDK_LOGGERS, *names):
        logging.getLogger(name).setLevel(logging.WARNING)

"""本人の Google カレンダー(task 452。docs/design/google-calendar.md)。

Google 公式のリモートの Calendar MCP に、本人のトークンで、呼ぶたびに短くつなぐ。事業者の MCP(provider_mcp)とは別の口で、
セッションもトークンも人ごとに分ける。

- トークの AI に見せる道具は 2 つだけ(TOOLS)。空き時間を見る(check)と、予定の案を出す(propose)。予定の題や場所は読めない
- 予定を作るのは、本人がトークの「カレンダーに入れる」を押したときだけ。ランタイム(service.approve)がコードで create_event を呼ぶ
- 設定(CLIENT_ID_ENV、CLIENT_SECRET_ENV、TOKEN_KEY_ENV)がそろったときだけ開く。無ければ今までと同じ動き

部品: store(暗号化したトークンと予定の案)、oauth(Google のログイン)、mcp(MCP の呼び出し)、service(それらをまとめる)。
ここには名前だけを置く(agent と runtime が、部品を読み込まずに使う)。
"""

from __future__ import annotations

CLIENT_ID_ENV = "GOOGLE_OAUTH_CLIENT_ID"
CLIENT_SECRET_ENV = "GOOGLE_OAUTH_CLIENT_SECRET"
TOKEN_KEY_ENV = "AICA_CALENDAR_TOKEN_KEY"
SECRET_ENVS = (CLIENT_ID_ENV, CLIENT_SECRET_ENV, TOKEN_KEY_ENV)  # 事業者の子プロセスには渡さない(runtime.provider_connection)

CHECK_TOOL = "check_calendar_availability"
PROPOSE_TOOL = "propose_calendar_event"
TOOLS = (CHECK_TOOL, PROPOSE_TOOL)

# システムプロンプトに付ける案内。カレンダーをつないでいる人の、Web のトークだけ(agent.ScenarioMiddleware)
PROMPT_NOTE = f"""# 本人の Google カレンダー
本人がこのトークに Google カレンダーをつないでいる。
- 面接、見学、応募の準備などの日時を決めるときは、{CHECK_TOOL} で空き時間を見てから候補を出す。見えるのは空いている時間だけで、予定の名前や場所は見えない。
- 予定を入れてほしいと言われたら、{PROPOSE_TOOL} で案を出す。案は、画面に「カレンダーに入れる」「やめる」のボタンつきで出る。本人が押したときだけ予定が入る。押される前に「入れました」と言わない。
- 案の中身(題、日時、場所)は画面に出るので、吹き出しでは繰り返さない。予定を変える、消す、招待に返事をすることはできない。
- 結果に failed があれば、カレンダーを使えなかったことは画面が本人に伝える。繰り返さず、本人に都合を聞くなどして相談を続ける。
"""

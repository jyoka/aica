# 設計: 本人の Google カレンダーをつなぐ(第 1 段階)

- 状態: 実装した(task 452、2026-12-30)。テストは偽物の Google だけ。**本物の Google には、まだ 1 回もつないでいない**
- コード: `line_runtime/gcal/`。流れの図は [HLD の 4.12](../architecture/hld.md#412-google-カレンダー)、細かい動きは [LLD の 4.13](../architecture/lld.md#413-google-カレンダー)
- 運用の決定は [Architecture Brief の関門 5](../architecture.md#google-カレンダーの連携task-452)、設定の手順は [docs/deploy/render.md](../deploy/render.md#google-カレンダー-運営者)

## 結論

- Google 公式のリモートの Calendar MCP に、本人のトークンでつなぐ
- AI は、空いている時間を見ることと、予定の案を出すことだけができる。予定の中身は読めない
- 予定は、本人が「カレンダーに入れる」を押した後に、コードがプライマリカレンダーへ 1 件作る
- 第 1 段階は、Web のトークと、登録したテストユーザーだけ

## 決めたこと

| 決めたこと | 理由 | 選ばなかった案 |
|---|---|---|
| 公式の MCP(`/mcp/v1self`)を使う | Google が、外部の AI エージェントに MCP(か `gwscli`)を使うよう求めている。MCP のクライアントはもうあり、動かす場所も要らない | Calendar API を直に呼ぶ(2027-02-01 から、外部の AI エージェントはどの Tier でも Standard Tier の枠までになる)。OSS の MCP サーバーを自分で動かす |
| `/mcp/v1` ではなく `/mcp/v1self` | `/mcp/v1` は、確認の画面をサーバーが求める仕組み(form elicitation)に対応したクライアント向け。aica は確認の画面をトークに持つ | `/mcp/v1` に対応する |
| 空き時間は `suggest_time` で見る | 公式の MCP に、空き時間だけを返す道具はこれしか無い | `list_events` で予定を読む(中身が見える) |
| 本人のアドレスは `list_calendars` から決める | `suggest_time` にアドレスが要る。一覧に「本人のもの」の印は無いので、人のアドレスが 2 つ以上なら本人に選んでもらう | `openid email` の許可を足す(求める許可が増える) |
| `create_event` に `calendarId` を渡さない | 公式の説明で、省くとプライマリになる。文字列 `primary` が通るかは書かれていない | 選んだアドレスを渡す(選び間違えると、別のカレンダーに入る) |
| 招待も通知も付けない(`notificationLevel: NONE`) | 本人の予定だけを作る。ほかの人にメールを送らない | - |
| AI の道具と、MCP の道具を分ける | MCP の道具をそのまま見せると、書く道具と読む道具まで AI に渡る。間に 2 つの道具を置き、返すものを絞る | MCP の道具の一覧を絞って渡す |
| つないでいない人には、道具も案内も渡さない | つながない人の相談を、今と同じにする | いつも渡し、使うと断る |
| LINE は Web の URL を案内するだけ | LINE の本人に結んだリンクは、ほかの人に開かせると、その人のカレンダーを自分の LINE につなげてしまう。LIFF の中では Google のログインを出さない | LINE の本人に結んだリンクを送る |

## 失敗の扱い

- 空き時間を見られない: 相談は続ける。「Google カレンダーを確認できませんでした。カレンダーなしで相談を続けます。」を、コードが返信に足す
- 予定を作る前に断られた(400、401、403、404、429、つながらない): 案はそのまま残り、もう一度押せる
- 予定を作れたか分からない(答えが来ない、500 番台、道具の中の失敗、途中の再起動): **やり直さない。** 二重に入るのを防ぐため。本人に Google カレンダーを見てもらう
- `calendar.db` を読めない: カレンダーをつないでいない人と同じ動きにして、相談は続ける。ファイルが壊れていたら消して作り直す(全員がつなぎ直し)
- 規約かポリシーの版が上がった: カレンダーの同意を取り直すまで、カレンダーを使わない
- つないだまま、つなぎ直すことはできない: 前のトークンが Google に残るので、先に「接続を外す」を押してもらう
- 接続が切れた: トークンを消し、つなぎ直しを案内する

## 分かっている弱い所

- **接続は 7 日で切れる。** 公開の状態がテストの間の、Google の決まり。毎週つなぎ直しになる
- `calendar.events` は広い許可で、予定を作るのに要る許可はこれより狭くできない。aica の側で、呼べる道具を 3 つに絞っている
- `/mcp/v1self` でも、道具によっては form elicitation が無いと断られることがある(公式の説明)。`create_event` が断られるかは、本物で試すまで分からない。
  断られたときは「予定は作られていません」と出る
- 本物の MCP サーバーと、使っている SDK(`mcp` 1.x)の版が合うかは、確かめていない
- 同じ Google アカウントを 2 つのブラウザでつなぐと、片方で外したとき、Google の側でもう片方も切れることがある(取り消しはアカウントとアプリの組に効くはず。試していない)。
  切れたほうには、つなぎ直しを案内する
- 1 日 5,000 回の枠は、全員の合計。つなぐたびの `initialize` も数えるのかは、文書から分からない
- バイト探しと正社員のヒアリングの途中では使えない。その間はトークの AI を呼ばないため

## 次の段階(このカードではしない)

- テストユーザー以外に開く: Google のアプリの確認が要る。7 日で切れることも無くなる
- LINE のトークで使う: LINE の本人と Google のアカウントを、安全に結ぶ方法が要る
- 予定を直す、消す、招待に返事をする

## 出典

2026-12-30 に確かめました。ページに更新日は出ていませんでした。

- [Calendar MCP サーバーの設定](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server)、[Tool reference](https://developers.google.com/workspace/calendar/api/v3/reference/mcp)(口、道具、引数、許可)
- [form elicitation](https://developers.google.com/workspace/guides/mcp-elicitation)(`/mcp/v1` と `/mcp/v1self` の違い)
- [枠と料金](https://developers.google.com/workspace/guides/quota-pricing)(Standard Tier、1 日 5,000 回)
- [OAuth 2.0(Web サーバーのアプリ)](https://developers.google.com/identity/protocols/oauth2/web-server)(オフラインの許可、一部だけの許可、取り消し)
- [OAuth 2.0 の概要](https://developers.google.com/identity/protocols/oauth2)(テストの間は、リフレッシュトークンが 7 日で切れる)

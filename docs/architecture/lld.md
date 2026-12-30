# LLD: aica の詳細設計

[hld.md](hld.md) の部品の中身です。パッケージとモジュール、プロセス、HTTP の口と事業者のツール、主な流れ、
保存するデータの形、外部の呼び出し、失敗の扱い、テストで守っている約束を書きます。

- 2026-10-11 の main(`7c73893`)のコードから書き起こしました。コードと食い違ったら、コードが正です
- 語は HLD の 10 章「用語」に従います。コードの名前(`line_user_id`、`ScenarioMiddleware` など)は、そのコードを指すときだけ使います
- 関数名はモジュールの名前と一緒に書きます。行番号は変わるので書きません(`grep -n "def <名前>" <ファイル>` で探します)
- 書く中で見つけた設計の問題は [review-2026-10.md](review-2026-10.md) にまとめました(R17 から後は、この文書を書く中で足したもの)
- 4.7 と 4.8 の後半、4.9、4.10、5.3 の後半、5.7 の件数、10 章の履歴書の読み取りは、README を書き直したとき(jyoka/tasks#167)に README から移しました
- LINE のチャネル(4.11)は jyoka/tasks#177 で足しました
- 事業者のツールが行動を要約から読むところ(5.8 の後半、`behavior.py`)は task 181 で足しました
- LINE のアカウント連携(4.12、5.9、`accounts.py`、`fake_line.py`)は task 182 で足しました
- レジュメ・アーケードの画面(1.1 の `static/arcade/`、3.1 の口、4.10 の終わり、10 章の node のテスト)は task 187 で足しました
- レジュメ・アーケードの AI と下書き(1.9、1.10、`provider_mcp/arcade.py`、3.1 の `/api/arcade/…`、4.10 の終わり、5.1、5.3、5.5 の `arcade`)は task 188 で足しました
- LINE のアプリで遊ぶゲーム(`arcade.liff_configured`、LINE のトークから LIFF 画面で使う操作の `/api/liff/arcade/…`、`arcade-ai.js` の LIFF)は task 219 で足しました

## 1. パッケージの構成

```mermaid
flowchart TB
    subgraph lr["line_runtime(LINE 側)"]
        server["server.py<br/>FastAPI の app、Cookie の照合、LIFF 画面"]
        turn["turn.py<br/>イベントの受け付けとターン"]
        runtime["runtime.py<br/>LineRuntime、render、history"]
        agent["agent.py<br/>build_agent、LineReply、middleware"]
        quota["quota.py<br/>DailyQuota"]
        ledger["ledger.py<br/>Ledger、PRICES"]
        purge["purge.py<br/>期間で消す掃除"]
        vreply["voice_reply.py、resume_confirm.py<br/>LLM を使わない返信"]
        llm["llm.py<br/>模擬ユーザー、ジャッジ、ゲームの SDK 呼び出し"]
        areply["arcade_reply.py<br/>ゲームの下書きの知らせ"]
    end
    subgraph dm["provider_mcp(事業者側)"]
        mcp["server.py<br/>FastMCP jobs-mcp"]
        logic["logic.py<br/>業務ロジック"]
        profile["profile.py<br/>プロフィールを見る、直す、消す"]
        data["data.py<br/>State、BaitoJob、now"]
        retention["retention.py<br/>最後の利用、期間で外す行"]
        emb["embedding.py<br/>意味検索"]
        darc["arcade.py<br/>遊びの記録、ゲームの下書き"]
    end
    subgraph ra["resume_arcade"]
        stages["stages.py、prompts.py、schemas.py<br/>段ごとの指示、呼び出し、事実の確かめ"]
        adraft["draft.py<br/>resume_draft.markdown の呼び名"]
    end
    subgraph rl["resume_lines"]
        lines["__init__.py<br/>数字の検出、空欄、事実の確かめ"]
    end
    subgraph ri["resume_intake"]
        extract["extract.py"]
    end
    subgraph rd["resume_draft"]
        rdraft["schema.py、pii.py、markdown.py<br/>Resume Draft の形、個人情報の決まり、書類の Markdown"]
    end
    subgraph vr["voice_resume(音声ワーカー)"]
        vagent["agent.py<br/>entrypoint"]
        advisor["advisor.py<br/>ResumeAdvisor"]
        vprovider["provider.py<br/>ProviderMCP"]
        vout["drafter.py、outputs.py、render.py"]
        vtoken["livekit_token.py"]
    end

    server --> runtime --> agent
    server --> turn
    turn --> runtime
    turn --> quota
    turn --> logic
    server --> quota
    runtime --> ledger
    ledger --> quota
    server --> purge
    purge --> runtime
    purge --> retention
    turn --> retention
    profile --> retention
    retention --> data
    server --> vreply
    server --> profile
    server --> logic
    server --> extract
    server --> vtoken
    runtime --> vreply
    mcp --> logic
    profile --> logic
    logic --> data
    logic --> emb
    logic --> rdraft
    profile --> rdraft
    server --> rdraft
    vreply --> rdraft
    extract --> rdraft
    vout --> rdraft
    vagent --> advisor --> vprovider
    advisor --> vout
    server --> stages --> llm
    server --> adraft --> rdraft
    server --> darc
    server --> areply
    stages --> lines
    darc --> lines
    darc --> rdraft
    rdraft --> lines
    logic --> darc
    profile --> darc
    vprovider -. "子プロセスとして起動" .-> mcp
    agent -. "MCP" .-> mcp
```

パッケージの間の依存は HLD の 3.2 にあります。ここでは各パッケージの中を書きます。

### 1.1 line_runtime

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `server.py` | Web サーバー。FastAPI の `app` と `lifespan`、Cookie と本人の確かめ、イベントの結果の HTTP と NDJSON への書き出し、プロフィール、音声相談、履歴書のアップロード、LIFF 画面、LINE の webhook、ゲームの AI と下書き(4.10 の終わり) | `arcade_start`、`arcade_ai`、`arcade_save`、`_arcade_start`、`_arcade_ai`、`_arcade_save`、`arcade_client`、`liff_arcade_draft`、`_arcade_draft_page`、`_arcade_draft_edit`、`_issue`、`_owner`、`_require_own`、`_page_user`、`_require_internal`、`_client_ip`、`_admit`、`_deps`、`event`、`event_stream`、`_error_text`、`_remove_voice_files`、`profile_export`、`internal_purge`、`_purge`、`_purge_daily`、`line_webhook`、`line_api`、`_line_kind`、`_line_handle`、`_line_user_events`、`_line_messages`、`_line_link_start`、`_line_data`、`_forget_all`、`account_link`、`_line_turn`、`_unlink`、`provider_login_page`、`provider_login`、`dev_link_start`、`dev_link_unlink`、`fake_line_account_link`、`line_login`、`_liff_page_user`、`_liff_shell`、`liff_session`、`liff_line_entry`、`liff_line_resume`、`liff_line_voice_draft`、`liff_line_form`、`liff_line_submit`、`liff_line_voice`、`liff_line_resume_upload`、`liff_line_arcade`、`liff_line_arcade_game`、`liff_line_arcade_draft`、`liff_arcade_start`、`liff_arcade_ai`、`liff_arcade_save`、`liff_voice_start`、`liff_voice_wait`、`liff_resume_upload`、`_voice_token`、`_line_push`、`liff_line_mic_check`、`liff_mic_check_log`、`legal_page`、`DEMO_FORM_VALUES` |
| `line_channel.py` | LINE のチャネル(4.11)。署名、LINE のユーザーID、再送の見分け、返信を LINE のメッセージにする、Messaging API の呼び出し、アカウント連携の文とボタン(4.12)、データを見る、消すの文と確かめ(4.11)。FastAPI に依存しない | `verify_signature`、`line_user`、`id_key`、`check_id_key`、`IdKeyError`、`check_internal_key`、`InternalKeyError`、`LINE_ID`、`SeenEvents`、`to_messages`、`LineApi`(`link_token` を含む)、`configured`、`public_url`、`ACTION_NOTES`、`FAILED_TEXT`、`link_command`、`link_messages`、`account_link_url`、`LINK_TEXT`、`UNLINK_TEXT`、`data_command`、`forget_postback`、`forget_ask_messages`、`data_view_messages`、`VIEW_DATA_TEXT`、`FORGET_DATA_TEXT`、LIFF(4.11): `liff_configured`、`liff_url_of`、`liff_page_url`、`liff_features`、`LIFF_ACTIONS`、`LineLogin`、`liff_session`、`liff_session_user` |
| `fake_line.py` | 偽物の LINE のアカウント連携のところ(4.12)。linkToken の発行、accountLink の画面、webhook のイベントと署名。テストと開発者画面で使う | `FakeLinePlatform`、`account_link_event`、`signed_webhook`、`LINK_TOKEN_TTL` |
| `turn.py` | イベントの受け付けとターンの決まり。`event` と `event_stream` が共通に使う。FastAPI に依存しない | `accept`、`run`、`reply_of`、`BadTurn`、`TurnFailed`、`TurnDeps`、`Turn`、`stale_thread`、`profile_notice`、`record_open`、`track_status`、`upload_facts`、`LIMIT_REASON` |
| `runtime.py` | LineRuntime。1 ターンを進め、会話を保存し、返信を描く。ハーネスの相談(アルバイト・パートと正社員)のターンは `_harness_turn` が受け持つ | `EVENTS`、`event_input`、`voice_event`、`provider_connection`、`HARNESSES`、`chat_tools`、`LineRuntime`(`conversations_of`、`_read_summary`、`_harness_turn`、`_harness_call`)、`render`、`history`、`track_switch`、`greeting_entries`、`usable_entries`、`is_arcade_entry`、`_cards_in`、`CARD_KEYS` |
| `agent.py` | エージェント。LINE の共通ルール(`PLATFORM_PROMPT`)と返信の形、今の窓口の案内 | `LineReply`、`Button`、`LineState`、`channel_note`、`ScenarioMiddleware`、`TurnCallLimitMiddleware`、`PinUserMiddleware`、`build_model`、`build_agent` |
| `quota.py` | ターン数の上限と、ターンとは別の 1 日の回数(`take_daily`。AI つきのゲームの遊び) | `DailyQuota`、`ip_key`、`person`、`today`、`limit_reply` |
| `ledger.py` | 費用台帳と料金表。`python -m line_runtime.ledger` で集計する。90 日を過ぎた行を日ごとの合計にし、「すべて消す」でその人の行のユーザーIDを外す(5.3) | `PRICES`、`cost_usd`、`Ledger`(`fold_old`、`forget`、`rows_of`)、`fold`、`summarize`、`ID_TTL`、`FOLDED`、`DAILY_TOTAL` |
| `purge.py` | 期間で消す掃除(4.6)。Web プロセスの中で走る。CLI `python -m line_runtime.purge` は内部の口を呼ぶだけ | `purge`、`main`、`CONVERSATION_TTL`、`EVERY`、`INTERNAL_PATH` |
| `gcal/` | 本人の Google カレンダー(4.13)。`store.py`(暗号にしたトークンと予定の案の SQLite)、`oauth.py`(Google のログイン、更新、取り消し)、`mcp.py`(公式の Calendar MCP の呼び出し)、`service.py`(それらをまとめ、エージェントの道具と承認を持つ)。FastAPI に依存しない | `CalendarStore`、`TokenBox`、`GoogleOAuth`、`SCOPES`、`CalendarMcp`、`ALLOWED`、`CalendarService`(`start`、`finish`、`forget`、`tools`、`approve`、`reject`、`overlay`、`notice`)、`from_env`、`configured` |
| `baito_cards.py` | アルバイトの相談を 1 タップで始めるカード(入口、職種の結果)。ハーネスのターンの結果の `card` を、LINE の Flex(暗い色、static の PNG)と Web の文の形にする(下の「アルバイト・パートの相談(ハーネス)」) | `flex`、`text`、`view`、`entry_flex`、`result_flex`、`icon_url`、`CARD_BG` |
| `progress_ui.py` | プロフィールが育つのを見せる部品(帯、プロフィールカード、完成)。ハーネスがターンの結果に足した `progress` から 0〜1 つ選び、LINE の Flex と文の形を作る。アルバイトと正社員で使う(下の「アルバイト・パートの相談(ハーネス)」) | `build`、`choose`、`mode`、`band_flex`、`card_flex`、`complete_flex`、`band_text`、`card_text`、`complete_text`、`profile_rows`、`flex_text`、`flex_chars`、`MODE_ENV`、`BAND_SIZE`、`BAR_COLOR` |
| `career_ui.py` | 正社員のヒアリングの形 D の部品(「始める」の 1 枚、職歴カード、まとめ、全部の完成のカルーセル)を Flex と文の形にする。帯とプロフィールカードは `progress_ui` を使う。どれを付けるかは事業者の `career/ui.py` が決める(下の「正社員の相談(ハーネス)」) | `build`、`start_flex`、`career_card_bubble`、`review_flex`、`complete_flex`、`flex_lines`、`flex_text`、`STAMP_PATH` |
| `voice_reply.py` | 音声相談の結果をトークに続ける返信(LLM を使わない) | `voice_reply`、`summary_bubble`、`voice_history_reply`、`draft_button` |
| `arcade_reply.py` | ゲームで下書きを保存したとき、トークに続ける返信(LLM を使わない。`LineRuntime.add_arcade_result` で足す) | `arcade_reply`、`arcade_history_reply` |
| `resume_confirm.py` | 履歴書をアップロードした直後の確認の吹き出し(LLM を使わない) | `resume_bubbles`、`skill_heading`、`RESUME_LABEL` |
| `llm.py` | 模擬ユーザー、ジャッジ、ゲームの AI が SDK を直接呼ぶところの、プロバイダの違いの吸収。`parse(with_usage=True)` は使った量も返す(費用台帳の形) | `client`、`parse`、`usage_of`、`text` |
| `config.py` | 設定と `.env` の読み込み | `PROVIDER`、`MODEL`、`EFFORT`、`PROVIDER_MCP_URL`、`DATA_DIR`、`load_env` |
| `legal.py` | 利用規約とプライバシーポリシーの画面と版(4.10)。原文 `docs/legal/*.md` を HTML にする(見出し、段落、箇条書き、表、太字、リンクだけ)。FastAPI に依存しない | `TERMS_VERSION`、`PRIVACY_VERSION`、`versions`、`DOCS`、`URLS`、`DEMO_NOTE`、`page`、`to_html`、`footer_html`、`links_html`、`version_in` |
| `static/` | 画面。`talk.html`(トーク画面)、`dev.html`(開発者画面)、共通部品 `talk-core.js`、`talk-core.css` | - |
| `static/arcade/` | レジュメ・アーケード(4.10 の終わり)。ハブ `resume-arcade.html`、8 本のゲーム `<game>.html`、日本語の答えの判定の共通部品 `arcade-ja.js`、AI と保存の API を呼ぶ共通部品 `arcade-ai.js` | - |

```mermaid
classDiagram
    class LineRuntime {
        agent: create_agent のグラフ
        tools: 事業者のツール
        ledger: Ledger
        _locks: ユーザーごとの asyncio.Lock
        _threads: ユーザーごとの会話の番号
        _running: 進行中のターン
        handle(user_id, event, text, facts, talk_thread, notice)
        handle_stream(...)
        conversation(user_id)
        add_voice_result(user_id, reply)
        close_conversation(user_id)
        forget(user_id)
        user_lock(user_id)
        current_thread(user_id)
    }
    class LineReply {
        bubbles: 1〜3
        quick_replies: 0〜4
        job_ids: 0〜3
        buttons: Button
        actions: resume_upload / voice_consult
    }
    class Ledger {
        path
        rows
        record(user_id, event, model, usage)
    }
    class DailyQuota {
        limit、ip_limit、ip_ids、total_limit、total_ids
        try_take(user_id, ip)
        refund(user_id, ip)
        available(user_id, ip)
        admit(user_id, ip)
    }
    class ScenarioMiddleware {
        awrap_model_call: 指示に事業者の Prompt を足す(ユーザーIDは載せない)
    }
    class TurnCallLimitMiddleware {
        awrap_model_call: 1 ターンのモデルの呼び出しを 10 回までにする
    }
    class PinUserMiddleware {
        awrap_tool_call: line_user_id を会話のユーザーに固定する
    }
    LineRuntime --> Ledger
    LineRuntime ..> LineReply : 構造化出力
    LineRuntime ..> ScenarioMiddleware : build_agent
    LineRuntime ..> TurnCallLimitMiddleware : build_agent
    LineRuntime ..> PinUserMiddleware : build_agent
```

エージェントは `build_agent` が LangChain の `create_agent` で作ります。

- middleware は外側から `ScenarioMiddleware`、`TurnCallLimitMiddleware`、`AnthropicPromptCachingMiddleware`(OpenAI では何もしない)、`PinUserMiddleware` の順です
- `TurnCallLimitMiddleware` は、1 ターン(最後の本人の入力より後)のモデルの呼び出しを `MAX_MODEL_CALLS_PER_TURN`(10)回までにします。
  10 回目の指示には、ツールを呼ばずに返信するよう添え書き(`LAST_CALL_NOTE`)を足します。それでもツールを呼んだら、11 回目はモデルを呼ばずに
  決まった返信(`TURN_LIMIT_REPLY`。うまくまとめられなかったので短く聞き直してほしい)でターンを終えます。この返信は LLM を呼んでいないので、
  費用台帳と画面の `llm` の行には載せません(`additional_kwargs` の `turn_limit`)
- `ScenarioMiddleware` は、指示を `PLATFORM_PROMPT` + 入口の事業者の Prompt + 窓口 + `USER_NOTE` にします。入口は会話の state(`entry`)から読みます。
  ユーザーIDは載せません。`USER_NOTE` は「ツールの `line_user_id` には `me`(`PINNED_USER`)を入れる」で、`PinUserMiddleware` が
  会話の state の `line_user_id` に置き換えます。ツールがエラーを返したら、文に載った本当の ID を `me` に戻し、
  検証のエラーに載る引数の写し(`input_value={...}`)を落としてから、LLM と会話の保存に渡します(`_hide_user`)。指示はユーザーごとに変わらないので、プロンプトキャッシュも壊しません。
  窓口(`channel_note`)は state の `channel`(`web` / `line`)と `channel_features`(LINE で LIFF 画面で使えるもの)から作り、
  LINE で使えないもの(履歴書の読み込み、音声相談、レジュメ・アーケード)は勧めず、`actions` も付けないよう書きます。
  LIFF の設定があれば、レジュメ・アーケードは要約の `arcade_url` をボタンにでき、AI と保存も LINE の本人で使えると書きます。
  `channel` と `channel_features` は、ターンのたびに `turn.accept` → `LineRuntime.handle_stream` が入力と一緒に state に書きます
  (Web と評価は既定の `web`。LINE の webhook と LIFF 画面からのターンは `line` と `line_channel.liff_features()`)。
  本番のトーク画面(`/api/event`、`/api/event/stream`)は `line_channel.web_features()` を渡し、LiveKit の設定が無ければ
  窓口を `WEB_NO_VOICE_NOTE`(音声相談を勧めない)にします。Web の features が空(評価、テスト)なら 3 つとも使える扱いです
  窓口はシナリオの後に置くので、どの窓口でもシナリオまでの指示は同じです
- 返信は `ProviderStrategy(LineReply)` の構造化出力です。プロフィールの進み具合の部品(`progress`)と、1 タップで始めるカード
  (`baito_card`)は `LineReply` に入れません。
  バイトの相談のターン(`_harness_turn`)がコードで、保存する AI メッセージの `additional_kwargs` に置き、`render` はそこからだけ読みます
  (モデルの出力からは取らない。返信の本文の JSON にも入れないので、相談の後にトークの AI が読む会話が Flex の JSON で長くならない)
- `build_model` は `config.PROVIDER` で `ChatAnthropic`(既定)か `ChatOpenAI`(Responses API、`reasoning.effort`)を作ります。
  `ChatAnthropic` は `claude-sonnet-5-5` に次を送ります(Claude Sonnet 5.5 で 400 になる組み合わせを避ける。`tests/test_anthropic_request.py`)
  - 思考は `{"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}` と、ベータのヘッダー
    `thinking-binding-controls-2026-08-01`。`disabled` は Sonnet 5.5 では 400 です。思考のブロックはそれを作ったときの system・tools・
    前のメッセージに結びつき、2026-08-31 以降に作ったアカウントでは変わっていれば 400 です。最後の 1 回の添え書き
    (`TurnCallLimitMiddleware`)と窓口の切り替えで system が変わるので、合わないブロックは捨てさせます
  - `output_config.effort` は `LINE_SIM_EFFORT`(既定 `low`)。`none` にすると、思考を切る送り方(`llm.thinking_kwargs`。Sonnet 5.5 なら
    `between_tools`)になり、`block_binding` は付けません。返信は `ProviderStrategy` が `output_config.format` にします。
    ツールの強制(`tool_choice` の `any` / `tool`)は使いません(Sonnet 5.5 では 400)
  - ツールの一覧は名前の順に固定し、キャッシュの区切りはツールの最後、system の最後、メッセージの最後の 3 か所です
    (`AnthropicPromptCachingMiddleware`)。2 回目の呼び出しから、前の呼び出しの前置きをキャッシュから読みます

### 1.2 provider_mcp

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `server.py` | 事業者の MCP サーバー(FastMCP、名前は `jobs-mcp`)。ツールは引数の説明を持ち、中身は `logic` を呼ぶだけ(3.3) | `mcp`、`state`、`job_assistant`、`faq` |
| `logic.py` | 業務ロジック。LLM を使わない | 下の表 |
| `profile.py` | プロフィール画面の中身と、知らせ(アカウント連携の知らせ `link_changed` も) | `delete_arcade_draft`、`edit_arcade_draft`、`edit_career_item`、`delete_career_item`、`FULLTIME_ONLY`、`link_changed`、`view`、`edit_item`、`edit_summary`、`set_track`、`undo_switch`、`switch_status`、`delete_resume`、`delete_voice_draft`、`unsave_job`、`forget_all`、`stored`、`pending_changes`、`take_changes`、`notice` |
| `data.py` | 求人の形、事業者の状態の読み書き、時計。個人情報の判定は `resume_draft.pii`(1.8) | `BaitoJob`、`Pay`、`State`、`load_jobs`、`load_users`、`now`、`uses_sim_clock`、`SIM_NOW`、`PII_FIELDS`、`pay_text`、`annual_pay_mid` |
| `embedding.py` | 求人の意味検索 | `job_text`、`job_hash`、`embed_query`、`similarities`、`MODEL`、`DIMENSIONS` |
| `events.py` | 行動の元データ(会員とイベントのログ)の読み書き。追記だけ。読むのは要約のバッチだけ(5.8) | `EventStore`、`KINDS`、`load_scenario_events`、`iso`、`EVENTS_PATH` |
| `summarize.py` | 要約のバッチ(`python -m provider_mcp.summarize`)。元データから状況の要約を全員分作り直す(5.8) | `run`、`fold`、`build_summary`、`empty_summary`、`for_agent`、`head`、`SummaryStore`、`SUMMARY_MAX_CHARS`、`AGENT_APPLICATIONS`、`AGENT_SAVES`、`SUMMARIES_PATH` |
| `behavior.py` | 事業者のツールが本人の行動を読み書きするところ。要約に、会話の中で書いた分を重ねて読む。書くときは元データに追記する。LINE のユーザーIDから `provider_id` を引く 1 か所(連携の表を読む。5.8、ADR-0006、ADR-0007)。会話の中で書いた分は、今の会員の分だけ重ねる(4.12) | `view`、`record`、`overlay`、`provider_id`、`_mine`、`stores`、`WRITES` |
| `arcade.py` | レジュメ・アーケードの遊びの記録(1 人 1 ゲームにつき最新の 1 件)と AI の回数、ゲームで作った下書き、要約に載せる要点(4.10 の終わり)。正社員のヒアリングの下書きも同じ場所に `CAREER_DRAFT`(`career`)の 1 件として入れる(`save_career_draft`。ゲームの指標には数えない)。LLM を使わない | `start_play`、`play`、`use_ai`、`save_draft`、`save_career_draft`、`CAREER_DRAFT`、`blanks`、`edit_draft`、`delete_draft`、`drafts`、`draft`、`document_kind`、`summary`、`game_url`、`draft_url`、`is_line_user`、`liff_configured`、`PLAY_TTL`、`SUMMARIES_MAX`、`DOCUMENT_BY_TRACK` |
| `retention.py` | 期間で消す掃除の事業者の状態の側(4.6、5.1)。最後の利用を書き、180 日を過ぎた人の行を丸ごと外す。会話とメモリの片付けは `line_runtime.purge` | `touch`、`mark_forgotten`、`sweep`、`still_expired`、`remove_expired`、`clock`、`USER_TTL`、`FORGOTTEN_ROOMS_TTL` |
| `legacy.py` | 旧い名前のデータを新しい名前に移す(`AICA_LEGACY_PREFIX`、`python -m provider_mcp.legacy`)。起動のときにデータを使う前に呼ぶ。移せないとき、空のデータで動き始めそうなときは起動を止める(5.1、[docs/deploy/render.md](../deploy/render.md#旧い名前からの移行)) | `prepare`、`prepare_or_exit`、`migrate`、`MigrationError` |
| `accounts.py` | 事業者の会員のログイン、nonce、bot が出した linkToken、連携の表(4.12、5.9)。LLM を使わない | `Accounts`、`of`、`hash_password`、`check_password`、`fixture_provider_id`、`MAX_FAILURES`、`LOCK`、`NONCE_TTL`、`ACCOUNTS_PATH` |
| `baito/` | アルバイト・パートの相談のハーネス(4.9 の「アルバイト・パートの相談(ハーネス)」)。会話の層に載せ替えた版 `v5.py` と入り口の定義 `entry.json`(task 360) | `harness`、`session`、`v5` |
| `career/` | 正社員の相談のハーネス(4.9 の「正社員の相談(ハーネス)」)。`harness.py`(task 245)、`session.py`(事業者のツールの中身)、`store.py`(職歴カードの置き場所 `career_profile`)、`draft.py`(職歴カードから作る職務経歴書の下書き。task 247)。会話の層に載せ替える版 `c2.py` と入り口の定義 `entry.json`(task 355) | `harness`、`session`、`store`、`draft`、`c2` |
| `convo/` | 全部の入り口に共通の会話の層([ADR-0011](../adr/0011-conversation-layer.md)、設計メモ [conversation-layer.md](../design/conversation-layer.md))。作っている途中で、使うのは正社員の c2 とアルバイト・パートの v5 だけ(v4 は守りの前処理と `_call_llm` だけを読み込む)。下の「会話の層」 | `guard`、`acts`、`values`、`entry`、`state`、`turn`、`reply` |
| `prompts/` | 事業者の Prompt。`job_assistant.md`(どの入口でも同じ骨格)と `entries.json`(入口ごと)。ハーネスのプロンプトは `prompts/baito/` と `prompts/career/`。会話の層の読む段と言う段の骨組みは `prompts/convo/` | - |
| `playbooks/` | playbook。`{parttime,fulltime,undecided}_{chat,voice}.md` と区分に共通の `common_{chat,voice}.md`。ハーネス版は `parttime_chat_harness.md` と `fulltime_chat_harness.md` | - |

`logic.py` は見出しのコメントで次のように分かれています(R14)。

| 見出し | 主な関数と定数 |
|---|---|
| (先頭)事業者の要約、応募、フォーム | `liff_url`、`preferences`(本人の傾向)、`stated_preferences`、`conversation_summary`、`recent_applications`、`form_exit`、`HISTORY_DAYS`、やり終えた入口の `ENTRIES`、`used_entries`、`ENTRY_NOTE`(4.9 の「挨拶の入口のボタン」)、`CAREER_NOTE`(要約の `career_profile` の説明) |
| 条件の問いの選択肢 | `condition_options`、`PAY_STEPS`、`PAY_LABELS`、`PAY_ANY`、`TIME_OPTIONS`、`DAYS_OPTIONS`、`WORK_STYLE_OPTIONS`、`START_OPTIONS`、`CONDITION_NOTE`(4.9 の「条件の問いの選択肢」) |
| 推薦 | `JOB_TYPES`、`FULLTIME_JOB_TYPES`、`AREAS`、`AREA_GROUPS`、`ATTRIBUTE_ARGS`、`FULLTIME_STYLE_ARGS`、`MINOR_ARG`、`minor_ok`、`shift_ranges`、`recommend`、`relax`、`match_breakdown`、`job_card`、`_keyword_filter`、`_reasons`、`_keyword_reason`、`reason_vocab`、`SIM_FLOOR`、`SIM_RELATIVE`、`SIM_TOP`、`SIM_WEIGHT`、`SIM_PEAK` |
| 相談(FAQ / 求人) | `answer_material`、`application_status`、`MIN_OVERLAP` |
| 手続き(フォームの続き) | `resume_form`、`submit_application`、`save_job`、`saved_jobs` |
| トークを開いた | `talk_entry`、`record_talk_open` |
| 本人が話した希望と、本人について | `PREFERENCE_KEYS`、`FULLTIME_PREFERENCE_KEYS`、`CAREER_PREFERENCE_KEYS`(正社員のヒアリングだけが聞く why_now・direction・team_style。音声の面談は保存しない)、`PREFERENCE_VALUE_MAX`、`save_preferences`。個人情報らしい値かは `resume_draft.pii.personal_value`(1.8) |
| 雇用区分 | `TRACKS`、`search_track`、`track_history`、`set_search_track` |
| 相談の playbook | `PLAYBOOK_FILES`、`CHANNELS`、`CONVERSATION_RULES`、`VOICE_CONVERSATION_RULES`、`counseling_playbook`、機能フラグの `BAITO_HARNESS_FLAG`、`baito_harness_on`、`CAREER_HARNESS_FLAG`、`career_harness_on` |
| 音声相談の結果 | `record_voice_result`、`voice_results_since`、`voice_result`、`record_voice_room`、`voice_room_forgotten` |
| アップロードした履歴書 | `save_resume_upload`、`resume_upload`、`uploaded_resume` |
| 会話の段階の結果の記録 | `OUTCOMES`、`REFUSAL_WORDS`、`CONSULTATION_SUMMARY_MAX`、`record_outcome`、`consultation_summary` |
| プッシュ | `PUSH_TRIGGERS`、`PUSH_INTERVAL_DAYS`、`push_trigger` |

事業者の関数はどれも、1 つ目の引数に `State` を受け取ります。MCP サーバーと Web サーバーと評価は、それぞれ自分の `State()` を作り、
同じファイルを読み書きします(5.1、6 章)。

### 1.3 resume_intake

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `extract.py` | 履歴書のファイルから Resume Draft を作る。Anthropic の Messages API の構造化出力(`line_runtime.llm.parse`。`RESUME_INTAKE_PROVIDER=openai` なら OpenAI の Responses API)。テキストのある PDF はローカルでテキストを取り出す(pypdf)。形と `scrub_pii` は `resume_draft`(1.8) | `EXTRACT_SYSTEM`、`media_type`、`pdf_text`、`content_part`、`anthropic_block`、`default_client`、`extract_bytes`、`extract_draft`、`finalize`、`Usage` |
| `config.py` | プロバイダ、モデル、思考の深さ、上限、出力先 | `PROVIDER`(既定 `anthropic`)、`MODEL`(既定 `claude-sonnet-5-5`)、`EFFORT`(既定 `none`)、`MAX_UPLOAD_BYTES`(10MB)、`OUT_DIR` |
| `cli.py`、`run_samples.py` | 運営者が手で回す読み取りと、サンプルの正解との比較(実 API) | - |
| `samples/` | 架空の履歴書 5 つと正解 4 つ(05 は JIS 風の表と顔写真の PDF) | - |

`client` を引数で受け取り、送り先は `client` の型で決めます(`responses` があれば OpenAI)。テストは `messages.parse` か
`responses.parse` を持つスタブを渡します。Web サーバーは `server.resume_client`(`extract.default_client`)で `PROVIDER` の
`AsyncAnthropic` か `AsyncOpenAI` を作ります。

Anthropic への送り方です(task 236。`tests/test_claude_voice_resume.py`)。

- 中身は `content_part` が作る Responses API の形を、`anthropic_block` で Messages API のブロックにします。取り出したテキストは
  `text`、テキストの無い PDF は `document`(`source.type=base64`、`application/pdf`)、JPEG と PNG は `image`(base64)です。
  ファイル名は送りません(`document` には名前の欄が無い)。ファイル(かテキスト)を先に、頼みの文を後に置きます
- 思考は `RESUME_INTAKE_EFFORT`(既定 `none`)で、Claude Sonnet 5.5 では `thinking: between_tools` と effort `low` です。
  書いてあることを写すだけなので、節約のため思考を切ります
- 1 回しか送らないので、キャッシュの区切りは付けません(`line_runtime.llm.parse` の `cache=False`。書き込みは入力の 1.25 倍)
- 画像の MIME タイプは、拡張子ではなく中身の先頭で決めます(名前を付け替えた PNG を `image/jpeg` で送ると 400)。Anthropic は
  1 枚を base64 にして 10MB まで、縦横 8000 画素までなので、超える写真(アップロードは 10MB まで受ける)は、長い辺を 2,576 画素
  (Claude Sonnet 5.5 が読む上限)に縮め、写真の向きを直して JPEG にし直します(`fit_image`。別のスレッドで行う)
- 縮めるときは、Web のプロセスのメモリ(Render の Starter は 512MB で、音声ワーカーと分け合う)を守るため、画素を展開する前に
  大きさを見ます。JPEG は `draft` で 1/2〜1/8 に縮めて読み、展開する画素が 1,250 万(`MAX_DECODED_IMAGE_PIXELS`)を超える
  画像(小さなファイルの画素の多い PNG など)は `ImageTooLarge` で断ります。Pillow が開くのを断る画像(178,956,970 画素を
  超える)も同じく断ります。トークのアップロードは、会話数を使う前に
  `oversized_image` で見て 413 を返します。縮めてから向きを直し、透けた所は白で埋めます

### 1.4 voice_resume

音声ワーカーのパッケージです。音声は「文字起こし → 文章の LLM → 読み上げ」に分けています(旧リポジトリの task 31 で、
OpenAI Realtime の構成から作り直しました)。

```
ブラウザ(マイク) ──WebRTC──▶ LiveKit Cloud(部屋) ──▶ 音声ワーカー(voice_resume/agent.py)
                                                        ├ STT: Deepgram nova-3(ja)+ 用語の keyterm
                                                        ├ LLM: Anthropic claude-sonnet-5-5(思考を切る。voice_llm.py)
                                                        ├ TTS: Cartesia sonic-3.5(日本語のボイス、速さ 0.9)
                                                        ├ ターンの判定: Silero VAD + 多言語の turn detector
                                                        ├ provider: provider_mcp を相談ごとに stdio の子プロセスで起動
                                                        └ 終わり: 下書きを作り、POST /api/voice/result でトークへ結果を返す
                                                           (data/voice-resume/ に書くのは開発のときだけ)
```

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `agent.py` | LiveKit のワーカーの入口。`python -m voice_resume.agent dev`。起動の前に内部の鍵を確かめる | `main`、`check_settings`、`prewarm`、`entrypoint`、`participant_user_id`、`prepare_advisor` |
| `advisor.py` | 音声アドバイザー(LiveKit の `Agent`)。ツール(3.4)と、トークへの結果の返送 | `ResumeAdvisor`、`TalkForgotten`、`_post_json`、`post_failure`、`_remove_files` |
| `provider.py` | 事業者のクライアント。音声で使う 7 つのツールだけを公開する | `ProviderMCP`、`ANON_USER_ID` |
| `prompts.py` | 区分によらない音声の決まり、事業者の要約から足す指示、挨拶の指示、下書きの指示 | `advisor_instructions`、`stated_preferences_note`、`consultation_summary_note`、`uploaded_resume_note`、`greeting_instructions`、`DRAFTER_SYSTEM`、`CAREER_DRAFTER_SYSTEM`、`drafter_system`、`document_kind_for`、`document_name` |
| `jobs.py` | 希望から `recommend_jobs` の引数を作る。事業者の一覧の写し(R13) | `JOB_TYPES`、`FULLTIME_JOB_TYPES`、`TRACKS`、`AREAS`、`MINOR_ARG`、`build_recommend_args`、`split_relaxed`、`on_track`、`spoken_job_line`、`relax_option_line` |
| `drafter.py` | 文字起こしから下書きを作る。形と `scrub_pii` は `resume_draft`(1.8) | `build_draft`、`finalize` |
| `outputs.py` | 相談の終わりに下書きと求人の提案を作る。4 つのファイルを書くのは `WRITE_FILES` のときだけ(5.4) | `write_outputs`、`history_transcript` |
| `render.py` | 下書きの Markdown。書類の種類で見出しと並びを変える(5.5) | `to_markdown` |
| `livekit_token.py` | 部屋の接続トークンの発行。Web サーバーが使う | `configured`、`issue_token`、`TOKEN_TTL`(5 分) |
| `stt.py` | STT の作り分け | `create_stt` |
| `voice_llm.py` | 会話の LLM の作り分け(`VOICE_RESUME_PROVIDER`)。Anthropic は LiveKit のプラグインに思考の設定を足したもの | `create_llm`、`ClaudeLLM` |
| `flow.py`、`stt_eval.py` | 文字起こしから会話の流れを確かめるチェッカーと、STT の聞き取りの台本(テストと評価で使う) | `verify_flow`、`count_experience_probes`、`find_leading_questions`、`score_transcripts` |
| `wages.py` | 平均時給の参考データ(`data/wage_reference.json`) | `load_reference`、`answer_from_reference` |
| `config.py` | 設定(7.1)と `.env` の読み込み | `WRITE_FILES`、`OUT_DIR`、`TALK_URL`、`provider_server_command`、`load_env` |
| `results/` | 画面の証跡(PNG) | - |

```mermaid
classDiagram
    class ResumeAdvisor {
        _track: 今の雇用区分
        _playbook: 音声版の playbook
        _user_id: 匿名ユーザーID か None
        preferences: 本人が話した希望
        recommend_args、relaxed、search_attempts
        excluded_ids、proposed_jobs
        finalized、delivered_to_talk、forgotten
        set_search_track(track, evidence)
        save_user_preferences(...)
        propose_jobs(...)
        web_research(query)
        wage_average(area, job_type)
        research_company(name, hint)
        finalize_interview(summary)
    }
    class ProviderMCP {
        start()
        get_user_conversation_summary(user_id)
        get_counseling_playbook(track, channel)
        recommend_jobs(**args)
        relax_conditions(**args)
        set_search_track(user_id, track, evidence, room)
        save_user_preferences(user_id, preferences, room)
        record_conversation_outcome(user_id, outcome, ..., room)
        aclose()
    }
    ResumeAdvisor --> ProviderMCP
```

- `ResumeAdvisor` の事業者のツールの `line_user_id` は、LLM の引数ではなく `_user_id` から付けます(`_with_user`、`ProviderMCP` の各メソッド)。
  LLM が別のユーザーを指す道はありません
- `_user_id` が None(metadata の無い参加者)のときは、事業者を読むだけで書きません。`relax_conditions` には固定の `ANON_USER_ID` を渡します
- `ProviderMCP.record_conversation_outcome` は `propose` と `consult` 以外を `ValueError` で断ります
- `ResumeAdvisor` は事業者に書くとき(雇用区分、希望、会話の段階の結果)、この通話の部屋の名前(`_room_name`)を `room` に付けます(4.6)

### 1.5 evals

| モジュール | 役割 |
|---|---|
| `run.py` | 評価のハーネス。模擬ユーザーとエージェントを会話させて採点する(4.7)。`--rejudge` で保存した会話をジャッジだけで判定し直す |
| `scenarios.json`、`scenarios.py` | シナリオの一覧(15 件)と、始める前の準備(`prepare`、`upload_resume`、`load_resume`)。開発者画面と共通 |
| `checks.py` | コードの判定。形式(`turn_violations`、`FORMAT_RULES`)、事実性(`fact_violations`)、希望の保存(`preference_violations`)、聞き直し、相談、条件の問い(`condition_question_violations`。1 問に 1 つ、必ず選択肢)、雇用区分(`track_expectations`)、アップロード、`conversation_checks` |
| `judge.py` | LLM ジャッジ。相談の深さの 4 項目、トーン、設計への合い方(`design_fit`)、ひとこと(`comment`)。`samples` 回(既定 2)判定してまとめる |
| `meter.py` | Anthropic と OpenAI の SDK の呼び出しをクラスごと包んで、トークンと費用を数える(評価だけで使う) |
| `budget.py`、`budget.jsonl` | 予算台帳。`LIMIT_USD = 4.0` で止まる |
| `personas/` | ペルソナの架空の履歴書(読み取り結果の形)。`personas/fulltime_hearing/` は正社員のヒアリングの評価のペルソナ 6 人と事実表 |
| `fulltime_hearing/` | 正社員のヒアリングの評価(設計メモ [fulltime-hearing.md](../design/fulltime-hearing.md) §6)。短気な本人役、いらいらと事実のジャッジ、形ごと・ペルソナごとの報告。予算台帳は `budget-fulltime-hearing.jsonl`。使い方は [README](../../evals/fulltime_hearing/README.md) |
| `scenes/` | 会話の層の場面の一覧(設計メモ [conversation-layer.md](../design/conversation-layer.md) §3)。入り口ごと(`career/`、`baito/`、`talk/`)と入り口をまたぐ場面。読み込みと形の確かめ(`__init__.py`)、場面を回す仕組み(`runner.py`。`python -m evals.scenes`。台本の LLM で費用 0)、実モデルの回と点の表(`real.py`。`--real`。予算台帳は `budget-conversation-layer.jsonl`)、コードの条件の判定(`checks.py`)、採点の条件のジャッジ(`judge.py`)。使い方は [README](../../evals/scenes/README.md) |
| `search_eval.py`、`search_eval_set.json` | 意味検索の評価セットと、上位 3 件の再現率 |
| `jobtype_repro.py`、`semantic_repro.py`、`wait_repro.py` | 個別の問題を実 API で再現するスクリプト |
| `probe.py` | 「電話はしたくない」と音声でコールセンターを外す流れを、チャットと音声で数ターンずつ実 API で確かめる小さな計測。予算台帳と $4 の停止は `run.py` と同じ |
| `baito_sim.py` | アルバイト・パートの相談のハーネス(`provider_mcp/baito`)の検査。PRD v4.1 の単体チェック 131 件と 20 ペルソナ(モックの LLM)を移植版で回し、§11-5 の基準値に照らす(実 API を呼ばない。`python -m evals.baito_sim`、pytest は `tests/test_baito_harness.py`)。`--log DIR` は出力と会話ログを DIR に書く(CI の証跡)。`--real` は P3 の実モデルの測定(費用がかかる) |
| `baseline/` | 比較の基準にした評価の結果 |

### 1.6 evalkit

`aggregate.py` は評価の結果ファイル(5.6)を集計して比べる、標準ライブラリだけの道具です。`summary`(95% 区間つきの集計)と
`diff`(前後の比較)があります。`evals/run.py` は自分の Markdown のレポートに `summary_md` を使います。使い方は
[evalkit/README.md](../../evalkit/README.md) にあります。

### 1.7 scripts

| スクリプト | 役割 |
|---|---|
| `gen_jobs.py`、`gen_job_faq.py` | 架空の求人と求人ごとの FAQ を LLM で作る |
| `gen_job_vectors.py` | 求人のベクトル(`fixtures/job_vectors.json`)を作り直す。求人を変えたら回す |
| `gen_provider_events.py` | 事業者の行動の元データ(`data/provider_events.db`)を、乱数の種を固定して作る。LLM は使わない(5.8) |
| `voice/e2e_audio_session.py` | 音声の E2E(10 章) |
| `voice/live_room_smoke.py` | LiveKit の部屋の実経路の確かめ |
| `voice/eval_stt.py`、`voice/eval_hearing.py`、`voice/tool_call_probe.py` | STT の比較、ヒアリングの深さ、ツールを同じターンで呼ぶかの計測(実 API) |
| `voice/update_wage_reference.py` | 平均時給の参考データを web 検索で作り直す(年 1 回くらい、1 回 $0.05 前後) |
| `line_rich_menu.py` | LINE のリッチメニューの画像(Pillow)と本文を作り、LINE に登録する。人が回す(4.11 の終わり) |

### 1.8 resume_draft

Resume Draft の契約です。読み取り(`resume_intake`)、下書き(`voice_resume`)、事業者の保存(`provider_mcp`)が同じものを使います。
`provider_mcp` にも `voice_resume` にも依存しません。

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `schema.py` | Resume Draft の形と envelope(5.5) | `ResumeDraft`(と 5 つの部品の型)、`envelope`、`document_kind_of`、`FORMAT_VERSION`(`1.0`)、`FORMAT_VERSION_WITH_KIND`(`1.1`)、`PERSONAL_KEYS`、`DOCUMENT_KINDS`、`DEFAULT_DOCUMENT_KIND`、`JST` |
| `markdown.py` | 書類の Markdown(`arcade-ja.js` の `resumeMarkdown` の形)を Resume Draft に写す。空欄(数字の空欄と言葉の空欄。`resume_lines.BLANK_RE`)のある行と勤務先ごとに `unconfirmed` を 1 つ。ゲームの下書きと正社員のヒアリングの下書き(`provider_mcp/career/draft.py`)が使う。`resume_lines` だけに依存する(`provider_mcp` が `resume_arcade` を import しないため、task 247 で `resume_arcade/draft.py` から移した) | `parse_markdown`、`to_envelope`、`unconfirmed`、`SOURCE`、`MARKDOWN_MAX`、`EMPTY_JOB` |
| `pii.py` | 電話、メール、住所、郵便番号の決まり。どれも照合の前に `fold_pii` で全角をそろえる | `PII_VALUE`、`fold_pii`、`has_pii`、`redact_pii`(探す)、`ADDRESS_LIKE`、`address_spans`(住所)、`looks_like_address`(調べものの問いの住所の形)、`personal_value`、`redact_personal`(電話、メール、住所)、`SCRUB_PATTERNS`、`scrub_pii`(消す) |

- `has_pii` と `redact_pii` は電話とメールを探します。希望、相談の記録の照合に使います。伏せた所には `REDACTED`(`[個人情報を削除]`)を入れます。
  `redact_pii` は、置き換えた後にまた当たる所が出なくなるまで(上限 `_REDACT_PASSES` 回)くり返します
  - 電話番号は、書き方ではなく、区切り(空白、`-`、括弧、`.`)を除いた数字の並びで見ます(`_PHONE`)。書き方を 1 つずつ足すと漏れるからです。
    `0` で始まり 10〜11 桁になる並び(`(03)1234-5678`、`090 1234 5678`)と、`+81` か括弧の中の `81` で始まり、後ろに 9〜10 桁が続く並び
    (`+81 90-1234-5678`。間の `(0)` も越える)です。区切りを除くのは数字と区切りだけが続く間で、区切りは 1 か所 3 字まで、改行は越えません
  - 並びのどの数から始めても、どこかの数の終わりで 10〜11 桁になれば当たります(`電話は 090 1234 5678 2回かけた` の電話番号の所)。
    短い方(10 桁)から試すので、10 桁の番号の後ろの別の数(`(03)1234-5678 2回` の `2`)は含めません。
    1 つの並びに当たり方がいくつもあるときは、伏せるときにどれも伏せます(`_PHONE_ALL`。`〒150-0001 03-1234-5678` は、
    前からある形の `0001 03-1234` と合わせて郵便番号の後ろ半分まで伏せる)
  - 数字のすぐ後ろの `.` と `-` からは始めません。`2001.04.01-2005.03.31` の `04.01-2005` を、`0` で始まる 10 桁と読まないためです
  - 単位で外すのは、空白で前と区切った別の数(4 桁まで)のすぐ後ろが単位(`円`、`万`、`人`、`分` など。`_NOT_PHONE_AFTER`)のときだけです
    (`定員 0 100 200 3000人`、`電話は 090 1234 5678 3人` の `3人`)。括弧や `+81` で始まる並びは、電話番号の形がはっきりしているので外しません。
    番号の終わりに続く語(`(03)1234-5678 月曜`、`090.1234.5678日中`、`+81-90-1234-5678本人`)でも外しません。
    単位の字で始まる語(月曜、日中、本人、時間、年末、分かる)は多く、単位か語かを字では見分けられないので、漏らさない側に倒します。
    `時給(1200円)`、`年収3000000円`、`2026-10-26` は、`0` で始まる 10〜11 桁ではないので当たりません。前からある形(区切りのある短い番号、カンマの決まり)も残します
  - 伏せすぎ: `0` で始まり 10〜11 桁になる、括弧で始まる値段(`(0120)1234567円`)は伏せます
  - メールは `@` の前後に英数字と `.`、`_`、`-`、`+` が続く並び(`_MAIL`)です。かなや漢字は含めません
    (`連絡はsample@example.comで新宿のカフェを探して` は、メールの所だけを伏せ、検索の条件を残す)。ドメインに `.` の無いもの(`sample@example`)も伏せます。
    `fold_pii` は全角の英字、`＋`、`＿` も半角にそろえます(`ｓａｍｐｌｅ＠ｅｘａｍｐｌｅ`、`＋８１`)
  - 伏せ漏れ: 名前にかなや漢字を使ったもの(`たろう@example.com`)はメールとみなしません
- `ADDRESS_LIKE` は住所らしい形(番地、丁目、`1-2-3` の形、`4の5の6` の形、`二番八号` の形、地名の字の直後の数の並び)です。
  数の並びは、漢字、カタカナ、ひらがなの直後の 1〜4 桁の数を、`-`、`の`、`番`、`番地`、`号`、`丁目` でつないだもの(6 つの数まで)で、
  数が 1 つでも数えます(`みほん町552`、`大字みほん1234`、`あおば町12の3`、`西新宿2-8`、`4丁目2の8`)。
  外すのは、前が `週`、`月`、`給`、`収` のときと、最後の数のすぐ後ろが単位(`万`、`円`、`か月`、`年`、`日`、`時`、`分`、`歳`、`人`、`回`、`件`、
  `代`、`駅`、`つ`、`h` など。`_NOT_LOT`)のときと、最後の数のすぐ後ろが桁の区切り・時刻・幅の続き(`,`、`:`、`〜`、`~` の後ろに数)のときだけです。
  年収や日付、人数の幅、時刻(`400-500万円`、`3-6か月`、`2026-09-30`、`5-10人`、`週3-4日`、`時給1200円`、`20代`、`2駅以内`、
  `時給は1,200円`、`18:00から22:00`、`1日4〜5時間`、`1日8h`)は数えません。地名と数の間の空白 1 つ(`みほん町 552`、`千代田 1-1-1`)は越えて、
  地名から番地まで伏せます。漢数字は `二番八号` の形と `丁目`、`番地` で数えます(`一番近い`、`三鷹` は数えません)。
  理由: 住む言葉と同じ文では伏せ漏れしない側に倒します。前は市区町村の字の直後の 2 つ組だけ、次に地名の字の直後の 2 つ組だけを数え、
  番地を 1 つの数で書く住所(`住所はみほん町552です`)と `12の3` の形が LLM に届きました(task 211)。形を 1 つずつ足すと漏れが残るので、
  地名の後ろの数の並びをまとめて数え、外すのは単位の続く数だけにしました。住所でない数まで伏せることがあります
  (単位の無い数。`自宅から近い所で2-3`、`自宅から近い所で 2-3`)。住む言葉と同じ文のときだけなので、検索の条件(`新宿三丁目5分以内で探して`)は伏せません
  この形は、同じ文(`。`、`!`、`?`、改行までの範囲)に住んでいる所を言う言葉(`RESIDENCE_WORDS`)があるときだけ住所とみなします(`_address_matches`)。
  見出しだけの行(`住所:`、`【住所】`、`自宅`、`現住所：` のように、括弧、`:`、`：` を除くと住む言葉しか無い行。`_LABEL_LINE`)は、次の行も同じ文とみなします。
  間の空の行と、郵便番号だけの行(`〒100-0001`)、市区町村までの行(`東京都みほん市`)は飛ばして、その次の行まで効かせます。
  連絡先を貼るときは見出しと住所を別の行に書くためです(`住所:` + 改行 + `みほん市みほん町1-2-3`)。
  ふつうの文の改行(`住所は言いたくないです` + 改行 + `新宿三丁目5分以内で探して`)は、次の行に効かせません。
  `address_spans` は、そうして当たった所を住所の部分(地名から番地・建物まで)に広げた範囲です。伏せるのはこの範囲だけで、文の残りは残します
  (`新宿区西新宿2-8-1に住んでいて近くのカフェで働きたい` は `[個人情報を削除]に住んでいて近くのカフェで働きたい`)。
  - 左は、漢字、カタカナ、数字の地名をさかのぼります(`_address_start`)。ひらがなは地名の一部のときだけ含めます:
    後ろが都道府県・市区町村の字(`みほん町`、`さいたま市`)、助詞で終わらずに漢字が続く(`みほん台`)、前が都道府県・市区町村の字
    (`みほん市あおば台`、`横浜市西区みなとみらい`)、漢字に挟まれた 2 字まで(`霞が関`)。市区町村の後ろの空白か改行 1 つ(`東京都 みほん市`)は越えます。
    番地の直前のひらがなの町名(`大字みほん1234-5` の `みほん`)と、地名に続くひらがなの前の漢字(`大字`)も含めます。
    住む言葉のすぐ後ろ(`住所は`、`住んでいるのは` の後ろ)から始まるひらがなの町名は、助詞の字で終わっても含めます(`みなと台`、`ひばりが丘`)。
    住所が郵便番号から始まるとき(`〒100-0001 東京都…`、見出しの次の行の郵便番号だけの行も)は、郵便番号も含めます。
    住む言葉とその後ろの `は`、`:` など(`自宅は`、`住所：`、`引っ越し先は`、`住んでいるのは`)と、`以上`、`時給` などの条件の言葉の手前で止めます
  - 右は、番地、号、部屋番号、建物の名前(漢字、カタカナ、数字、英字。全角・半角とも)まで広げます(`_address_end`)。
    `123番地の4` の `の4` と、空白か改行 1 つの後ろの建物(`1-2-3 みほんハイツ101号室`)も含めます。
    助詞で始まるひらがな(`に住んで`、`で`、`の近く`、`なので`、`けど`)、住む言葉(`在住`)、条件の言葉(`近く`、`駅`、`時給`、`以内`、`5分` など)で止めます。
    助詞の字で始まる建物の名前(`のぞみハイツ`)は、後ろに建物の言葉(`ハイツ`、`マンション`、`号室` など。`_BUILDING`)が続くときだけ含めます
  - 見出しだけの行の後ろでは、市区町村までの行(`東京都みほん市`。`_PLACE_LINE`)も郵便番号だけの行と同じく飛ばして、その次の行まで効かせます
  - `ADDRESS_LIKE` は、部屋番号まで続けた形(`1-2-3-405`)と `2番3号` の形も数えます
  - 当たった所が前の住所の中から始まって後ろにはみ出すとき(`4丁目2の8` の `2の8`)は、前の住所の終わりを延ばします
  - 理由: 日本語の文は空白を入れないので、区切りまでの語ごと伏せると、`みほん市みほん町1-2-3に住んでいて時給1200円以上のカフェを探しています` が
    まるごと伏せられ、検索の条件が LLM に届きませんでした(task 211)
  - 理由: 駅の名前(`新宿三丁目`)、求人の勤務地(`西新宿2-8-1の近くの店`)、数の幅(`5-10人`、`18-22`)は住所と同じ形になります。
    形の例外(駅の名前の一覧や単位の一覧)で見分けると、直すたびに `新宿三丁目5分以内で探して` のような求人の検索の条件が消える穴が出ました(task 211)。
    aica が伏せたいのは本人が住んでいる所なので、それを言う言葉と一緒のときだけにします
  - `RESIDENCE_WORDS`: `住所`、`住居`、`居住`、`在住`、`住ん`(住んでいる)、`住む`、`住み`(`住み込み` は除く)、`住まい`、`すんで`、`すまい`、`自宅`、`実家`、`家は`、`引っ越`、`引越`、`転居`。
    `住み込み` は働き方、`住宅`(住宅手当)は求人の条件なので入れません。引っ越しの仕事(`引っ越しのバイト`、`引越しスタッフ`)と、
    職業の `家は`(`専門家は`、`作家は`、`画家は`、`農家は`)も住む言葉にしません。住まいの `一軒家は`、`借家は` は住む言葉です。`から通う` も入れません(`新宿三丁目から通える` は検索の条件になるため)
  - 住む言葉の無い地名、駅、丁目、番地の形は伏せず、`personal_value` でも個人情報とみなしません。`番地は言いたくないです` も伏せません。
    住む言葉の決まりは本人の文(トークの発言、事業者の値)だけのものです。LLM が書く調べものの問いは `looks_like_address` で形だけを見ます(下)
  - 住む言葉のある文では、`ADDRESS_LIKE` に当たった住所の部分を伏せます。同じ文に検索の条件の丁目があれば、それも伏せます
    (`新宿三丁目に住んでいて、新宿三丁目5分以内で探して` は `[個人情報を削除]に住んでいて、[個人情報を削除]5分以内で探して`)。
    地名の後ろの空白 1 つの後ろの番地も伏せます(`新宿三丁目 5-1に住む` は `[個人情報を削除] [個人情報を削除]に住む`)。
    読点の後ろの番地だけの語は住所の形に当たらないので残ります(`新宿三丁目、5-1に住む` の `5-1に住む`、`住所はみほん町、552です`)
- `personal_value` は、値に電話、メール、住所らしい所(住む言葉と一緒のもの)があるかです。事業者の希望の保存(`_preference_error`)、まとめを直す(`profile.edit_summary`)、
  フォームの続き(`resume_form`)が、本人の値を受け取るかをこれで決めます。`redact_personal` は同じ 3 つを伏せます。
  相談の理由とまとめ(`record_outcome`)と、雇用区分の根拠(`set_search_track`)に使います。
  トークの発言(`line_runtime.turn.accept`、`runtime.event_input`)も `redact_personal` で伏せます
- `looks_like_address` は、住む言葉が無くても番地まである住所の形(`ADDRESS_LIKE`。3 つ組、`2番3号`、丁目と番地、地名の字の後ろの数の並び)があるかです。
  音声アドバイザーの調べものの問いは、`has_pii` か `looks_like_address` が真なら調べません(`voice_resume.advisor._research`)。
  `丁目`、`番地` の言葉だけの当たり(`新宿三丁目のカフェ`)と、丁目までの数(`西新宿1丁目の店`)は数えません。
  区切りの無い数 1 つ(`みほん町552`)は、すぐ前(空白 1 つを越える)が町名の終わり(`_LOT_BEFORE`。`町`、`村`、`丁目`、`番地`、`大字`・`字` の名前)のときだけ数えます
  (`大字みほん1234`、`みほん町字あおば 12` は断る)。`字` は前が `大`、市区町村郡の字、文の始まりか空白のときだけです(`漢字検定 2` は数えない)
  - 理由: 問いは LLM が書き、LLM の事業者(既定は Anthropic)と検索エンジンに届きます。音声の文字起こしは伏せないので、本人が話した住所を LLM が住む言葉を外して
    書き写せます(`みほん市みほん町1-2-3 から近いコンビニバイト`)。住む言葉の決まりは本人の文の中で検索の条件を残すためのもので、
    外へ出る問いには当てはまりません(task 211)
  - 数 1 つを町名の終わりの後ろだけにする理由: 問いはキーワードを空白で区切って書くので、言葉の後ろの年や件数、店の名前の数が
    地名の字の後ろの数と同じ形になります(`東京都 最低賃金 2026`、`宅建 合格率 2025`、`コンビニバイト おすすめ 10選`、`東京23区`、`ローソンストア100`)。
    本人は個人情報を何も言っていないのに断られ、書き直しようもないので、これらは調べます
  - 伏せすぎ: 町名の終わりの後ろの数 1 つ(`下町 10選`)と、地名の字の後ろの 2 つ以上の数の並び(`東京都 最低賃金 2025-2026`)は断ります。
    断ったときの `PERSONAL_QUERY_REPLY` は、個人情報を外した問いで調べ直すよう LLM に伝えます。`級` は単位として外します(`簿記2級`)
  - 伏せ漏れ: 町名の終わりでない地名の後ろの数 1 つ(`みほん台12`、`北1条西2`)は断りません。区切りのある番地(`みほん台1-2`)は断ります
- `scrub_pii` は Resume Draft の文字列から、電話、メール、郵便番号を消します。`PII_VALUE` より広く取ります
  (区切りが空白 1 つの電話番号、郵便番号も消す。`PII_VALUE` の電話番号とメールの形 `_PHONE`、`_MAIL` も当てる。
  メールは `_MAIL` だけで、かなや漢字を含めないので、前後の文は消さない)。`SCRUB_PATTERNS` を順に当てるのを、元の文字列と `fold_pii` でそろえた文字の両方で行い、
  どちらかで消えた位置を元の文字列から消します(`fold_pii` は 1 文字を 1 文字に写すので位置は同じ)。元の文字列でも照合するのは、
  全角の「０１」が電話番号の始まりに見えて、すぐ後ろの半角の電話番号を途中までしか取れなくなるのを防ぐためです

### 1.9 resume_arcade

レジュメ・アーケードのゲームの AI と、書類の写し(HLD の 4.11)。LLM を使う独立のパッケージで、`line_runtime.llm` を使います。
`provider_mcp` はこれを import しません。

| モジュール | 役割 | 主な名前 |
|---|---|---|
| `stages.py` | 段の一覧(`STAGES`)。段ごとに入力の形、出力の形、指示の文、事実の確かめ、反応かまとめか(`kind`)、モデル(`tier`)を持つ。`prepare` で形を確かめて電話とメールを伏せ、`run` で 1 回呼ぶ | `STAGES`、`stage`、`prepare`、`run`、`summary_chars`、`model_for`、`QUICK_MODEL`、`Outcome` |
| `prompts.py` | 指示の文。元はゲームの画面の中の prompt の関数。本人のデータは `<<<` と `>>>` の中に JSON で入れる | `case_opening`、`case_reaction`、`case_lab`、`case_verdict`、`harvest_turn`、`harvest_final` |
| `schemas.py` | 段ごとの入力と出力の pydantic。長すぎる文字列は切る(答え 600 字、行 120 字、引用 40 字)。リストの数が多すぎれば形の違いとして扱う | `ANSWER_MAX`、`LINE_MAX`、`QUOTE_MAX`、`LINES_PER_JOB`、`JOBS_MAX`、`SUMMARY_MAX` |
| `draft.py` | 書類の Markdown を Resume Draft に写す。中身は `resume_draft.markdown`(1.8)で、ここはゲームの側の呼び名を残す | `parse_markdown`、`to_envelope`、`unconfirmed`、`SOURCE`、`MARKDOWN_MAX` |

段の一覧です。反応は 1 回の遊びで 50 回まで、まとめは 2 回(数えるのは `provider_mcp.arcade.use_ai`)。

| ゲーム | 段 | 種類 | モデル | 確かめる元(sources) |
|---|---|---|---|---|
| `the-case-of-you` | `opening`(証人の質問) | 反応 | 安いモデル | 事件ファイル、職場、すでにある行 |
| `the-case-of-you` | `reaction`(反応、聞き返すか、書類の行) | 反応 | 安いモデル | 本人の答え(行の数字と引用は答えだけ) |
| `the-case-of-you` | `lab`(証拠のまとめ) | まとめ(最後のまとめの 1 回を残す) | 安いモデル | 送られた行。知らない id は落とす |
| `the-case-of-you` | `verdict`(評決と職務経歴書) | まとめ | `LINE_SIM_MODEL` | 送られた行と見出し |
| `harvest-of-work` | `turn`(水やりの質問と判定) | 反応 | 安いモデル | 思い出と答え |
| `harvest-of-work` | `final`(収穫祭の書類と暦) | まとめ | `LINE_SIM_MODEL` | 送られた行と見出し |

安いモデルは Anthropic(既定)なら `claude-haiku-5-5`、OpenAI なら `gpt-6-luna` で、`AICA_ARCADE_QUICK_MODEL` で替えられます。
反応は思考を切り(Haiku 5.5 は `thinking: disabled` と effort `low`)、まとめは思考を任せて `LINE_SIM_EFFORT` にします(`line_runtime.llm.thinking_kwargs`)。
事実の確かめは、数字を `resume_lines.check_numbers` で、引用を `quote_in` で見ます。強み・弱みの診断と評決の独白にもかけます。
次の一手(`leads`、`next_season`)は提案なのでかけません。比べる元は本人が書いた欄だけです(事件ファイルの欄、職場の勤務先・役職・期間、
行の文・引用・数字、答え)。行の番号(`e5`、`j1`)と強みのキーは入れません(入れると、AI が足した「5人」の 5 が `e5` に見つかるため)。
自己PR(`self_pr`)は、書類が履歴書なら書かせ、職務経歴書なら空にさせ、未定なら本人が後で選べるように書かせます(`prompts.self_pr_rule`)。

### 1.10 resume_lines

書類の行の決まり。ほかのパッケージに依存しません(`provider_mcp` と `resume_arcade` の両方が使う)。

| 名前 | 中身 |
|---|---|
| `find_metric`、`has_metric`、`is_dateish` | `arcade-ja.js` の `findMetric` の写し。範囲、単位つきの数、漢数字(三割、半分)、順位の順に探す。4 桁の年と暦の日付は数えない |
| `is_vague` | あいまいさ(日本語の字数と、数字が要るか) |
| `PLACEHOLDER`、`PLACEHOLDER_YEN`、`PLACEHOLDER_COUNT`、`PLACEHOLDER_WHEN`、`PLACEHOLDER_RE`、`placeholder_count` | 数字の空欄 |
| `number_blank`、`words_blank`、`WORDS_MARK`、`BLANK_RE`、`blank_count` | 見出しつきの空欄(`[規模 ← 数字を入れる]`、`[どうなったか ← 言葉を入れる]`)。言葉の空欄は正社員のヒアリングの下書きだけに出る。下書きの空欄の数(`provider_mcp.arcade.blanks`)は、数字と言葉の空欄を合わせて数える。要約の `blank_lines`(数字を聞いてよい行)は数字の空欄だけ |
| `check_numbers(text, sources)` | text の数字のうち sources に無いものを空欄にする。(置き換えた文, 数)。比べる前に NFKC、空白を除く(数字と数字の間の空白は 1 つ残す)、桁の区切りを外す。sources は 1 欄ずつそろえて区切りをはさんでつなぐ(隣の欄の数字がくっついて、年数「5」+「10人」が「510人」にならないように)。漢数字は書いたままの形で比べる(三割を 30% と言い換えたら空欄)。空欄の種類は単位で選ぶ(%・割・倍は `[+X% …]`、円は `[X円 …]`、年と日付は `[時期 …]`、ほかは `[N件 …]`) |
| `quote_in(quote, sources)` | 引用が sources のどれか 1 欄にそのままあるか(同じそろえ方。2 つの欄にまたがる引用は認めない) |

`arcade-ja.js` の `plainEnding`(です・ます調を言い切りに)は、まだ写していません(使うのはトークの「1 行追加」から。PRD の A)。

## 2. プロセス

```mermaid
flowchart LR
    subgraph web["Web プロセス(常駐)"]
        app["python -m line_runtime.server<br/>uvicorn 127.0.0.1:8030"]
    end
    subgraph webprovider["Web の事業者(Web プロセスと同じ寿命)"]
        provider1["python -m provider_mcp.server<br/>stdio の子プロセス"]
        provider2["python -m provider_mcp.server --http 8020<br/>PROVIDER_MCP_URL のときだけ、人が起動"]
    end
    subgraph worker["音声ワーカー(常駐)"]
        w["python -m voice_resume.agent dev<br/>LiveKit Cloud で待つ"]
        job["相談ごとの job<br/>entrypoint"]
        provider3["python -m provider_mcp.server<br/>相談ごとの stdio の子プロセス"]
    end
    subgraph evalp["評価(その場で終わる)"]
        ev["python -m evals.run<br/>LineRuntime(in_memory=True)"]
        provider4["provider_mcp<br/>stdio の子プロセス"]
    end
    app --> provider1
    app -. "代わりに" .-> provider2
    w --> job --> provider3
    ev --> provider4
    job -- "POST /api/voice/result" --> app
```

- Web プロセスは `lifespan` で `.env` を読み、起動してよいかを確かめます。LINE か LIFF の設定があるのに `AICA_ID_KEY` が無い、短いときは
  `line_channel.check_id_key` で、音声相談の設定(`LIVEKIT_*`)があるのに `AICA_INTERNAL_KEY` が無い、短いときは
  `line_channel.check_internal_key` で、起動を止めます。次に `DailyQuota` と LINE の `SeenEvents` を作り、`LineRuntime` に入ります。`LineRuntime.__aenter__` は
  事業者と MCP のセッションを 1 本だけ張り(`provider_connection`)、ツールを読み、イベントの入口(`A`、`visit`、`revisit`、`D`)ごとに事業者の
  Prompt を読んでから、エージェントを作ります。事業者の Prompt を変えたら Web プロセスを起動し直します
- 事業者の子プロセスは、Google カレンダーの 3 つ(`gcal.SECRET_ENVS`)のほかの、親の環境変数をすべて受け取ります(`provider_connection`、R15)
- `LineRuntime.__aexit__` は、進行中のターン(`_running`)が終わるのを待ってから MCP のセッションを閉じます
- 音声ワーカーは LiveKit Agents の CLI で動きます。CLI に渡す前に `check_settings` で、Web プロセスと同じ
  `line_channel.check_internal_key` を呼びます。鍵が無い、短いときは、何が足りないかと鍵の作り方を出して終わります(終了コード 1)。
  モデルを取るだけの `download-files` では確かめません。`prewarm` で Silero VAD を読み、相談(LiveKit の job)ごとに `entrypoint` を呼びます。
  `entrypoint` は `ProviderMCP.start` で事業者の子プロセスを起動し、終わりの callback で閉じます。事業者に繋がらなくても相談は続けます
- 評価は Web サーバーを通らず、自分のプロセスで `LineRuntime(in_memory=True)` を使います。会話は SQLite の `:memory:`、
  事業者の状態は `PROVIDER_STATE_PATH` に設定した一時ファイル、費用台帳はメモリだけです
- その場で終わるプロセス: `python -m line_runtime.ledger`(費用台帳の集計)、`python -m evals.budget`(予算台帳)、
  `python -m resume_intake.cli`、`python3 evalkit/aggregate.py`

## 3. 口

### 3.1 Web サーバーの HTTP の口

本人の確かめの列の意味です。

- Cookie: `_owner`。Cookie `aica_uid` が無いか形が違えば 401
- 本人: `_require_own`。本文の `user_id` が Cookie の匿名ユーザーIDか、そのシナリオユーザー(`scenarios.json` にあるものだけ)でなければ 403
- 画面: `_page_user`。Cookie の匿名ユーザーIDに、URL の `scenario_user` を付ける
- LIFF: `_liff_page_user`。署名つきの Cookie `aica_liff` の LINE のユーザーID(`l-…`)。`aica_uid` は見ない。無い、不正、期限切れなら、
  GET は LIFF SDK の殻(`_liff_shell`)、POST は 401。LIFF の設定が無ければ 404(4.11)
- 書き込みの枠: `_admit`(`DailyQuota.admit`)。この IP か全体で、その日に使える匿名ユーザーIDの数を超えたら 429
- 同意: `_require_consent`(`line_runtime.consent`)。使い始める同意(`terms`)と、その口の同意(`resume`、`voice`)が今の版で無ければ 403。
  ターン(`/api/event`、`/api/event/stream`)は `turn.accept` が `NeedsConsent` を出し、同じく 403。どれも LLM を呼ばず、ターンも使わない。
  ほかに、雇用区分の取り消し、シナリオの開始、連携の開始(`/api/dev/link/start`)も `terms` が要る。プロフィールの口(`_profile_writer`)は、
  直す口(`PUT`)だけ同意の前は 403 で、消す口は同意の前もできる(そのときは最後の利用を書かない)。同意の前に本人の行が
  まだ無ければ、消すものが無いので何も書かずに空のプロフィールを返す(`_NothingToDelete`。Cookie を作り直して空の行を
  増やせないように)。行があれば、同意の後と同じく `_admit`(IP ごとの新しい匿名IDの上限)を通してから消す
- 内部の鍵: `_require_internal`。`Authorization: Bearer <AICA_INTERNAL_KEY>` でなければ 401(鍵の前後の空白は、照合でも送るときでも除く)。音声相談の設定(`LIVEKIT_*`)があるのに
  鍵が無い、または短い(前後の空白を除いて 32 文字未満)ときは、Web サーバーも音声ワーカーも起動で止まります(`line_channel.check_internal_key`、
  `InternalKeyError`)。鍵が無いまま動くと、相談は最後まで進むのに、ワーカーが送る結果が 401 で断られ、まとめと下書きが届かないためです。
  音声相談の設定が無ければ、鍵は要りません。ワーカーは、送った結果が断られたらエラーのログを 1 行出します(例外の型と HTTP の状態だけ。
  `advisor.post_failure`)
- LINE の署名: `line_channel.verify_signature`。`X-Line-Signature` が、チャネルシークレットで本文そのままの HMAC-SHA256 を取った値の
  base64 でなければ 400

| メソッドとパス | 関数 | 本人の確かめ | ターン | 書くもの |
|---|---|---|---|---|
| `GET /healthz` | `healthz` | - | - | -(ヘルスチェック。Cookie も発行しない) |
| `GET /`、`GET /dev` | `index`、`dev` | Cookie を発行するか、同じ ID で書き直す(`_issue`) | - | Cookie(180 日) |
| `GET /static/{name}` | `shared_static` | - | - | -(`talk-core.js`、`talk-core.css` だけ) |
| `GET /legal/{name}` | `legal_page` | -(Cookie を発行も要求もしない) | - | -(`terms` は利用規約、`privacy` はプライバシーポリシー。原文は `docs/legal/`。ほかの名前は 404) |
| `GET /static/arcade/{name}` | `arcade_static` | - | - | -(`arcade-ja.js`、`arcade-ai.js` だけ。`ARCADE_STATIC`) |
| `GET /liff/arcade` | `liff_arcade` | -(Cookie を発行も要求もしない) | - | -(ハブ) |
| `GET /liff/arcade/{game}` | `liff_arcade_game` | -(同上) | - | -(ゲーム。`ARCADE_GAMES` に無い名前は 404) |
| `GET /liff/arcade/draft` | `liff_arcade_draft` | 画面 | - | -(ゲームで作った下書き。`rid` が無ければ 404。`{game}` より先に登録する) |
| `POST /liff/arcade/draft` | `liff_arcade_draft_edit` | 画面 + 書き込みの枠 | - | 本人が直した下書き(`profile.edit_arcade_draft`。`scrub_pii`、2 万字まで)、知らせ |
| `POST /api/arcade/start` | `arcade_start` | 画面 + 書き込みの枠 | AI を使えるときだけ 1 | 遊びの記録(前の記録を置き換える)、始めた数、`quota.json` の AI つきの遊びの回数。Cookie が無いか、使い始める同意がまだなら番号なし(`play: null`)の 200。AI を使えないとき(`AICA_ARCADE_AI=0`、API キーが無い、1 日の回数、ターン数の上限)は `ai: false` の番号 |
| `POST /api/arcade/ai` | `arcade_ai` | 画面 | - | 遊びの記録の回数、費用台帳(`arcade:<game>:<段>`)、置き換えた数。だめなとき(同意、番号、期限、回数、形、4,000 字、LLM の失敗)は LLM を呼ばずに `{ok: false, offline: true, reason}` の 200 |
| `POST /api/arcade/save` | `arcade_save` | 画面 | - | ゲームの下書き(そのゲームの前の下書きを置き換える)、保存した数と空欄の数、会話にエージェントの返信を足す。番号が無い・ほかの人の番号は 403、未定で書類の種類が無ければ 400 |
| `DELETE /api/profile/arcade/{id}` | `profile_arcade_delete` | Cookie + 書き込みの枠 | - | ゲームの下書きを消す、知らせ。無ければ 404 |
| `GET /api/me` | `me` | Cookie | - | - |
| `POST /api/talk/open` | `talk_open` | Cookie | - | 挨拶が保存されているのに記録が無ければ `record_talk_open` で補う。同意の状態と文言(`consent`)を返す。使い始める同意がまだなら何も書かず `event: null`(画面は同意の画面を出す。4.2) |
| `GET /api/consent` | `consent_get` | Cookie | - | -(同意の状態と文言。開発者画面がシナリオの前に読む) |
| `POST /api/consent` | `consent_post` | Cookie + 書き込みの枠 | - | 同意の記録(`consents`。5.1)。示した版(`version`)が今と違えば 409 で、今の同意の状態を付ける。`resume`、`voice` は `terms` の後だけ(前なら 403)。`kind: terms` と一緒に `also` も記録できる(`_record_consent`。`/api/liff/consent` と同じ) |
| `GET /api/talk/history` | `talk_history` | Cookie | - | - |
| `POST /api/talk/track/undo` | `talk_track_undo` | 本人 + 書き込みの枠 | - | 雇用区分の取り消し、知らせ。直前の切り替えでなければ 409 |
| `GET /api/saved` | `saved` | Cookie | - | - |
| `GET /api/scenarios` | `scenarios` | - | - | - |
| `POST /api/scenarios/{id}/start` | `start_scenario` | Cookie + 書き込みの枠 | - | シナリオユーザーの事業者の状態を初期に戻す(`evals.scenarios.prepare`) |
| `POST /api/event` | `event` | 本人 + 同意 | 1 | 会話、事業者の状態(ツール)、費用台帳。`ValueError` は 400 |
| `POST /api/event/stream` | `event_stream` | 本人 + 同意 | 1 | 同上。途中経過は NDJSON(3.2) |
| `POST /api/provider` | `provider_view` | 本人 | - | -(開発者画面の「事業者から見た状態」) |
| `GET /api/profile` | `profile_get` | Cookie | - | - |
| `GET /api/profile/export` | `profile_export` | Cookie | - | -(「データを書き出す」。本人の保存内容を JSON のファイルで返す。下の注) |
| `PUT`、`DELETE /api/profile/items/{key}` | `profile_edit`、`profile_delete` | Cookie + 書き込みの枠 | - | 本人が話した希望か相談のまとめ、知らせ。個人情報らしい値、長すぎる値、空の値、知らない項目は 400(`_checked`)。保存していない項目を消しても 200 |
| `PUT`、`DELETE /api/profile/career/{key}` | `profile_career_edit`、`profile_career_delete` | Cookie + 書き込みの枠 | - | 職歴カードの欄(`career1.role` など)、segment だけの問いの答え、`segment`(消すだけ)。`career_profile`、知らせ。個人情報らしい値、200 字を超える値、空の値、知らない欄は 400 |
| `PUT`、`DELETE /api/profile/track` | `profile_track`、`profile_track_delete` | Cookie + 書き込みの枠 | - | 雇用区分、知らせ |
| `DELETE /api/profile/resume` | `profile_resume_delete` | Cookie + 書き込みの枠 | - | 会話を閉じてから読み取り結果を消す(4.6) |
| `DELETE /api/profile/voice/{id}` | `profile_voice_delete` | Cookie + 書き込みの枠 | - | 下書きを空にし、`data/voice-resume/` に書き出したファイルがあれば消す。無ければ 404 |
| `DELETE /api/profile/saved/{job_id}` | `profile_unsave` | Cookie + 書き込みの枠 | - | 保存の取り消し、知らせ |
| `POST /api/profile/forget` | `profile_forget` | Cookie | - | 「すべて消す」(4.6) |
| `POST /api/calendar/connect` | `calendar_connect` | Cookie + 書き込みの枠 | - | Google の同意の画面の URL を返す。`calendar` の同意がまだなら 403、もうつないでいれば 409、設定が無ければ 503(4.13) |
| `GET /calendar/callback` | `calendar_callback` | Cookie と `state` | - | Google から戻る画面。トークンを暗号にして `data/calendar.db` に置く。クエリはアクセスログに出さない |
| `DELETE /api/profile/calendar` | `calendar_disconnect` | Cookie | - | 「接続を外す」。Google の取り消しを確かめられなければ `calendar_revoke_failed` |
| `PUT /api/profile/calendar/account` | `calendar_account` | Cookie | - | 本人のアドレスが 1 つに決まらないとき、本人が選んだもの |
| `POST /api/calendar/proposals/{id}/approve`、`/reject` | `calendar_answer` | Cookie | - | 予定の案への返事。`approve` だけが Google に予定を作る |
| `POST /api/voice/start` | `voice_start` | 本人 + 同意(`terms`、`voice`) | 1 | 部屋の記録(`record_voice_room`、終わっていない部屋の `ActiveVoiceRooms`)。LiveKit の設定が無ければターンを使わずに 503、その人(シナリオユーザーも匿名IDにまとめる)に終わっていない部屋があればターンを使わずに 409、上限なら 429 |
| `POST /api/voice/wait` | `voice_wait` | 本人 | - | -(最長 `VOICE_WAIT_MAX` 30 秒、既定 25 秒) |
| `POST /api/voice/result` | `voice_result_in` | 内部の鍵 | - | 音声相談の結果、会話にエージェントの返信を足す。部屋はまだ終わったとみなさない。「すべて消す」の前の部屋なら 410。下書きが `DRAFT_MAX`(2 万字)を超えたら 422 |
| `POST /api/internal/purge` | `internal_purge` | 内部の鍵 | - | 期間で消す掃除を今すぐ走らせ、消した数を返す(4.6)。CLI `python -m line_runtime.purge` が呼ぶ |
| `POST /api/voice/session` | `voice_session` | 内部の鍵 | - | ワーカーのジョブの始まり(`joined`)と終わり(`ended`)。終わっていない部屋の記録(メモリだけ。`line_runtime/voice_rooms.py`)。`joined` でその人に別の部屋があれば `allowed: false` を返し、ワーカーはそのジョブを止める |
| `POST /api/resume/upload` | `resume_upload` | 本人 + 同意(`terms`、`resume`) | 1 | 読み取り結果、費用台帳。形式が違えば 400、10MB を超えたら 413、会話が替わっていれば 409、上限なら 429、API の失敗は 502 |
| `GET /liff/resume` | `liff_resume` | 画面 | - | -(読み取り結果。`rid` が最新でなければ 404) |
| `GET /liff/voice/draft` | `liff_voice_draft` | 画面 | - | -(下書き) |
| `GET`、`POST /liff/apply` | `liff_form`、`liff_submit` | 画面 | - | 応募の確定(`submit_application`)。欄には架空の値(`DEMO_FORM_VALUES`)を最初から入れる。入力値は読まず、保存しない |
| `POST /api/liff/session` | `liff_session` | LIFF の ID トークン(LINE の検証) | - | Cookie `aica_liff`。確かめられなければ 401 で Cookie を消す。JSON でなければ 415。LIFF の設定が無ければ 404 |
| `POST /api/liff/consent` | `liff_consent` | LIFF | - | 同意の記録(LIFF 画面の「同意して…」)。`terms` も受ける(task 239)。`terms` と一緒に `also`(`resume`、`voice`、`calendar` のどれか)を 1 回で記録できる(`also` は `kind: terms` のときだけ。ほかは 422)。`resume`、`voice` だけなら `terms` の後だけ(前なら 403)。版が違えば、どれも記録せず 409。`terms` を初めて記録したら `logic.await_greeting`(次のトークを挨拶から。push はしない) |
| `GET /liff/line` | `liff_line_entry` | LIFF | - | -(LIFF アプリのエンドポイント URL。`liff.state` があれば殻) |
| `GET /liff/line/resume`、`GET /liff/line/voice/draft` | `liff_line_resume`、`liff_line_voice_draft` | LIFF | - | -(`/liff/resume`、`/liff/voice/draft` と同じ中身。`scenario_user` は無い) |
| `GET`、`POST /liff/line/apply` | `liff_line_form`、`liff_line_submit` | LIFF | - | 応募の確定(`/liff/apply` と同じ) |
| `GET /liff/line/mic-check` | `liff_line_mic_check` | -(本人を決めない) | - | -(マイクの確認。LIFF の設定が無ければ 404) |
| `POST /api/liff/mic-check` | `liff_mic_check_log` | -(本人を決めない) | - | ログに 1 行(`line_runtime.mic_check`)。決まった項目の外は 422、JSON でなければ 415 か 422、1 日 500 行を超えたら 429。LIFF の設定が無ければ 404 |
| `POST /line/webhook` | `line_webhook` | LINE の署名 | イベントごとに 1(アカウント連携は 0) | 4.11、4.12。設定が無ければ 404。受けた webhook のイベントの ID(`data/line_events.json`)、会話、事業者の状態、費用台帳、連携の表 |
| `GET`、`POST /provider/login` | `provider_login_page`、`provider_login` | 事業者の会員のログイン(Cookie は見ない) | - | 4.12。ログインの失敗の数、nonce。できたら LINE の accountLink の画面へ 303。ID かパスワードがちがえば 401、ロック中は 429、linkToken の形が違えば 400 |
| `GET /api/dev/link` | `dev_link` | Cookie | - | -(開発者画面の「アカウント連携」。匿名ユーザーIDと `provider_id`) |
| `POST /api/dev/link/start` | `dev_link_start` | Cookie + 書き込みの枠 | - | 偽物の LINE の linkToken、bot が出した linkToken の記録。連携済みなら 409 |
| `POST /api/dev/link/unlink` | `dev_link_unlink` | Cookie | - | 連携の表から外す |
| `GET /fake-line/dialog/bot/accountLink` | `fake_line_account_link` | Cookie(開いた人が linkToken のユーザーか) | - | 4.12。偽物の LINE の accountLink の画面。知らない linkToken は 404 |

- Cookie `aica_uid` は HttpOnly、SameSite=Lax です。`AICA_SECURE_COOKIE=1`(コンテナの image の既定)のときは Secure も付けます。匿名ユーザーIDを発行するのは画面を開いたとき(`_issue`)だけで、API は発行しません
- Cookie の期限(`ANON_COOKIE_MAX_AGE`)は 180 日です。`_issue` は Cookie があって形が正しいときも、同じ ID で書き直して期限を延ばします。
  期限は最後に画面を開いた日から数えるので、毎日使う人が 181 日目に ID を失いません。API は書き直しません
- `GET /api/profile/export`(「データを書き出す」。[個人情報の設計メモ](../design/privacy.md) の 3.7)は `Content-Disposition: attachment` の
  `aica-data-<日本時間の日付>.json` を、`Cache-Control: no-store` で返します。範囲は「すべて消す」と同じで、本人と同じ Cookie のシナリオユーザーです。
  中身は `profile`(`GET /api/profile` と同じ)、`stored`(`profile.stored`。`state.json` の行そのままと、連携の `provider_id`)、
  `conversations`(`LineRuntime.conversations_of`。会話ごとに `history` の形)、`costs`(`Ledger.rows_of`。費用台帳の行)です。
  本人とシナリオユーザーの `user_lock` の中で読みます(`_own_users`。「すべて消す」と同じ順)。見るだけなので、最後の利用に数えず、状態にいない人の行も作りません。LINE の人の書き出しは「データを見る」の返事です(4.11)
- ブラウザから本文で受け取るユーザーIDは、どれも `_require_own` を通します。URL には載せません(`logic.liff_url`)。
  ブラウザの履歴、アクセスログ、Referer に残るためです
- 事業者の状態にユーザーが書かれるのは、Cookie を持つ本人が話したときと、開発者画面でシナリオを始めたときだけです。
  Cookie の無い `POST /api/talk/open` は 401 で、何も書きません
- ターンを数えるのは `DailyQuota.try_take` を呼ぶ 4 つの口です(`turn.run`、音声相談の開始、履歴書のアップロード、AI つきのゲームの開始)。上限のときは LLM を呼びません(ゲームは AI なしで始める)
- IP は `_client_ip` が決めます。`AICA_TRUST_PROXY=1` のときだけ `X-Forwarded-For` の最後の値を使います

### 3.2 NDJSON の行(`POST /api/event/stream`)

1 行 1 件の JSON で、`kind` が種類です。`POST /api/event` は同じ処理で `reply` の中身だけを返します。

| `kind` | いつ | 中身 |
|---|---|---|
| `start` | 最初に 1 回 | `event`、`entry`、`event_kind`、`model` |
| `gate` | プッシュのとき | `push_trigger` の結果(`allowed`、`reason` か `trigger` と `facts`) |
| `thread` | 本番のトーク画面(`thread` を送ったとき)で、LLM を呼ぶ前 | このターンの会話の番号 |
| `llm` | LLM の呼び出しごと | `ms`、`input_tokens`、`output_tokens`、`cache_read`、`cache_write`、`tool_calls` |
| `tool_start` | ツールの実行の前 | `calls`(名前と引数) |
| `tools` | ツールの実行の後 | `ms`、`calls`(名前、引数、`runtime._summary` の 1 行) |
| `reply` | 最後 | `render` の結果 + `search_track`。プッシュを送らないときは `sent: false` と `reason`、上限のときは `limited: true` |
| `stale` | 別のタブで会話が替わっていた | 今の会話の番号 |
| `error` | 途中で例外 | `型名: 文`(応答を返し始めた後なので HTTP のエラーにできない) |

`render` の結果(返信)は `entry`、`track_switch`、`bubbles`、`quick_replies`、`cards`、`unknown_job_ids`、`buttons`、`actions`、
`tools` です。`track_switch` には Web サーバーが今の状態(`profile.switch_status` の `undoable`、`undone`、`past`、`gone`)を足します。
挨拶の返信の `actions` とゲームの `buttons` は、モデルではなくコードが決めたものです(4.9 の「挨拶の入口のボタン」)。

### 3.3 事業者のツール(MCP)と業務ロジック

エージェントは `load_mcp_tools` で全部のツールを読みます。音声アドバイザーは `ProviderMCP` の 7 つだけを使います。

| ツール | 中身 | 書くもの(事業者の状態のキー) | 音声 |
|---|---|---|---|
| `get_user_conversation_summary` | `logic.conversation_summary` | - | 使う |
| `get_user_recent_applications` | `logic.recent_applications` | - | - |
| `get_user_form_exit` | `logic.form_exit` | - | - |
| `recommend_jobs` | `logic.recommend` | - | 使う |
| `relax_conditions` | `logic.relax` | - | 使う |
| `answer_job_question` | `logic.answer_material` | - | - |
| `get_application_status` | `logic.application_status` | - | - |
| `resume_application_form` | `logic.resume_form` | 元データの `form_fill`、`provider_writes` | - |
| `save_job` | `logic.save_job` | 元データの `save`、`provider_writes` | - |
| `save_user_preferences` | `logic.save_preferences` | `preferences` | 使う |
| `set_search_track` | `logic.set_search_track` | `track_history` | 使う |
| `get_counseling_playbook` | `logic.counseling_playbook` | - | 使う |
| `start_baito_consultation`、`baito_turn`、`end_baito_consultation` | `baito.session.start`、`turn`、`end` | `baito`(進めている間)、`baito_paused`(v5 の「あとで」)、`preferences`、`baito_block` | - |
| `start_career_consultation`、`career_turn`、`end_career_consultation` | `career.session.start`、`turn`、`end` | `career`(進めている間)、`preferences`、`career_profile` | - |
| `update_career_card` | `career.store.update` | `career_profile` | - |
| `record_conversation_outcome` | `logic.record_outcome` | `outcomes` | 使う |

- 本人の行動を読むツールは、`behavior.view`(要約に、会話の中で書いた分を重ねたもの)だけを読みます。行動の元データは読みません(5.8)。
  `get_user_conversation_summary`(連携している人)と `get_application_status` は、要約を作った時刻 `as_of` を返します
- `get_user_conversation_summary` は、条件の問いの選択肢の候補 `condition_options` も返します(連携していない人にも)。`set_search_track` は、
  区分を切り替えたときだけ、切り替えた後の区分の `condition_options` を返します(給与の区切りは区分で変わるので、要約を読み直さずに聞けるように。4.9)
- Prompt `job_assistant(entry)` は `prompts/job_assistant.md` に、`entries.json` の入口の文(無い入口は `A`)を足して返します
- Resource `jobs://faq` は `fixtures/faq.json` をそのまま返します
- 一覧に無い職種、エリア、属性の値は、0 件で返さずに `error` と使える値の一覧を返します(`_job_type_error`、`_area_error`、`_filters_error`)。
  エージェントが指定し直せるようにするためです
- 保存のツールは、受け付けなかった項目と理由を返します(`save_preferences` は `rejected` と `note`、`resume_form` は `rejected_pii` と `note`)
- `record_outcome` は、`wait` の理由に `REFUSAL_WORDS` の断りの言葉が無ければ記録しません。相談のまとめが 200 字を超えても記録しません。
  理由とまとめからは電話、メール、住所らしい所を消します(`redact_personal`)
- `set_search_track` は根拠の発言が空なら記録しません。根拠からは電話、メール、住所らしい所を消し(`redact_personal`)、200 字で切ります
- `resume_form` は、`PII_FIELDS` の項目と、値に電話、メール、住所らしい所を含む項目(`personal_value`)を `rejected_pii` に入れ、
  「入力済み」にしません(`form_fill` に書かない)。残りは LIFF 画面で入れてもらいます
- `save_user_preferences`、`set_search_track`、`record_conversation_outcome` は、音声ワーカーだけが渡す `room`(音声相談の部屋)を
  受け取ります。その部屋が `forgotten_voice_rooms` にあれば、何も書かずに `error`(`FORGOTTEN_ROOM_ERROR`)を返します(4.6)。
  トークのエージェントには `room` を見せません(`runtime.chat_tools` がツールの引数から外す)

Web サーバーと評価がツールを通さずに直接呼ぶ事業者の関数は、`push_trigger`、`talk_entry`、`record_talk_open`、`search_track`、
`saved_jobs`、`form_exit`、`submit_application`、`save_resume_upload`、`resume_upload`、`record_voice_result`、`voice_results_since`、
`voice_result`、`voice_result_count`、`record_voice_room`、`voice_room_forgotten`、`liff_url`、`_md`、
`conversation_summary`(開発者画面)、`save_preferences` と `set_search_track`(シナリオの準備の `evals.scenarios.prepare`)と、
`profile` の関数です。Web サーバーと評価が事業者の関数を直接呼ぶのは、HLD の 1.1 で認めた形です(R1、ADR-0003)。
守る境界はエージェントの側だけです。エージェントは事業者のツールと、イベントの入力に添えた事実を通してだけ事業者の事実を得ます(HLD の 1.1)。

### 3.4 音声アドバイザーのツールと、画面とのやりとり

`ResumeAdvisor` の `@function_tool` です。説明の文は LLM への指示を兼ねます。

| ツール | 中身 |
|---|---|
| `set_search_track(track, evidence)` | 事業者に記録し(ユーザーが分かるとき)、今の区分で使わない希望を外し、音声版の playbook を読み直して `update_instructions` で指示を入れ替える |
| `save_user_preferences(...)` | 今の区分で使う項目だけを `_PROVIDER_PREF_KEYS` の範囲で事業者に保存する(`on_track`) |
| `propose_jobs(...)` | 希望から `build_recommend_args` で引数を作り、事業者の `recommend_jobs` を呼ぶ。`search_only` でなければ希望を保存する。`relax` で外した条件は `relaxed` に分ける。`exclude_ids` は相談の終わりまで足していく。0 件なら `relax_conditions` で外す候補を返す(`_zero_hit_reply`) |
| `web_research(query)`、`research_company(name, hint)` | Anthropic の web 検索のサーバーツール(`web_search_20260209`、dynamic filtering なし、1 回の調べもので `max_uses` 2 回まで。`VOICE_RESUME_PROVIDER=openai` なら Responses API の `web_search`)で調べ、検索の後の答えだけを、出典のリンクを消して話し言葉で返す。1 回の相談で `MAX_WEB_SEARCHES` 回まで(7.1。`wage_average` の web の分と合わせて数える)。問い(`_research` の `subject`)に電話、メールか、住む言葉が無くても住所の形があれば(`has_pii`、`looks_like_address`。1.8)、調べずに `PERSONAL_QUERY_REPLY` を返す(表示も出さず、回数にも数えない。`wage_average` の web の分も同じ) |
| `wage_average(area, job_type)` | 職種の指定が無く、全国か東京都なら参考データから答える。それ以外は web で調べる |
| `finalize_interview(summary)` | 4.4 の後半。2 回目は保存も送信もしない |

画面とは LiveKit のデータチャネル(topic `voice-resume`)でやりとりします。

| 向き | `type` | 中身 |
|---|---|---|
| ワーカー → 画面 | `status` | 「何をしているか」の表示(`label`)と、その終わり(`done`) |
| ワーカー → 画面 | `jobs` | 検索の結果(`jobs`、`total`) |
| ワーカー → 画面 | `track` | 切り替えた雇用区分 |
| ワーカー → 画面 | `draft` | 下書き(`document_kind`、`markdown`、`files`) |
| 画面 → ワーカー | `end` | 「面談を終える」。ワーカーは `finalize_interview` を呼ぶよう指示して返信を作らせる。返信は相談ごとに 1 回だけで、2 回目からと時間切れの締めの後の `end` には返信しない(`agent.SessionGuard`)。その返信で下書きを保存できなかったら、時間切れのときに保存させる |

## 4. 主な流れ

### 4.1 トークの 1 ターン(`LineRuntime.handle_stream`)

HLD の 4.1 の、LineRuntime の中です。

```mermaid
sequenceDiagram
    autonumber
    participant S as Web サーバー(event_stream)
    participant H as handle_stream
    participant T as _turn(別の task)
    participant C as 会話(AsyncSqliteSaver)
    participant G as エージェント(create_agent)
    participant D as 事業者の MCP サーバー
    participant L as 費用台帳

    S->>H: user_id、event、text、facts、talk_thread、notice、new_conversation
    H->>T: asyncio.create_task(_running に入れる)
    T->>T: event_input で入力の文を作る
    T->>T: ユーザーの排他(_locks[user_id])を取る
    opt 挨拶かプッシュ、または new_conversation
        T->>T: new_conversation(番号を 1 つ進める)
    end
    alt 発言かアップロードなのに、会話の番号が talk_thread と違う
        T-->>H: stale
    else
        T-->>H: thread(talk_thread があるとき)
        T->>C: aget_state(最初のターンか)
        T->>G: astream(本人の入力。続きのターンなら前に知らせ。最初なら entry と line_user_id)
        loop モデルとツール
            G->>G: ScenarioMiddleware が指示を作る
            G-->>T: model の更新(使ったトークン、ツールの呼び出し)
            T->>L: Ledger.record(1 呼び出し 1 行)
            T-->>H: llm、tool_start
            G->>D: ツール(PinUserMiddleware が line_user_id を固定)
            D-->>G: 事実(JSON)
            T-->>H: tools
        end
        G->>C: チェックポイントを保存
        T->>C: aget_state
        T-->>H: reply(render の結果)
    end
    H-->>S: 行を順に返す
```

- 入力の文は `event_input` が作ります。挨拶とプッシュは `[イベント: ...]` で始まる文です。アップロードは `facts` の確認の吹き出しを入れます。
  本人の発言は `redact_personal` で伏せた文です。Web と LINE は `turn.accept` で伏せ済みで、ここでも伏せるのは、評価などが `handle` を直に呼んでも
  伏せない文が LLM と会話に入らないようにするためです
- `new_conversation` は、発言でも新しい会話を始める指定です。LINE の発言で、最後のやりとりから間が空いたときだけ真です(4.11)。
  新しい会話の最初のターンなので、`entry`(A)と `line_user_id` を書き、知らせは置きません
- 知らせ(`notice`)は、続きのターンの本人の入力の直前に `HumanMessage(additional_kwargs={"profile_notice": True})` で置きます。
  新しい会話を始めるターンでは使いません(最初に事業者の要約を読むので)
- 受け取り手が切れても `_turn` は最後まで進みます(`handle_stream` は `queue` を読むだけ)。ツールの結果が無い会話を保存しないためです
- `render` は、会話の中のツールの結果と音声相談の結果から `CARD_KEYS` を持つものを拾い、モデルの `job_ids` のうち拾えたものだけをカードにします。
  ボタンは `/liff/` で始まる URL だけを通します。切り替えの表示(`track_switch`)は、そのターンの `set_search_track` の結果の `recorded` から作ります
- 挨拶のターン(`EVENTS` の種類が `greet`)では、`_turn` が LLM を呼ぶ前に `_read_summary`(事業者の要約を MCP のツールで読む。LLM は呼ばない)と
  `greeting_entries` で入口のボタンを決め、会話の state の `greeting_entries` に書きます。`render` は、state に `greeting_entries` があり、
  そのターンが会話の最初の本人側の入力(挨拶のイベント)のときだけ、`actions` をそれに置き換え、`buttons` からゲームの入口(`is_arcade_entry`)を除いて
  コードのボタンを先に足します(呼び出しの上限で返した謝り `TURN_LIMIT_REPLY` には付けません)。`history` も同じ state を渡すので、
  画面を開き直しても挨拶のボタンは同じです(4.9 の「挨拶の入口のボタン」)

Web サーバーの `event` と `event_stream` は、`_require_own` の後に `turn.accept`(イベントの名前と、空の発言・長すぎる発言(`MAX_TEXT_CHARS`、5000 字)の確かめ、アップロードの事実
(`upload_facts`))を呼び、`turn.run` でターンを進めます。`accept` は、発言の電話、メール、住所らしい所を `redact_personal` で `[個人情報を削除]` に置き換え
(長さは本人が書いた文と伏せた後の文の両方で数えます。伏せると長くなることがあるため)、伏せた後の文を `Turn.text` に、伏せたかを `Turn.redacted` にします。`run` は、伏せたターンの `reply` の行に
`redacted: true` を付けます。`/api/talk/history` は、`[個人情報を削除]` を含む発言のターンに `redacted: true` を付けます。`run` は、プッシュなら上限に空きがあるかと `push_trigger` → `stale_thread` →
`try_take` → `profile_notice` → LineRuntime の順に進み、行を順に出します。返信が返ったら `record_open` が、渡した知らせを消し
(`profile.take_changes`)、本番のトーク画面(`thread` あり)の挨拶なら開いた記録を残し、読み取れなかったアップロードの事実を捨てます。
LineRuntime が stale を返したら、使ったターンを `refund` で返します。`event` は `turn.reply_of` で最後の返信だけを返し、
`event_stream` は行をそのまま NDJSON にします(最初に `start` を足します)。

`run` は、LineRuntime を回し始めてから終わるまでの例外を包みます。LineRuntime の `ValueError` は `BadTurn`(`ValueError` の子)に、
ほか(`reply` と `stale` の行の副作用の `ValueError` も)は `TurnFailed` に包みます。`event` は `BadTurn` を 400 にし、`TurnFailed` は 500 のままです。
`event_stream` は 2 つを `error` の行にし、文は包む前の例外の名前と文にします(`_error_text`)。その前の受け付け(`push_trigger` など)の
例外は包まないので、`event` は 500、`event_stream` は `start` の行の後に応答が途中で切れます。

### 4.2 トークを開く

```mermaid
sequenceDiagram
    autonumber
    participant P as トーク画面(talk.html)
    participant S as Web サーバー
    participant R as LineRuntime
    participant D as 事業者の状態

    P->>S: POST /api/talk/open
    S->>R: user_lock の中で conversation(user_id)
    R-->>S: thread、last_at、turns、greeted
    opt 使い始める同意がまだ(初めて開いた、版が上がった)
        S-->>P: event なし、consent(文言と版)
        P->>P: 同意の画面を重ねる(押すまで LLM を呼ばない)
        P->>S: POST /api/consent(terms、示した版)
        S->>D: consents に記録(版が違えば 409)
        P->>S: POST /api/talk/open(開き直す)
    end
    opt 挨拶が保存されているのに、開いた記録が無い
        S->>D: record_talk_open
    end
    alt 最後のやりとりから 30 分以内
        S-->>P: event なし、thread
        P->>S: GET /api/talk/history
        S-->>P: turns(history の結果)
    else それ以外
        S->>D: talk_entry(開いた記録があれば revisit)
        S-->>P: event(visit か revisit)、thread
        P->>S: POST /api/event/stream(その event)
    end
```

- 同意の文言と版は `line_runtime/consent.py` の 1 か所です。`talk_open` は同意の状態(`consent.view`: 版の `tag`、まだの同意 `needed`、
  文言 `texts`、規約とポリシーへのリンク)を返し、画面は履歴書と音声の同意にもこれを使います(`talk-core.js` の `setConsent`、`ask`)。
  履歴書は「同意してファイルを選ぶ」を押したその場でファイルを選ぶ画面を開き(押した操作の中でしか開けないため)、同意の記録が
  終わるまで選んだファイルを送りません。音声は、同意してから音声相談のシートを開きます。開発者画面はシナリオを始める前に
  `GET /api/consent` を読み、まだなら同じ同意の画面を出します
- 開いている間に同意の記録が無くなったとき(別のタブで「すべて消す」をした、版が上がった)、サーバーは 403 で断ります。トーク画面は
  送れなかった発言を入力欄に戻して開き直し(同意の画面が出る)、履歴書と音声は同意の状態を読み直して、次に使うときに同意の画面を出します
- 会話の番号は、最初に使うとき `_current` がチェックポイントの最大の番号から復元します。再起動しても古い会話に戻りません
- `LineRuntime.conversation` の `last_at` は、返信のある会話の最後のチェックポイントの時刻です。返信の無い会話は続けません
- 続けるかは `server.talk_continues` が決めます(`last_at` が None でなく、`clock()` との差が `TALK_RESUME_WINDOW`(30 分)以内)。
  LINE のテキストのメッセージも同じ関数で決めます(4.11)。LINE のテキストだけ、過ぎていても前の問いのボタンの答えなら続けます
- `history` は 1 ターン 1 件で、本人の発言(イベントなら None)と返信(`render` と同じ形)を返します。アップロードと音声相談の
  ターンは、会話に添えた `upload`、`voice` から描き直します。画面の URL は記録から取らず、`liff_url` で組み立て直します

### 4.3 履歴書のアップロード

HLD の 4.2 の詳しい手順です。

1. `resume_upload` は拡張子(`media_type`)、空、大きさ(`MAX_UPLOAD_BYTES`)、会話の番号を確かめてから `try_take` します
2. `extract_bytes` がファイルを Responses API の content part にして読み取り、出力に `scrub_pii` をかけます(下の表)。
   PDF の解析は CPU を使うので、`asyncio.to_thread` でイベントループの外で行います。
   使ったトークンは `Ledger.record(user_id, "resume_upload", ...)` で費用台帳に書きます
3. 読み取れた項目が無ければ(`unconfirmed` を除いて空)、事業者に保存せず、`app.state.unread_uploads` に事実を置きます
4. 読み取れたら `logic.save_resume_upload` が、`personal` を空にし、もう一度 `scrub_pii` をかけ、`resume_upload_seq` から番号を振って
   最新の 1 件として保存します。`profile.resume_uploaded` が、まだ渡していない「履歴書を消した」知らせを落とします
5. 画面は確認の吹き出しを出し、`/api/event/stream` に `resume_upload` を送ります。`turn.upload_facts` は事業者の読み取り結果か
   `unread_uploads` から事実を作ります(画面からは受け取りません)
6. 入力の文(`event_input`)は、画面に出した確認をくり返さずに読み取り結果を見て続けるよう指示します。エージェントは事業者の要約
   (`get_user_conversation_summary`)を呼び直して `uploaded_resume` を見て、次の 1 問を返します

`content_part` が送る形です([privacy.md](../design/privacy.md) の 3.2 の案 B)。

| ファイル | 送るもの | 決め方 |
|---|---|---|
| テキストのある PDF | `input_text`。`PDF_TEXT_HEADER` と、ページごとのテキスト(pypdf の `layout` で取り出し、行末の空白と続く空行を詰める) | `pdf_text` が文字列を返したとき |
| それ以外の PDF | `input_file`(`filename` は `resume.pdf`) | `pdf_text` が None のとき |
| JPEG、PNG | `input_image` | 拡張子 |

`pdf_text` は、次のどれかがあれば None を返し、ファイルをそのまま送ります。テキストだけでは書いた中身が欠けるか、
手元の解析に手間がかかりすぎるためです。迷うときは、ファイルをそのまま送る側(前の送り方)に倒します。

- 読めない PDF(壊れている、開くのにパスワードが要る)。編集の制限だけのパスワードなら、テキストを取り出せるのでテキストだけを送ります
- 大きすぎる PDF。`MAX_PDF_PAGES`(10)より多いページ、`MAX_PDF_TEXT_CHARS`(取り出したテキストで 4 万字)、
  `MAX_PDF_CONTENT_BYTES`(1MB)を超える描画の命令です。作り込んだ PDF で、Web サーバーの CPU とメモリを使わせないためです。
  描画の命令は、テキストを取り出す前に `_scan` が次の 2 つで確かめます
  - 展開: pypdf の展開の上限(`apply_configuration` で、この呼び出しの間だけ)を 1 本 1MB に下げ、展開しながら止めます。
    ページと、そこから届く Form XObject(入れ子も、呼ばれていないものも)の展開した大きさの合計も 1MB までです
  - 解析: pypdf は Form を呼ぶたびに解析し直すので、Form の中身を呼んだ回数だけ足した大きさ(`_expanded`)も 1MB までです。
    呼んだ回数は、テキストを取り出すときと同じ pypdf の字句の解析(`ContentStream` の `Do` の命令、`_do_calls`)で数えます。
    正規表現で数えると、名前と `Do` の間にコメント(`%…` と改行)をはさんだ PDF をすり抜けるためです。同じ Form は 1 回だけ解析します。
    `MAX_FORM_DEPTH`(8)より深い入れ子と、自分を呼ぶ Form も、ファイルを送ります
  - 測った結果: 手元の Mac で、50MB に展開される命令(ファイルは約 50KB)と、10MB に展開される Form は 0.1 秒以内に None を返し、
    Python が確保するメモリは数 MB です。196KB の Form をコメントをはさんで 300 回呼ぶ PDF は、約 0.1 秒で None を返します
    (正規表現で数えていたときは、テキストを返すまで約 42 秒)。上限に近い正しい PDF(線を引く命令で 950KB)は、
    取り出しまでして約 1.5 秒かかります(tracemalloc でメモリを測りながらだと約 13 秒)。
    アップロードは読み取りの前に会話数を 1 つ使うので、くり返しはその上限で抑えます
- リンク以外の注釈。閲覧アプリで書き込んだ文字(FreeText)、フォームの入力欄(Widget)、貼った画像(Stamp)、手書き(Ink)、図形など
- ページの面積(CropBox)の `MAX_PAGE_IMAGE_SHARE`(1 割)以上を覆う画像。OCR の文字を重ねたスキャンで手書きを OCR の文字に
  置き換えないため、職歴の表などを画像で貼った PDF でその中身を落とさないためです。顔写真の欄(30×40mm)は A4 の 2% ほどです。
  ページの画像と BI … EI の画像は面積を数え、Form XObject の中に画像があるページは面積を数えずにファイルを送ります
- 空白を除いて `MIN_PAGE_CHARS`(50 字)に満たないページ。スキャンしたページ、スキャンアプリの透かしだけのページ、
  文字を図形にした PDF です。「以上」だけの最後のページがあっても、ファイルを送ります
- 読めない字(結合文字、私用領域、制御文字、置き換え文字)が `MAX_BAD_CHAR_SHARE`(1 割)以上のページ。ToUnicode の壊れたフォントの PDF です
- ToUnicode の無い Type0 のフォント(`/Encoding` が `/Identity-H`、`/Identity-V`、埋め込みの CMap)。pypdf はグリフの番号を
  そのまま字にするので、ASCII や別の漢字が出て、読めない字の割合では見分けられません。ページと Form XObject のフォントを見ます。
  `UniJIS-UCS2-H` のような Unicode に引ける CMap(サンプルの 01)は、テキストだけを送ります
- `layout` で取り出せない字があるページ。pypdf の `layout` は Form XObject の中のテキストを取り出しません。
  面積を測るときの取り出し(`layout` ではない)の字が、`layout` の字に全部あるかを比べます

`PDF_TEXT_HEADER` は、表の「年」「月」の列の数字を「2020年4月」の形で書くよう添えます。テキストでは列の見出しと数字が離れ、
`period` が「2017  4」になったためです(10 章の「履歴書の読み取り」)。

### 4.4 音声相談(音声ワーカーの中)

HLD の 4.3 の、音声ワーカーの中です。

```mermaid
sequenceDiagram
    autonumber
    participant K as LiveKit Cloud
    participant E as entrypoint
    participant A as ResumeAdvisor
    participant D as ProviderMCP(事業者の子プロセス)
    participant O as Anthropic(既定)
    participant F as data/voice-resume/
    participant S as Web サーバー

    K->>E: job(部屋)
    E->>D: start(python -m provider_mcp.server を起動)
    E->>K: connect、wait_for_participant
    E->>E: participant_user_id(metadata の user_id)
    Note over E,D: prepare_advisor
    E->>D: get_user_conversation_summary、get_counseling_playbook(区分、voice)
    E->>A: ResumeAdvisor を作る(区分、playbook、希望、相談のまとめ、履歴書)
    E->>K: AgentSession.start、挨拶(greeting_instructions)
    loop 相談の間
        A->>D: set_search_track、save_user_preferences(部屋つき)、recommend_jobs、relax_conditions
        A->>O: web_research、research_company(本人が聞いたとき)
    end
    A->>O: finalize_interview から write_outputs、build_draft(下書き)
    opt WRITE_FILES(開発のときだけ。既定は書かない)
        A->>F: 下書き(json、md)、文字起こし、求人の提案
    end
    A->>K: データチャネルで draft
    A->>S: POST /api/voice/result(内部の鍵)
    alt 410(すべて消した後)
        A->>F: 書いたファイルがあれば消す
    else 届いたか、ほかの失敗
        A->>D: record_conversation_outcome(propose か consult、相談のまとめ、部屋つき)
    end
```

- 会話の段階の結果はコードが決めます。求人を提案できたら `propose`、できなければ `consult` です(`ResumeAdvisor._record_outcome`)
- 下書きの書類は今の区分で決まります(`prompts.document_kind_for`)。正社員なら職務経歴書、それ以外は履歴書です
- `_deliver_to_talk` が送るのは `user_id`、`jobs`(事業者のカードの形)、`draft_markdown`、`document_kind`、`files`、`preferences`
  (今の区分で使う、事業者に保存できる項目だけ)、`room` です
- Web サーバー(`voice_result_in`)は `logic.record_voice_result` で求人を事業者の求人データから作り直し、`voice_reply` の返信を
  `LineRuntime.add_voice_result` で今の会話に足し、待っているシート(`voice_ready` の `Condition`)に知らせます
- トークの途中のハーネスの相談(アルバイト・パート、正社員)は、本人が部屋に入ったと知らせが来たとき(`voice_session` の joined)に
  閉じ、そこまでの確かめた答えを保存します(`server._end_consultations`)。ワーカーはその後に本人の希望を読み、面談の中で話した希望を
  保存するので、音声で聞き直さず、閉じるときの保存が音声の希望を上書きしません。joined が届かなかったときのために、結果を足す前にも
  閉じます。結果の後の本人の発言は、トークの AI が受けます(task 364)
- トークに届かなかったとき(410 以外)は、警告のログだけで、会話の段階の結果は記録します(R20)。ただし、通話の途中で
  「すべて消す」をした部屋なら、事業者が記録を断ります(4.6)。既定ではファイルに書き出さないので、下書きはどこにも残りません。
  締めの返答も「保存した」とは言わず、残せなかったことを伝えます(`finalize_interview`)

### 4.5 音声アドバイザーの決まり

相談の進め方(何を明らかにするか、掘り下げ方、選択肢の作り方、保存先)は、チャットと同じく事業者の playbook の音声版にあります
(`provider_mcp/playbooks/{区分}_voice.md` と `common_voice.md`)。`prompts.advisor_instructions` は、区分によらない音声の決まりに、
今の区分の playbook を足して指示にします。playbook が読めないときは `FALLBACK_PLAYBOOK` で続けます。

区分によらない決まり:

- 雇用区分: 事業者の要約の `search_track` の playbook で始めます。未定なら最初に 1 問で確かめます。明示と強い合図なら
  `set_search_track` で切り替えます。履歴書の内容や前に話した希望だけでは切り替えません
- 今の区分で使わない条件(正社員の相談での時給、時間帯、週の日数、アルバイト・パートの相談での希望年収、働き方、時期)は、
  検索にも保存にも入れません(`jobs.on_track`、`PARTTIME_ONLY_KEYS`、`FULLTIME_ONLY_KEYS`)
- 本人が話した希望と本人のことは、その場で本人の言葉のまま保存します。検索のために外した条件と、推測した職種は保存しません
- 0 件のときは `relax_conditions` で「どの条件を外すと何件になるか」を調べ、どれを外すかを本人に 1 回で選んでもらいます
- 出さない求人(電話が中心の求人、すでに出した求人)は `exclude_ids` で外し、相談の終わりまで覚えます。外して探し直して 0 件なら、
  前の提案を残します(本人が聞いた求人はトークに届く。2026-10-04 のユーザーの決定)
- 事業者の要約に前に話した希望、相談のまとめ、アップロードした履歴書があれば、指示に足して確認形で使います(`stated_preferences_note`、
  `consultation_summary_note`、`uploaded_resume_note`)。履歴書の要点は大事な順に `RESUME_NOTE_MAX_CHARS`(600 字)に収まる行だけを入れ、
  行の途中では切りません。氏名と連絡先は事業者の要約に無いので、指示にも入りません
- アルバイト・パートの相談は全体 3〜5 分、6〜8 問、1 つのテーマの掘り下げは 1 回までです(`parttime_voice.md`)。
  正社員は全体 5 分前後で、成果の数字は職歴 1 件につき 1 回だけ聞きます(`fulltime_voice.md`)

誠実さの決まり(`prompts.py` の先頭と下書きの指示):

- 声色、話し方、性格、感情、思考の傾向を推し量りません
- 本人が言ったことと、会話で確かめた事実だけを書きます。あいまいな点は下書きに入れず、`unconfirmed` に分けます
- 「本人の希望」(`preferences`)と「検索に使った条件」(`recommend_args`、`relaxed`、`search_attempts`)を分けて記録します
- 氏名、住所、電話番号、メール、生年月日は聞かず、保存しません(下書きの `personal` は常に空、`resume_draft.pii.scrub_pii`)
- 下書きは本人が確認して直してから使うものです。画面と Markdown にそう書きます

音声が途切れる、割り込まれる問題への手当て(`agent.entrypoint` と `config`):

- スピーカーの音をマイクが拾って割り込みになるのが主な原因です。ブラウザでエコーキャンセルを有効にし(`talk-core.js`)、
  ワーカーは 0.8 秒より短い音では割り込まず(`MIN_INTERRUPTION_DURATION`)、誤った割り込みなら話を続けます(`resume_false_interruption`)
- 考え中の「えーと」で打ち切らないよう、多言語の turn detector と `MIN_ENDPOINTING_DELAY`(0.8 秒)、`MAX_ENDPOINTING_DELAY`(6 秒)で待ちます
- それでも切れるときはイヤホンを使います

### 4.6 消す

```mermaid
sequenceDiagram
    autonumber
    participant P as プロフィール画面
    participant S as Web サーバー
    participant R as LineRuntime
    participant D as 事業者の状態
    participant L as 費用台帳
    participant F as data/voice-resume/

    P->>S: POST /api/profile/forget(LINE は「データを消す」の確かめの後。下)
    S->>S: _forget_all: 消すユーザー = 本人のユーザーID + そのシナリオユーザー(事業者にいる人と一覧の人)
    S->>R: 全員の user_lock を取る
    loop ユーザーごと
        S->>R: forget(1 つのトランザクションで会話を消す)
    end
    S->>D: profile.forget_all(連番と、消す前の部屋を残して初期に戻す)
    S->>L: Ledger.forget(その人の行のユーザーIDを deleted にする)
    S->>S: unread_uploads を捨てる
    S->>F: 書き出した下書きのファイルを消す
```

- Google カレンダーの接続を外し(4.13)、会話を消してから、事業者の状態を消します。途中で失敗しても、もう一度押せばやり直せます
- `forget_all` は `resume_upload_seq`、`voice_result_seq` を残します。古いリンクの番号が、消した後の新しい結果を開かないためです。
  消す前に発行した部屋は `forgotten_voice_rooms` に移し、後から届いた結果を 410 で断ります。持ち越す値は、1 人の行を初期に戻すのと
  同じロックの中で書き戻します(`State.reset_user` の `keep`)
- 音声相談の途中で消したとき(`docs/design/privacy.md` の 3.8 の案 A):
  - 消した後も通話は続きます。ワーカーの事業者への書き込み(`set_search_track`、`save_user_preferences`、`record_conversation_outcome`)には
    部屋の名前が付き、事業者はその部屋が `forgotten_voice_rooms` にあれば何も書かずに断ります。判定は書き込みと同じ `state.update` の中
    (状態のファイルのロックの中)で行うので、「すべて消す」と書き込みが同時に来ても、間に合わない時間がありません(`logic._room_forgotten`)
  - 断られたら、アドバイザーは保存できなかったとだけ扱い、会話は続けます(今の保存の失敗と同じ。区分は切り替えません)
  - 相談の終わりにワーカーが結果を送って 410 を受けたときは、会話の段階の結果と相談のまとめを記録せず、書き出したファイルがあれば
    消します(`ResumeAdvisor._deliver_to_talk`、`finalize_interview`)。410 以外の理由で届かなかったとき(内部の鍵の設定違いなど)は、
    ファイルは開発で書き出したときだけ残ります(8 章、R20)。会話の段階の結果は、そのときも事業者が部屋を見て断ります
  - トークのツールは部屋を渡さないので、今までどおり書けます。消した後に始めた部屋の書き込みも通ります
- 履歴書を消す(`profile_resume_delete`)ときは、`close_conversation` で空の会話 n+1 を書いてから、それまでの会話をすべて消し、
  そのあと読み取り結果を消します。古い会話を開いたタブの発言は stale になります
- 閉じた会話は描き直せず、次の会話の文脈にも入りません。次にトーク画面を開くと、30 分以内でも新しい会話(再訪の挨拶)から始まります。
  消すこと自体は LLM を呼ばず、ターンも数えません
- ターン数の上限の数は消しません。消すと上限を逃れられるためです
- 費用台帳は、その人(`quota.person`。シナリオユーザーも)の行のユーザーIDを `deleted`(`FOLDED`)に置き換えます(`Ledger.forget`)。
  金額、トークン数、時刻、イベント、モデルは残すので、費用の合計は変わりません。進行中のターンが書いた行も外せるよう、`user_lock` の中で行います。
  ゲームの AI(`arcade_ai`)と履歴書の読み取り(`_read_resume`)は `user_lock` の外で台帳に書くので、消す前に始めた呼び出しが消した後に終わると、
  その行はユーザーIDつきで残ります(90 日で日ごとの合計になる)
  外した行も、90 日を過ぎたら掃除が日ごとの合計にまとめます(5.3)

LINE の「データを消す」([個人情報の設計メモ](../design/privacy.md) の 3.7):

- LINE のユーザーはプロフィール画面を開けないので、トークで「データを消す」(`FORGET_DATA_TEXT`)と送ります。`_line_data` は消す範囲の文
  (`FORGET_ASK_TEXT`)と、クイックリプライ「すべて消す」「やめる」を返します。どちらも postback で、押した文(`displayText`)がトークに出ます
- 「すべて消す」の postback のデータは `aica-forget=<番号>` です。番号は `secrets.token_urlsafe(16)` で、`app.state.line_forget_asks` に
  ユーザーごとに 1 つ、期限(10 分、`FORGET_CONFIRM_SECONDS`)と一緒にメモリで覚えます。番号が合い、期限の内なら `_forget_all(l-…)` で、
  Web と同じ処理で消します。会話、事業者の状態(連番と消す前の部屋は持ち越す)、連携の表、`unread_uploads`、音声の下書きのファイルです
- 確かめは 1 回だけ使えます。「やめる」は覚えた番号を捨てて `FORGET_CANCELLED_TEXT` を返します。番号が合わない(前の確かめ、
  ほかの人の確かめ)、期限切れ、再起動の後の確かめは `FORGET_EXPIRED_TEXT` を返し、消しません。番号が合わないときは、今の確かめを
  残します。期限の切れた確かめは、次に見る、消すの決まった文か確かめの postback を受けたときに、どのユーザーの分も捨てます。「すべて消す」と文で書いて送っても、ふつうの発言として
  ターンに流れます(postback のデータは本人が文で送れないため)
- LINE のアプリのトークの画面に残るやりとりは aica から消せないので、消した後の文(`FORGOT_TEXT`)でそう伝えます
- 友だち解除(`unfollow`)では消しません(4.11)

期間で消す掃除(`line_runtime.purge.purge`)の流れです。期間の数と理由は [docs/design/privacy.md](../design/privacy.md) の 3.3 です。

```mermaid
sequenceDiagram
    autonumber
    participant S as Web サーバー
    participant R as LineRuntime
    participant D as 事業者の状態
    participant L as 費用台帳

    Note over S: 起動時、1 日 1 回(_purge_daily)、POST /api/internal/purge
    S->>R: old_threads(最後のやりとりが 30 日より前の会話)
    loop 会話ごと
        S->>R: そのユーザーの user_lock の中で erase_old_thread(確かめ直してから消す)
    end
    S->>D: retention.sweep(last_seen_at の無い行に今を書く、持ち越した部屋の名前を 1 日で外す、180 日を過ぎた人を返す)
    S->>R: 180 日を過ぎた人とシナリオユーザー全員の user_lock を名前の順に取る
    S->>D: retention.still_expired(確かめ直す)
    S->>R: 残った人の forget(会話)
    S->>D: retention.remove_expired(行を丸ごと外し、連携と linkToken も外す)
    S->>S: unread_uploads、voice_ready を捨て、音声の下書きのファイルを消す
    S->>L: Ledger.fold_old(90 日を過ぎた行を日ごとの合計に)
    S->>R: vacuum(VACUUM と WAL の書き戻し)
    S->>D: provider_accounts.db の VACUUM
```

- 期間は人ごとです。`last_seen_at` はシナリオユーザーの行にも書き、その人(匿名ユーザーIDか LINE のユーザーID)の行のいちばん新しい時刻で数えます
- 180 日で消すときは `forget_all` を使いません。`forget_all` は連番と消した部屋を同じユーザーIDの行に書き戻すので、行がいつまでも残るためです
- 「すべて消す」で持ち越した行は、`forget_all` が消した時刻を `last_seen_at` と `forgotten_at` に書きます。部屋の名前は `forgotten_at` から
  1 日で外し、行は `last_seen_at` から 180 日で外します。1 日は、相談の長さの上限(`VOICE_RESUME_MAX_SESSION_MINUTES`、既定 10 分)に十分な余裕です
- `last_seen_at` の無い行(この仕組みの前からある行など)は、最初に見つけた掃除の時刻から数えます。fixtures のユーザーそのもの(評価用、例 `sim-new`)は対象にしません
- 境目はどれも「過ぎたら」です。ちょうど 30 日、180 日、90 日、1 日のものは残します
- 会話を消しても会話の番号のキャッシュ(`_threads`)は戻しません。消した会話が今の会話なら、次にトークを開くと返信の無い会話として新しい会話から始まります
- 180 日を過ぎた人は、全員まとめて 1 回で消します(`state.json` を人ごとに読み書きしない)。ファイルの読み書きはスレッドで行い
  (`asyncio.to_thread`)、その間もほかの要求とヘルスチェックに答えます。180 日を過ぎた人が一度に多くても、Web プロセスが止まらないためです
- ログは件数だけです(`purge.log`。privacy.md の 3.4 の決まり)。掃除が失敗しても Web プロセスは止めず、次の回にやり直します

### 4.7 求人の推薦(`logic.recommend`)

```mermaid
flowchart TB
    args["引数(区分、職種、エリア、時間帯、時給、年収、属性、働き方、keywords、exclude_ids、minor)"]
    err{"一覧に無い値?"}
    errout["error と使える値の一覧"]
    pool["全求人(posted_within_days なら新着だけ)"]
    match["_match: 区分、エリア(駅名も)、時間帯、職種(完全一致)、時給、年収の中央値、属性と働き方(_match_filters)。応募済みと exclude_ids を除く。minor なら minor_ok を通る求人だけ"]
    kw{"keywords あり?"}
    sem{"embedding が使え、最高値 - 中央値 ≥ SIM_PEAK?"}
    near["部分一致 または 意味が近い(SIM_FLOOR、SIM_RELATIVE、SIM_TOP)"]
    part["部分一致だけ(_keyword_hit)"]
    score["match_breakdown + keywords(SIM_WEIGHT × 類似度)+ salary"]
    top["点の高い順に最大 3 件、job_card + 理由(_reasons。本人のやりたいこと・経験と keywords に職種の語があれば _keyword_reason)"]

    args --> err
    err -- "はい" --> errout
    err -- "いいえ" --> pool --> match --> kw
    kw -- "いいえ" --> score
    kw -- "はい" --> sem
    sem -- "はい" --> near --> score
    sem -- "いいえ" --> part --> score
    score --> top
```

- 本人の傾向(`preferences`)は事業者 ID と連携したユーザーだけです。90 日以内の応募と、30 日以内の閲覧と保存から数えます
- 両方の区分の求人が残ったら(`mixed`)、時間帯の傾向は点にしません
- `keywords` で 0 件になり、意味検索は使えたが求人を分けられなかったときは、引数で探し直すための `keywords_note` を返します
- 理由は 2 つまでです。属性で絞った理由(2 つあるときは 1 つ目)、keywords の本人の言葉、属性の 2 つ目、過去の応募、時間帯、駅かエリア、職種、正社員の働き方、待遇の順に並べます。
  本人の話の理由は、決まった語彙と決まった形の 1 文だけで作ります(`_keyword_reason`)。本人の文の一部は引用しません。
  語彙は求人の職種の名前の語です(`reason_vocab`。「飲食ホール」→ 飲食ホール・飲食・ホール。「・」で切った部分の全体も入れ、切った語のうち広い語のスタッフ・管理などは除く)。長い語から当てます。
  その求人の職種の語が、保存したやりたいこと・経験と keywords の両方に語の全体であるときだけ、「カフェの仕事をしたいというお話に合います」「カフェのご経験を活かせます」を付けます。
  語の全体は、前後が漢字・カタカナ・英字でないことです(「飲食未経験」の「飲食」は数えない)。避けたいこと・不安は求人ごとに見ます。その求人の職種の語彙の語が 1 つでも語の頭から出てくれば、その求人には付けません(避けたいこと「アパレルはもう嫌」なら、アパレル販売の求人に「販売」でも付けない。「飲食店はもう嫌」の「飲食」も数える)。経験の項目のどこかに「未経験」や否定・初めての印(`NO_EXPERIENCE`)があれば、経験の項目は丸ごと使いません。
  意味が近いだけで選ばれた求人にも付けません。理由は [line-sim-scenarios.md の 20 章](../design/line-sim-scenarios.md) です
- `relax` は条件を 1 つずつ外した件数を数え、増えるものを多い順に 3 つ返します。雇用区分と `exclude_ids` は外す候補にしません
- `minor`(`MINOR_ARG`)が true なら、未成年(18 歳未満と、年齢が分からない人)に出せない求人を外します(`minor_ok`。
  [設計メモ baito-quick-start.md の 6.3](../design/baito-quick-start.md))。外すのは次の求人です。どれも求人の項目だけから決めます
  - `time_bands` に「深夜」がある
  - `shift` の時刻の幅(`shift_ranges`。「翌」か、終わりが始まりより前なら翌日)のどれかが、5 時より前に始まるか、22 時より後に終わる
    (「18:00〜翌1:00」「17:00〜23:00」「4:00〜9:00」は外し、「17:00〜22:00」は出す)
  - `shift` から時刻が読めない、またはフレックス(18 歳未満には使えない働き方。労働基準法 60 条)。安全側に倒す
  - `physical_level` が 3(重い作業)
- `relax` は `minor` を外す候補にせず、どの件数にも効かせます(「未成年を外すと N 件」を出さない)。
  MCP の `recommend_jobs`・`relax_conditions` と音声の `build_recommend_args` も同じ名前 `minor` を受け取ります(`tests/test_minor_search.py`)。
  付けないとき(false)は今までと同じ結果です。中学生以下は検索の前に止めます(`baito.session.job_block`)

keywords と属性の使い分けです。どの言葉をどの引数にするかは事業者の Prompt(`job_assistant.md`)にあります。

- 意味検索は、言い換え(「コーヒーが好き」「子どもに勉強を教えたい」)を部分一致の取りこぼしから救うためのものです。文章は作りません
- embedding では分けられない言い換えと否定(「体を動かしたい」「人と話すのが苦手」「立ち仕事は避けたい」「接客はしたくない」)は、
  求人の属性で絞ります。人と話す量 `talk_level` と体を使う量 `physical_level`(どちらも 1〜3)を、`max_talk_level`、
  `min_physical_level` などの引数で指定します。避けたいことは keywords に入れません
- 正社員の「在宅」「土日祝休み」「残業少なめ」は、`remote`、`weekends_holidays`、`max_overtime_hours` で絞ります。この項目は正社員の求人だけが持つので、指定するとアルバイト・パートの求人は出ません(`_match_filters`)
- 求人の情報に無い希望(「人間関係が良い」「宇宙飛行士になりたい」)は、全求人の類似度の最高値が中央値から抜けません(`SIM_PEAK`)。
  そのときは部分一致だけにします。当たらなければ 0 件で、`relax` が keywords を外す案を出します
- 希望年収の下限 `min_annual_salary` は、求人の年収の幅の中央値(月給は 12 か月分)と比べます。指定したときは給与の高さを並びに加味します

モデル、次元、求人の文面、選び方の値(`SIM_*`)は、正解つきの検索評価セット(`evals/search_eval_set.json`、43 本。うち 5 本は
無関係な問い合わせの負例)の上位 3 件の再現率で選びました(task 105 の 0.753 から task 111 で 0.869)。
`python -m evals.search_eval eval` が、記録した問い合わせのベクトル(`fixtures/search_query_vectors.json`)でオフラインで測ります
(2026-10-12 に API キー無しで 0.869 を確かめた)。

既知の限界:

- 属性の値(103 件)は、求人の文面から人が付けた判断です。職種の中の違い(深夜で客の少ないコンビニなど)は、文面に書いてあるときだけ反映しています
- `SIM_PEAK`(0.12)は、評価セットの無関係な問い合わせ(最大 0.113)と keywords で探す問い合わせ(最小 0.133)の間に置いた値で、余裕は小さいです
- API が使えないときの部分一致は、keywords の語がそのまま求人の文面か、働き方と休日の言葉(「在宅勤務」「土日祝休み」など)に
  含まれるときだけ当たります(「在宅で」は当たらない)

### 4.8 評価の 1 シナリオ(`evals.run.run_scenario`)

```mermaid
sequenceDiagram
    autonumber
    participant H as run_cases
    participant X as run_scenario
    participant R as LineRuntime(in_memory)
    participant M as 模擬ユーザー(llm.parse)
    participant C as checks、judge
    participant B as 予算台帳

    H->>B: budget.check(累計が $4 なら止める)
    H->>X: シナリオと回
    X->>X: prepare(事業者の状態を初期に戻し、種の希望、区分、履歴書を入れる)
    opt プッシュのシナリオ
        X->>X: push_trigger(許可されなければ失敗)
    end
    X->>R: handle(1 通目のイベント)
    loop max_turns まで
        alt upload_resume があり、操作が出たか upload_by_turn
            X->>X: upload_resume(事業者に保存)
            X->>R: handle(resume_upload)
        else 台本(script)がある
            X->>R: handle(message、台本の文)
        else
            X->>M: sim_reply(ペルソナと会話)
            X->>R: handle(message、模擬ユーザーの文)
        end
    end
    X->>C: conversation_checks。--judge なら judge
    X-->>H: 結果(指標、会話、ツールの記録)
    H->>B: budget.record(この回の費用)
```

- 費用は `evals/meter.py` の `Meter` が、このプロセスの SDK の呼び出し(エージェント、模擬ユーザー、ジャッジ)を数えたものです
- 結果は 1 回ごとに `evals/results/sim-<時刻>.json` と `.md` に上書きします。止めても、払った分の結果は残ります
- 窓口は既定で Web のトーク画面です。`--channel line --features …` で、毎ターンの `handle` に LINE の窓口と LIFF 画面で使えるものを渡します
  (エージェントのシステムプロンプトの「窓口」が変わる)。結果の `channel` と `features` は `recheck` が判定に使います
- 台帳と止める額は既定で PRD の `evals/budget.jsonl` と $4 です。PRD とは別の予算のカードは `--ledger` と `--limit-usd` で自分の台帳を使います
  (会話の改善 (2/3) は `evals/budget-task220.jsonl`)
- `--rejudge` は保存した会話を、ジャッジだけで判定し直します(`rejudge`)。`recheck` はコードの判定を保存した材料でやり直します

コードの判定(`evals/checks.py`)が見るものです。シナリオごとの狙いは [line-sim-scenarios.md](../design/line-sim-scenarios.md) にあります。

| 判定 | 中身 |
|---|---|
| 形式 | 1 ターン 1 問。選択肢は最大 4 つで、問いの選択肢は逃げ道の「今はいい」を含む(入口 D は「やめた」でもよい。正社員のハーネスのターンと、それを始めたターンは、選択肢をハーネスが出すので選択肢の決まりを当てない)。逃げ道だけの選択肢(`escape_only`)、「今はいい」のほかの「それ以外」「特にない」「思いつかない」、「文字で話す」は違反。吹き出しの字数。求人は最大 3 件で理由つき。求人カードを出したターンの吹き出しで、カードの理由を繰り返さない(`reason_echo_violations`。条件が希望に合うという言い方か、8 字以上の理由をそのまま書いた)。初回は質問で終える。最後の返信を選択肢なしで終えない(「もう送らないで」の直後は「承知しました」で終えてよい。問いで終える返信もよい)。値は雇用区分ごとの `FORMAT_RULES` で、そのターンの返信を書いたときの区分で判定する(`CONVERSATION_RULES` と同じ値: アルバイト・パートと未定は 1 問、80 字、3 ターン。正社員は 1 問、120 字、6 ターン) |
| 会話の進め方 | ツールが返していない求人を出さない。個人情報をトーク経由でツールに渡さない。「今はいい」「送らないで」の後に質問や求人を続けない。「求人を見せて」のターンで求人を探す。この会話で保存した項目を聞き直さない。断られていないのに wait を記録しない。エリアが分からないまま `recommend_jobs` を呼ばない(`area_violations`。分かっていたエリアを `area` に入れなかったのも違反。本人がエリアを問わない(在宅を外す言い方の「リモートは無理」は数えない)・在宅で探す・前にエリアつきで探した後に `relax_conditions` の案内か本人の言葉で広げた、は除く) |
| 再訪 | 希望ありは、1 通目で前の希望に触れ、以後その項目を聞き直さない。行動履歴のみは、1 通目で最近の行動に触れ、触れるのは会話を通して 1 回だけ。1 通目に求人カード、求人名、件数を並べず、職種も 1 つだけ |
| 挨拶の入口(`greeting_entry_violations`、結果の `greeting_offers`、`greeting_mentions`、`greeting_expected`) | 初回訪問・再訪とも、1 通目のボタンが、窓口で使える入口(`available_entries`。Web は 3 つ、LINE は `--features`)のうちシナリオの種(`seed_voice_draft`、`seed_resume`、`seed_arcade_draft`)でやり終えていないもの(`expected_entries`)とちょうど同じ(2026-10-26、jyoka/tasks#237。足りなければ、やり終えたものや使えないものを出したら違反)。本文で触れる入口(`greeting_mentions`)は 1 つまでで、ボタンの付かない入口には触れない。初回訪問は選択肢に「求人」と「相談」がある(`expect_menu`)。再訪は、シナリオの `expect_greeting_offer`(`resume_upload`、`voice_consult`、`arcade`、下書きの続き `blanks`)があればそれを文で勧める(期待の入口がその窓口で使えないか、やり終えていれば問わない)。ゲームの入口は `/liff/arcade…` のボタン(下書きの画面 `/liff/arcade/draft` は数えない)、下書きの続きは「空欄」を含む選択肢 |
| 挨拶の言い方と並び(`greeting_wording_violations`) | 初回訪問・再訪の 1 通目で、こちらから連絡した言い方(「ご連絡しました」「お声がけしました」。過去・完了の形と、連絡・声かけの進行の形「ご連絡しております」)をしない。問いがあれば最後の吹き出しを問いで終える。再訪は、行動履歴に言い切り(「見ていましたね」)で触れない。問いの文の中の「ご覧になっていたので、」「見ていらっしゃいましたね、」も言い切りに数える。前に話したこと(`seed_preferences`・`seed_track`)が無い人に「今回も」と言わない。入口を勧めたら、勧めの文を問いと同じ吹き出しに置かない。吹き出しの合計が `GREETING_TOTAL_MAX`(アルバイト・パートと未定は 90 字、正社員は 130 字)まで |
| プッシュ | 本番と同じく `push_trigger` を通してから始める |
| 事実性(`fact_violations`、指標 `fabrications`) | 返信の金額、日付、徒歩分数、件数、求人名が、この会話で事業者から来た情報(ツールの結果、プッシュの根拠の事実、事業者の Prompt)か本人の発言にあるか。数字は同じ単位の値とだけ照合する(徒歩の分数は `walk_min`、件数は `total` など。ID や日付の中の数字は根拠にしない)。事業者の Prompt の例文の日付は根拠にしない。その場で作った架空の求人名は文字列では見分けにくいので、求人名で捕まえるのは実在の求人の出し間違い。保存した希望が本人の発言に無いのも違反(本人が決めていない条件を記録しない) |
| 相談の長さ(`consult_length_violations`、どのシナリオでも。結果の `consult_questions`、指標 `consult_offer_at`) | 相談に入った(相談の合図の発言、playbook を読んだ、入口の 1 文)ターンから、求人を見るかを聞く(または探す)までの問いを数え、4 問目までに聞いたか。本人が切り上げたらやめる。「分からない」「特にない」(丁寧形の「分かりません」、くだけた形の「わかんない」も)が 2 回続いた後の返信が、条件の 1 問か求人を見るかの問いか。正社員のハーネスのターン(返信に `career` が付く)は、どちらにも数えない(問いの数はハーネスが決める) |
| 相談(`consult_mode` のシナリオ) | 初回の選択肢に「まず相談する」がある。相談の入口で playbook を読み、求人を出さずに 1 問から始める。本人が切り上げる前に相談を締めない。相談で聞いた項目を保存する。目的を確かめる前に求人を出さない(本人が自分から「求人を見せて」と言ったときを除く)。「求人を見せて」の後は、エリアが分からなければエリアの 1 問だけを聞いて次のターンで探してよい(ほかの条件も聞いたら違反)。本人の発言にも履歴書にも無い職種を選択肢に 2 つ以上並べない |
| 同じ問いと決まり文句(`echo_streak_violations`、`stock_phrase_violations`、`shared_sentences`、指標 `echo_acks`) | 受け止めの「〜ですね」の平叙文(`echo_acks`)を、続けて 2 つの返信で使わない(求人を見るかを聞く返信のまとめは数えない)。相談の入りと区分の切り替えを、決まり文句(「いくつか伺いながら一緒に整理します」、区分を切り替えたターンの、区分と「で考えますね」だけの文)のまま言わない。1 つの実行の中で、3 件以上の会話に出た同じ文は md の「複数の会話で同じ文」に出す(挨拶の T1、問い、短い文、Prompt が文言を決めている文は除く。違反には数えない)。やりたいこと(`REASK` の wants)は「どんな仕事をしてみたいですか」の語順と「取り組んでみたい」の言い換えも聞き直しに数え、本人のことは前の値に言い足して保存し直したターンでも、前に保存していれば白紙の問いを聞き直しに数える |
| playbook(`playbook_violations`、`dont_know_violations`) | 区分が変わったターンで新しい区分の playbook を読み直したか。「分からない」の直後の返信で、選択肢か候補を示す文に職種を 2 つ以上並べていないか |
| 雇用区分(`track_expectations`、指標 `track_ok`) | シナリオの `expect_tracks`(期待する区分と、期限のターン `turn` か期限を決める本人の発言 `on_said`)と、実際に区分が変わった `set_search_track` を突き合わせる。ok、missing、wrong_track、late、unexpected を分ける。模擬ユーザーが期待の発言をしなかった回(no_trigger)はエージェントの判定に数えない。区分つきの再訪(`expect_track_in_greeting`)は、挨拶の 1 問に記録された区分を入れ、区分を聞き直さない |
| アップロード | `upload_resume` のシナリオは、エージェントが履歴書の操作を出したら(出なければ `upload_by_turn` のターンで)アップロードする。1 通目(挨拶)の入口の案内では上げない(ペルソナは挨拶の選択肢を選ばずに書き始める)。その後は質問 1 つで、画面の確認をくり返さず、履歴書だけで区分を切り替えない。履歴書と音声の提案(`actions`)が出たターンも記録する(`action_offers`) |

指標です。

- KPI: 期限までに会話の段階に入った割合(指標名は前の結果と比べるため `branch_within_3` のまま。相談のシナリオは規則を緩めているので測らない。探す前にエリアを聞く 1 問は期限に数えない)、
  会話の段階の結果を記録した割合、期待どおりの出口の割合(相談から始まるペルソナは、シナリオの `expect_offer_by` のターンまでに
  求人を見るかを聞いた、または探した割合。`jobs_offer_turn`)。相談で求人を見るかを聞いたのが何問目か(`consult_offer_at`。決まりは 4 以下)
- 費用と効率(エージェントの呼び出しだけ): `cost_usd`、`llm_calls`、`cache_hit_rate`(入力のうちプロンプトキャッシュから読めた割合。
  読めた分は 0.1 倍の料金)
- LLM ジャッジ(`--judge` のときだけ): 相談の深さの 4 項目(`depth_purpose` 目的を聞いたか、`depth_dig` 目的かやりたいことを 1 回以上
  掘り下げたか、`depth_options` 選択肢が本人の履歴書と発言から作られているか(雇用区分の問いと、0 件の後の条件の緩め方の選択肢は対象にしない)、`depth_reasons` 提案理由が本人の話とつながっているか)を、
  満たした、満たさない、該当なしと、会話ログから引用した根拠の発言で出します。引用が会話ログに本当にあるか(`quoted`)はコードで確かめます。
  ほかにトーン(`tone`)と設計の狙いとの一致(`design_fit`、1〜5)です
- 深さの 4 項目は、相談とペルソナのシナリオ(`measure_depth`)でだけ数えます。ほかは None です
- 目的を聞いたかの「満たした」は、根拠がアシスタントの発言で、本人の発言の直後にあり、その発言と内容語(漢字、カタカナ、
  またはひらがな混じりの語幹の 2 文字)を 1 つ以上共有するときだけ数えます(`purpose_evidence`)。区分の切り替えの一言の語
  (区分、仕事、考え)は内容語に数えません。目的かどうかの中身はジャッジが見て、この判定は根拠が無関係な発言でないかだけを見ます
- ジャッジの点は 1 回ごとに揺れるので、1 つの会話を `--judge-samples` 回(既定 2)判定してまとめます。tone と design_fit は平均、
  深さはどの回も満たしたときだけ満たしたとします。判定の方法を変えたら、基準も `--rejudge` してから比べます

回し方の決まりです。

- 既定は各シナリオ 1 回です。変更の前後を比べるときは `--repeat 2` などで繰り返します。1 回だけだと、ばらつきと区別がつきません
- `--only T-side-job,B-exit` でシナリオを絞ります。知らない ID は費用を使う前にエラーです
- 実行エラーになった回は失敗に数えず、件数を別に出します
- 比べるときは `evalkit/aggregate.py diff` を使い、差がノイズ幅(95%)を超えた指標だけを改善か悪化とします。2 回ずつでは、ばらつきの判断は弱いです
- 結果の `detail` には、ターンごとの生の返信(`turn_log`。事業者のツールの args と result を含む)、本人の発言、アップロードを残します。
  `evals/checks.py` を直したあとは `evals.run.recheck(detail)` で、実 API を使わずにコードの判定をやり直せます
- `--rejudge 結果.json` は、結果を `evals/results/<元の名前>-rejudge-<日時>.{json,md}` に別に書き、md に元の判定との差
  (深さの 4 項目と design_fit)を出します。費用はジャッジの分だけ予算台帳に載り、$4 の停止も同じです

予算台帳(PRD の実 API の予算 $5):

- 予算台帳は、別の worktree のタスクへ累計を引き継ぐため git に入れます。`.gitattributes` で `merge=union` にしてあるので、
  別のブランチで足した行はマージで両方残ります
- シナリオを始める前に累計が $4 に達していたら止まります(終了コード 2)。続けるかは人が決めます。累計と実行ごとの内訳は `python -m evals.budget` で見ます
- 事業者の子プロセスが呼ぶ embedding は計測の外です(1 回 1k トークン未満で、1 円にも届かない)
- Ctrl-C で止めても、その回に払った分は台帳に載り(`interrupted: true`)、結果の json に `stopped: "interrupted"` を書きます。
  `probe.py` は止めた回も `{"id": ..., "interrupted": true}` で `results` に残し、md に「中断」と出します(台帳と結果の回数がそろう)。
  SIGKILL(`kill -9`)とプロセスの異常終了は防げません。そのときは払った分(OpenAI の使用量の画面などで確かめる)を
  `{"at": "...", "run": "sim-...", "cost_usd": 0.05, "note": "kill したので手で足した"}` の形で手で 1 行足します

基準(`evals/baseline/`):

- 2026-09-29 の計測です。全 15 シナリオ × 2 回の予定が途中で止まり、26 回、$1.2628 でした。2 回目の T-side-job、T-student-first、
  T-blank-parent、T-switch-to-fulltime の 4 本が欠けています
- この結果は `detail` を保存し始める前のもので、`recheck` で判定し直せません
- 2026-09-30 にジャッジの指示を直したあと(「考えます」のあとの 1 問、自分から話した目的)、基準の会話を判定し直した結果も入っています
- 完了時の計測(H、2026-10-04)は `sim-20261004-113109.*` です。全 15 シナリオ × 2 回の予定が 1 周目の 15 回で止まり、$1.0948 でした。
  `probe.py` の結果 `probe-20261004-*.*` も入っています
- 2026-10-25 の LINE の窓口の計測(`sim-20261025-*.*`)も入っています。`sim-20261025-230120` は全 16 シナリオの見直し(jyoka/tasks#221)、
  `sim-20261025-234138`・`-234745`・`-234919` は、お礼つきの「考えます」で締める決まりにした後の 7 シナリオです
  ([シナリオごとの会話設計](../design/line-sim-scenarios.md)の 16 章)

### 4.9 相談の進め方(チャット)

エージェントの相談は、別のエージェントやグラフではありません。事業者の Prompt(`job_assistant.md` の「相談」)の入口と、
雇用区分ごとの playbook(`provider_mcp/playbooks/`、ADR-0001)で動きます。playbook は `get_counseling_playbook(track, channel)` で配ります。
音声アドバイザーの決まりは 4.5 です。

- 入口は、初回の挨拶の選択肢「まず相談する」と、本人が迷いや相談したいことを話したとき(「何から始めれば」「自分に合うのが分からない」)だけです。
  条件だけを言ったときは相談に入りません。本人が自分の状況や事情を話して探し始めたときも相談に入らず、掘り下げずに足りない条件
  (エリアと、アルバイト・パートなら時間帯・曜日)だけを聞いて探します。条件は 1 問に 1 つで選択肢を付け、2 問までです。区分の確かめ(「正社員の仕事と、空いた時間のアルバイト、どちらを考えていますか?」)も条件の問いに数えます(評価は `situation_start_violations`。
  [設計メモの 18 章](../design/line-sim-scenarios.md))
- 入ったターンで今の区分の playbook を読みます。区分が変わったターン(切り替え、取り消し)では、新しい区分で読み直します
- playbook には「明らかにすること」と「掘り下げ方」だけを書き、次に何を聞くか(順番)は決めません

| playbook | 中身 |
|---|---|
| `fulltime_chat.md`(正社員) | 目的と転職の理由、強み(履歴書と会話から本人の言葉で)、やりたいことと避けたいこと、条件(年収、勤務地、働き方、時期)、不安。条件に `time_band` は使わない。経歴の答えは `experience` に保存する |
| `parttime_chat.md`(アルバイト・パート) | 目的、生活の制約(時間帯・曜日・エリア)、興味・得意、経験、不安 |
| `parttime_chat_harness.md`(アルバイト・パート、`BAITO_HARNESS_VERSION` が `v4` か `v5` のときだけ) | 相談は事業者のハーネスが進める(下の「アルバイト・パートの相談(ハーネス)」)。playbook は、同じターンに `start_baito_consultation` を呼ぶことと、保存先・提案の決まりだけ |
| `fulltime_chat_harness.md`(正社員、`CAREER_HARNESS_VERSION` が `c1` か `c2` のときだけ) | 相談は事業者のハーネスが進める(下の「正社員の相談(ハーネス)」)。playbook は、同じターンに `start_career_consultation` を呼ぶことと、保存先・提案の決まりだけ |
| `undecided_chat.md`(未定) | まず区分を 1 問で確かめる(雇用区分の合図の決まり) |
| `common_chat.md`(区分に共通) | 相談の問いは 4 問まで: 相談に入ってから 4 問目までに、求人を見るかを聞く(区分を確かめる問い、経歴の問い、求人を見るかの問いも数える。本人が続けたいと言えば続ける)。掘り下げは 1 項目に 1 回まで。「分からない」「特にない」が 2 回続いたら、掘り下げをやめて条件の 1 問へ。条件(エリア、職種、時間帯、日数、年収など)は 1 問に 1 つで、必ず選択肢を付ける(下の「条件の問いの選択肢」)。選択肢は履歴書と本人の発言から作り、一般論の例を使わない。「分からない」には職種を並べない。前は「目的とやりたいことを最低 1 回ずつ掘り下げ、目安は 5、6 問」で、jyoka/tasks#221 の評価で相談の 5 件が 8 ターンまでに求人に届かなかった([設計メモの 18 章](../design/line-sim-scenarios.md)) |

- playbook と事業者の Prompt の例文は、評価のペルソナの発言と経歴に重ならない例にします(`tests/test_playbook.py` が確かめる)
- 会話の決まり(`CONVERSATION_RULES`)は、アルバイト・パートと未定が v1 のまま(吹き出し 80 字、本人の 3 回目の返信までに会話の段階に入る)です。
  正社員は経歴や本人の言葉を受け止めてから聞くので、吹き出し 120 字、6 回目の返信までに緩めます。相談の途中は、どの区分もこの期限を当てません
- 話した内容は `save_user_preferences` で本人の言葉のまま保存し、そのまま求人の提案の条件にします。言い直しは要りません
- 「今はいい」なら提案なしで終えます。途中で「求人を見せて」と言えば、その時点までの内容ですぐ提案に切り替えます。
  エリアだけは最低限の条件なので、まだ分からなければエリアの 1 問だけを聞いてから探します。分かっている経験とやりたいことは `keywords` に入れます

#### アルバイト・パートの相談(ハーネス)

機能フラグ `BAITO_HARNESS_VERSION` が `v4` か `v5`(会話の層に載せ替えた版。[設計メモ](../design/conversation-layer.md) §4.13)のとき、アルバイト・パートのチャットの相談は、何を聞くか・いつフェーズを切り替えるか・
いつ終えるかを事業者のハーネス(`provider_mcp/baito/`)が決めます([ADR-0009](../adr/0009-baito-consultation-harness.md)、
[PRD v4.1](../prd/baito_harness/PRD_baito_agent_v4.md))。モデルは抽出と言い方だけです。フラグが無ければ(本番の既定)、
上の `parttime_chat.md` で相談します。

| 部品 | 中身 |
|---|---|
| `provider_mcp/baito/harness.py` | PRD の参照実装 `harness_v4.py` を移したもの(付録C の名前をすべて持つ)。3 段の `turn()`、条件表、統合、確信度、未成年・中学生の決まり、出題、フェーズ、review のカード、結果。PRD の前に置いた入口のカードと職種の結果(`quick_pick`・`quick_result`、task 265)と、「近くで探す」の 3 問と求人(`near_*`、task 266)。移したときに直したところはファイルの先頭に書いてある |
| `provider_mcp/baito/bank_v4.json`、`catalog_v4.json` | 質問バンク 49 問(付録A)と職種カタログ 24 件(付録B)。PRD の `bank_v4.py`・`catalog_v4.py` の原文のまま。バンクの末尾に、区分の確認の質問 `q_held_segment`(task 257、ADR-0009)を 1 問足した |
| `provider_mcp/prompts/baito/` | プロンプト 4 種(main・extract・review・result)。PRD の原文のまま。`render_prompt` が `{{変数}}` を埋める |
| `provider_mcp/baito/session.py` | 相談を事業者の状態(1 人の dict の `baito`)に保存して 1 ターンずつ進める。モデルの出力を受け取りながら `turn()` をやり直す(`ReplayLLM`)。「近くで探す」の求人を事業者の `recommend`・`relax` で探す(`near_search`)。結果で `stated_preferences` に保存する |
| `provider_mcp/baito/quick_start.py` | 1 タップで始める相談([設計メモ baito-quick-start.md](../design/baito-quick-start.md))の決まった表。時間帯のボタン(朝・昼・夕方・夜・深夜)→ ハーネスの `time_slots` → 検索の `time_band` の対応 `TIME_BUTTONS`(メモの 6.2)。未成年には夜と深夜のボタンを出さない(`time_buttons`)。ボタンをハーネスの `time_slots` の値にする(`time_slot`、複数は `time_slots`)。ボタンの言葉は `search_time_band`(複数は `search_time_bands`)で直してから `recommend` に渡す(そのままだと「朝」「昼」は 0 件)。時間帯を複数選ぶときのボタン [どれでもOK] [これで探す] [選び直す](`ANY_BUTTON`・`DONE_BUTTON`・`RESET_BUTTON`。task 287) |
| `provider_mcp/baito/progress.py` | プロフィールの進み具合 `progress`(何を数えるか、どのターンにプロフィールカードを付けるか)。`turn()` の前後の状態から作る。ハーネスの本体は変えない |
| `line_runtime/progress_ui.py` | `progress` から帯・プロフィールカード・完成を 0〜1 つ選び、Flex と文の形を作る(正社員の UI もこれを使う) |
| `line_runtime/baito_cards.py` | 入口のカードと職種の結果(ハーネスの `card`)を、Flex と文の形にする。職種もタグも選ばない |
| `line_runtime/baito_chat.py` | 段ごとのモデルの出力の形(抽出 `ExtractOut`、生成 `ReplyOut`、結果 `ResultOut`)と、モデルを呼ぶところ(`default_llm`。正社員も出力の形を渡して使う) |
| `evals/baito_sim.py` | PRD の単体チェック 131 件と 20 ペルソナを移植版で回し(参照資料の写しの中で)、§11-5 の基準値に照らす。`--real` は P3 の実モデルの測定 |
| `docs/prd/baito_harness/aica_port.py` | PRD の検査(`BAITO_HARNESS=aica_port`)から移植版を読むための入口 |

1 ターンの流れ(`LineRuntime._turn`。相談の間はトークの AI を呼びません):

1. 本人の発言(`message`)が来たら、まず `baito_turn` を呼ぶ。相談をしていなければ `active=False` で、ふだんのトークの AI のターンになる。
   新しい会話と会話の外のイベント(挨拶、プッシュ、アップロード)では `end_baito_consultation` で途中の相談を閉じる。
   音声相談に本人が入ったとき(`/api/voice/session` の joined)と、音声相談とゲームの結果をトークに足す前も、Web サーバーが
   `LineRuntime.end_consultations` で閉じる(結果の返信の選択肢を、前の問いの答えとしてハーネスに渡さないため。task 364)
2. 事業者は保存した状態からハーネスの `turn()` を回す。選択肢そのものならモデルを呼ばずに choice_effects を当てる。モデルが要るところ
   (文の抽出、言い方、結果)まで来ると `status=llm` とシステムプロンプトを返す(状態は保存しない)
3. ランタイムがモデルを呼び(抽出は本人の今の発言だけ、言い方は直前のやりとりも渡す)、それまでの出力を全部 `llm_outputs` に入れて
   `baito_turn` を呼び直す。呼び出しが失敗したら失敗の印を渡す(ハーネスが 1 回だけやり直し、だめなら質問の原文)。
   1 ターンにモデルは最大 4 回(抽出 2 回 + 生成 2 回)
4. 最後まで進むと、事業者が状態を保存し、返事の文(注意文はハーネスが前に付ける)と選択肢(未成年に深夜を出さない、バンクの原文)と
   `progress` を返す。ランタイムは `progress_ui.build` で部品を 0〜1 つ選び、本人の発言と返信を、トークの AI の会話に続けて保存する
   (返信の行には `baito` が付き、部品は返信の行の `additional_kwargs` の `progress` に置く。`render` が返信の `progress` にする)
5. 「今はいい」「やめる」、review の前の「求人を見せて」「正社員で」、始めた後の区分の取り消し・切り替え、新しい会話で相談を閉じ、
   本人が答えた条件(high)とルールの NG を保存してトークの AI に戻る(避けたいことは前の値に足す)
6. 結果に着いたら同じく保存して閉じる。中学生以下で止めた結果だけは閉じず、その後の発言もハーネスが受ける(年齢の訂正で続ける)

1 タップで始める([設計メモ baito-quick-start.md](../design/baito-quick-start.md) §3〜§5・§9。task 265。「近くで探す」の 3 問と求人は下の表):

| 決まり | 中身 | どこで |
|---|---|---|
| 始まり | 新しい相談(`session.start`)は `new_state(quick=True)` で、フェーズ `quick_pick`(入口のカード)から始める。印 `quick_start` を `flags` に置き、「最初から」も入口に戻す。入口の前に始めた相談(今の State)は、今の質問から今の流れのまま続ける。`new_state()` の既定は今のまま icebreak から(PRD の検査) | `harness.new_state`、`session.start` |
| 入口 | 「いちばん自分っぽいのは？」と絵 4 枚(しゃべるの好き・動いてたい・ひとりで黙々・座ってじっくり)と「どれもピンと来ない」。答えは確信度 low・`from` は `choice:quick_pick`(`DIRECT` に入れない)。値はメモ §4 の表(`QUICK_PICKS`)。選び直したら前の答えを外す | `harness._quick_entry`、`_quick_turn` |
| 職種の結果 | `eligible_jobs` の上から 3 つ(年齢はまだ無いので未成年として扱い、`job_safe` を通ったものだけ)。「どれもピンと来ない」は、`remote` か `spot` の職種から未成年の決まりと NG で外した残りをカタログの順に 3 つ(見出し「ちょっとだけ」)。`physical` が `standing_ok` なら、立ち仕事 +1・にぎやか +0.5 | `harness.quick_jobs`、`eligible_jobs` |
| タグ | カタログの値から 1 つ。在宅 > 1日だけOK > 人と話さない > 接客少なめ > 静か > にぎやか > 朝もOK の順で最初に当たるもの。無ければ付けない | `harness.job_tag`、`JOB_TAGS` |
| モデル | 入口と職種の結果では抽出を呼ばない(ボタンの文字だけを読む。ほかの文には「下のボタンから選んでね！」とカードを出し直す)。職種の結果の吹き出しだけ、言い方のモデルがひとことリアクションを前に付ける(main のプロンプト。`QUICK_RESULT_TEXT` か `LIGHT_TEXT` が入っていなければ原文) | `harness._quick_turn`、`validate_reply` |
| ターン | 入口と職種の結果のターンは数えない(15 ターンは PRD の流れの分)。`progress` は出さない | `harness._quick_turn`、`progress.update` |
| ボタン | 職種の結果に [近くで探す](「近くで探す」の 3 問に入る。下の表)と [ほかのタイプも見る](入口のカードに戻す。モデルを呼ばない) | `harness._quick_turn` |
| ランタイム | ハーネスの `view` の `quick` を、`baito_turn` が `card` で返し(始めたターンは `start` の `question.card`)、`_harness_turn` が返信の行の `additional_kwargs` の `baito_card` に置く。`render` が返信の `baito_card`(カードと文の形 `text`)にする | `session.turn`、`runtime._harness_turn`、`render` |
| LINE | 吹き出しの後ろに Flex を 1 つ(bubble は `mega`、暗い色 `#1c1430`、字はふつう)。入口は絵のマス 4 つと下のボタン、職種の結果は絵と見出し、職種とタグ、2 つのボタン。押すと、その文字を本人の発言として送る(message アクション)。絵は `{公開 URL}/static/baito/{名前}.png`(64×64 をそのまま)。公開 URL が https でなければ絵を出さない。ボタンはカードの中にあるので、クイックリプライは付けない | `baito_cards.flex`、`line_channel.to_messages` |
| Web のトーク | Flex を描かず、文の形を吹き出し 1 つにする(入口は問いと一言、職種の結果は「【見出し】」と「・職種：タグ」の行)。ボタンはクイックリプライのまま | `baito_cards.text`、`talk-core.js` の `renderReply` |

「近くで探す」と本物の求人(設計メモ §6・§7。task 266):

| 決まり | 中身 | どこで |
|---|---|---|
| 3 問 | [近くで探す] の後に、年齢(`near_age`。「3つだけ！年齢は？」中学生以下 / 15〜17歳 / 18歳以上 / ひみつ)、エリア(`near_area`。東京 / 神奈川 / 埼玉 / どこでも)、時間帯(`near_time`。§6.2 のボタンと [どれでもOK])を 1 つずつ聞く。言い方のモデルは、問いの前のひとことリアクションだけ(問いの原文が入っていなければ原文。職種の名前を口にしたら原文) | `harness._near_next`、`near_choices`、`validate_reply` |
| 答え | ボタンだけを読み(抽出のモデルは呼ばない)、確信度 high で入れる(`from` は `choice:near_*`)。年齢は、打った答えも task 258 の `typed_age` で読む。読めない答えは「下のボタンから選んでね！」で聞き直す(「中学」の語には印 `age_jhs` を付け、その後の「ひみつ」は中学生以下として止める)。エリア・時間帯の問いと求人の後でも、年齢に触れた発言(はっきりした年齢、「中学」、「実は16歳です」「高2」「未成年」。`says_age`)は年齢の答えとして読み直す(「14歳です」は止める。読めない言い方は前の答えを外して年齢を聞き直し、その間は未成年として扱う。読み直した後は、まだの問いに戻る)。答えは `state.near`(pick・age・area・time・drop)にも置く | `harness._near_turn` |
| 未成年 | 年齢の「中学生以下」はそこで止める(今の流れの結果と同じ文。モデルは呼ばない)。「ひみつ」は未成年として進む。未成年と年齢が分からない人には「夜」「深夜」のボタンを出さない(`quick_start.time_buttons`)。打っても選択肢に無いので読まない | `harness._near_turn`、`near_choices` |
| 時間帯の複数選択 | 押すたびに足し(`near` の `time_pick`。選んだものはボタンから消し、[これで探す] を先頭、[選び直す] を最後に出す。モデルは呼ばない)、[これで探す] で決める。[どれでもOK] と、出しているボタンを全部押したときは、すぐ決める。打った答えは、ボタンの言葉と「全部」「だけ」・つなぎの言葉だけなら読み(「朝〜夕方」のような範囲は読まずに聞き直す)、2 つ以上か「全部」「だけ」ならそのまま決める(「だけ」は前に押したものと入れ替える。`read_times`)。決めた答えは `time_slots`(high)と `near` の `time`(ボタンの list。前の相談の 1 つの文字も `near_times` が読む)。task 287 | `harness._near_time_turn`、`read_times`、`near_times` |
| 検索の条件 | エリア(`AREA_GROUPS` の広い言い方。どこでもは絞らない)、時間帯(§6.2 の表で直した `time_band` の list。`recommend` は、どれか 1 つに合う求人を出す)、入口の絵の talk・physical の値(§4 の表。`QUICK_SEARCH`)、`minor`(`minor_mode`。年齢が分からなければ true。必ず付ける)。区分はアルバイト・パート | `harness.near_search`、`session.near_search` |
| 検索 | ハーネスは探さない。`turn()` の `search`(session が渡す)が事業者の `recommend` を呼び、0 件なら `relax` の options の先頭(いちばん件数が増える条件。`minor` は外す候補にならない)も返す。中学生以下で止めた印(`baito_block`)があれば探さない | `harness._near_jobs`、`session.near_search` |
| 吹き出し | 「昼・東京で、座ってできる仕事は 5 件！」「昼・夕方・東京で、〜」のように、効いた条件と件数(時間帯を全部選んだときは時間帯を言わない)(検索の結果の `total` のまま)。0 件なら「〜は見つからなかった…」と「時間帯を外すと 4 件あるよ！」、ボタン「時間帯を外して探す」(押すとその条件を外して探し直す。外した条件は `drop` に残し、その問いを聞き直して答え直したら `drop` から戻す。`harness._undrop`)。外す案も無ければ、選び直しを勧める | `harness.near_text` |
| ボタン | [もっと絞る] は icebreak(今の流れ)に入る。年齢・時間帯は high で入っているので聞かない(エリアはハーネスの項目に無い)。[ちがう] は入口のカードに戻す(絵の答えは外し、3 問の答えは残す。選び直した後の [近くで探す] は、聞き直さずに求人を出す) | `harness._near_turn`、`_clear_quick` |
| ターンと帯 | 3 問と求人のターンは数えない。`progress` は出さない。入口から始めた相談(`quick_start`)は、[もっと絞る] で icebreak に入ったターンから帯とプロフィールカードを出す | `progress.update` |
| ランタイム | `baito_turn` が求人を `jobs`(事業者の求人カード)で返し、`_harness_turn` が返信の行の `additional_kwargs` の `baito_jobs` に置く。`render` がそれを返信の `cards`(LINE は `_cards_message` のカルーセル、Web のトークは求人カード)にする。後のターンでトークの AI が同じ求人を指せるよう、`render` の求人の出どころにも入れる | `session.turn`、`runtime._harness_turn`、`render` |
| 求人の後の発言 | ボタンでない発言(カルーセルの「詳しく見る」「保存」も)は、相談を閉じて(答えた条件とエリアを保存して)トークの AI に渡す。ただし、年齢に触れた発言(はっきりした年齢、「中学」、「16歳」を含む文、「高2」「未成年」。カルーセルの文の「」の中の求人名は見ない。`says_age`)はハーネスが読み直し(未成年なら夜・深夜の答えを聞き直して探し直す。中学生以下は止める)、闇バイトの言葉と、窓口の案内の後の「続ける」もハーネスが受ける | `session._exits`、`harness._near_turn`、`result_preferences` |
| 検索の失敗 | 検索が例外を出したら、時間帯の問いに戻し続けず、謝りの文(`NEAR_FAILED_TEXT`)と [もっと絞る] [ちがう] を出す(ログ `near_search_failed`) | `harness._near_jobs` |

画面の写真は `docs/images/baito-quick-start/card-*.png` と `near-*.png`(`python -m scripts.baito_quick_preview` が作る。LINE の Flex を
まねた HTML を撮ったもので、実機の LINE の写真ではない)にあります。

プロフィールが育つのを見せる UI([設計メモ hearing-progress-ui.md](../design/hearing-progress-ui.md)。task 259):

| 決まり | 中身 | どこで |
|---|---|---|
| 数えるもの | 全体は今の区分の表(区分が `unknown` なら `COMMON`)の HARD と MID。埋まったのは、そのうち一度でも値が入ったもの(「こだわりなし」も)。後で値が消えても(結果の前に矛盾を「未定」にした、ルールで深夜を外した)埋まったまま。区分が変わったときだけ新しい表で数え直す(新しい表に無い項目は数えない)。覚えることは `baito.progress`(`seen`、`card`、`restarts`) | `progress.update` |
| 出し始め | 返事が hard_filter 以降の質問のターンから。icebreak の間、中学生以下で止めたターン、希死念慮の言葉に窓口を案内したターンは `progress=None` | `progress.update` |
| 部品(1 ターンに 0〜1 つ) | 完成(結果のターン)> プロフィールカード(`milestone`: icebreak か hard_filter から scenario_game・reverse_pick・fill_gaps に移った最初のターン。1 回の相談で 1 回。「結果を見せて」で review に直接移ったときは付けない)> 帯(このターンに埋まった項目があるとき)。review のターンには付けない | `progress.update`、`progress_ui.choose` |
| 値 | 表示名だけで分からない項目(接客、学校の許可など)と「こだわりなし」は項目名を前に付ける。確信度が low の値(場面の二択、逆選択、別の質問への文の答え)に「?」。最初の質問のボタンは本人の答えなので付けない。一度埋まって消えた項目は「未定」。NG は本人の NG と、ルールの NG に「（ルール）」 | `progress.short_value`、`progress.groups`、`progress_ui._value` |
| 字数 | 帯は「＋ 表示名: 値」20 字(超えたら値を切って「…」)と「ほか N」で 24 字まで。プロフィールカードは Flex の中の字が 80 字、完成は 160 字まで(おすすめの仕事は 1 つ 24 字)。収まらなければ「まだ」の項目を減らして「ほか N」、それでも超えるなら長い行の値から切る。altText は 400 字まで | `progress_ui.band_line`、`profile_rows` |
| 完成 | 1 つの bubble に、プロフィールとおすすめの仕事(`catalog_v4.json` の職種名と理由)。結果の吹き出し(`compose_result_text`)は今のまま出す | `progress_ui.complete_flex` |
| 設定 | `AICA_PROGRESS_UI`: `flex`(既定)/ `text`(Flex を切って文で出す)/ `no_band`(帯だけ切る)。知らない値は `flex` | `progress_ui.mode` |
| 文の形 | 帯は吹き出しの最後の 1 行「（6/11 ＋年齢）」、プロフィールカードと完成は「【あなたのプロフィール 6/11】」と行ごとのグループ。Web のトーク(`talk-core.js` の `renderReply`)は Flex を描かず、いつもこの文を最後の吹き出しに足す。LINE は Flex を切った形のときだけ | `progress_ui.band_text`、`card_text` |
| 評価の本人役 | Flex の中の字を文にする(`flex_text`)。字数は `flex_chars` | `progress_ui` |

帯の `size`(`BAND_SIZE`。今は `micro`)とバーの色(`BAR_COLOR`)は、実機の LINE で見て利用者が決めます(設計メモ §7)。
見比べる写真は `docs/images/progress-ui/`(`python -m scripts.progress_ui_preview` が作る。LINE の Flex をまねた HTML を撮ったもので、
実機の LINE の写真ではない)にあります。

#### 正社員の相談(ハーネス)

機能フラグ `CAREER_HARNESS_VERSION` が `c1` か `c2`(下の「会話の層」)のとき、正社員のチャットの相談も、何を聞くか・いつフェーズを切り替えるか・いつ終えるかを
事業者のハーネス(`provider_mcp/career/`)が決めます([ADR-0010](../adr/0010-fulltime-hearing-harness.md)、
[設計メモ](../design/fulltime-hearing.md))。モデルは抽出と言い方だけです。フラグが無ければ(本番の既定)、上の `fulltime_chat.md` で相談します。
形 B、C、D の切り替えは `CAREER_HARNESS_FORM`(既定は C)です。D は C に LINE の Flex を足した形です(task 246。下の「形 D の UI」)。

| 部品 | 中身 |
|---|---|
| `provider_mcp/career/harness.py`、`bank.json` | 3 段の `turn()`、職歴カード、時間の予算、フェーズ、まとめのカード(task 245)。前の相談で保存した欄を入れる `apply_saved`(task 255) |
| `provider_mcp/prompts/career/` | 抽出(`prompt_extract_ja.txt`)と言い方(`prompt_say_ja.txt`)。まとめと結果はハーネスの決まった文で、モデルを呼ばない |
| `provider_mcp/career/session.py` | 相談を事業者の状態(1 人の dict の `career`)に保存して 1 ターンずつ進める(`ReplayLLM` はアルバイト・パートのものを使う)。終わりに保存する |
| `provider_mcp/career/draft.py` | result に着いたときに、職歴カードから職務経歴書の下書きを作る(`build`、`create`。LLM を呼ばない。task 247)。下の「下書き」 |
| `provider_mcp/career/store.py` | 保存先。条件を `stated_preferences` の項目に写す(`preferences_of`)、segment と職歴カードと segment だけの欄を `career_profile` に入れる(`save`)、次の相談に入れる(`prefill`)、プロフィールの形(`view`)、要約の形(`summary`。職歴カードは番号 `n` を持つ)、トークで言い直した欄を直す(`update`。事業者のツール `update_career_card`。保存している欄だけ) |
| `line_runtime/career_chat.py` | 段ごとのモデルの出力の形(抽出 `ExtractOut`、言い方 `ReplyOut`、c2 の読む段 `ReadOut`)。モデルを呼ぶところは `baito_chat.default_llm` を使う |
| `provider_mcp/career/ui.py` | 形 D で、そのターンに付ける部品(`ui`)と、その字を読む時間(task 246)。`session` が `turn()` の前後から呼ぶ |
| `line_runtime/career_ui.py` | `ui` を LINE の Flex と文の形にする(task 246) |
| `evals/career_sim.py` | モックの本人役 6 人 × 形 B、C、D の回帰(`python -m evals.career_sim`。`--version c2` で会話の層の版) |
| `evals/career_choices.py` | 答えの候補・スキップと中断・「他の候補」・あいまいな問い・聞き返しの評価シナリオと、PdM の規模の聞き返しの回帰(`python -m evals.career_choices`。task 315。`--version c2` で会話の層の版) |
| `evals/fulltime_hearing/` | 短気な本人役の実 API の評価(設計メモ §6)。形 A は LINE 側のランタイム、形 B〜D は `forms.FormHarness` がハーネスをトークと同じモデルの呼び方でつなぐ(task 248)。いくつかの実行の結果を 1 つの報告にまとめるのは `report.py` |

1 ターンの流れは、アルバイト・パートの 1〜4 と同じです(`career_turn`、`end_career_consultation`。返信の行には `career` が付く)。違うところ:

- 最初の返信の吹き出しも、ハーネスのもの(`render` が `start_career_consultation` の `question.bubbles` に置き換える)。読む字を時間の予算に数えているため
- 問いのボタンは、答えの候補(質問バンクの `pages` の今のページ)、「他の候補」、「スキップ」(職歴カードは「覚えていない」も)。終える操作は
  ボタンにせず、「中断」と送る(`harness.END_WORDS`)。「他の候補」は次のページを出し(`harness._more`。数えない)、出し尽くしたら最初の
  ページに戻して文で送るよう案内する。この問いで前に見せた候補と同じ文はボタンとして受ける(`match_button`)。聞き返し(抽出の intent=clarify)
  には、問いの説明(`explain`)とそれに合う候補を出し(`harness._clarify`。数えない)、同じ問いの 3 回目で次へ進む(設計メモ §5.3。task 315)
- まとめのカードに出すのは、埋まった欄と、空いている HARD(「未定」)だけ。聞かなかった MID・LOW と職歴カードの欄は出さない(task 248。`harness.card_rows`)
- まとめのカードは、形 B と C では 80 字までの吹き出しに分けて送るので、1 回の返信が吹き出し 2 つ以上になる(5 つまで。`line_channel.to_messages` が束ねる)。
  形 D は吹き出し 1 つと Flex 1 つ
- 本人の発言は、先にアルバイト・パートの `baito_turn`、次に `career_turn` に渡す。進めている相談は多くても 1 つ
- `progress` は返さない。形 B と C の進み具合は、ハーネスが返信の吹き出しに入れる。形 D は `ui` を返す(下の「形 D の UI」)

形 D の UI(task 246。[設計メモ](../design/fulltime-hearing.md) §5.2、[hearing-progress-ui.md](../design/hearing-progress-ui.md)):

| 決まり | 中身 | 実装 |
|---|---|---|
| どれを付けるか | 1 ターンに 0〜1 つ。完成 > まとめ > プロフィールカード > 職歴カード > 帯(hearing-progress-ui.md §3.4)。最初の返信は「始める」の 1 枚。アルバイトと違い、選ぶのは事業者の側(本人の推定時間に Flex の字を数えるため)。LINE 側は描くだけ | `career.ui.update`、`start_payload` |
| 数えるもの | 全体は今の segment の条件の HARD と MID と、職歴カードの欄 6 つ。埋まったのは、そのうち一度でも値が入ったもの(パス、「覚えていない」、「こだわりなし」も)。segment が変わったときだけ新しい表で数え直す。出し始めは hard_filter の最初のターンから | `career.ui.table`、`update` |
| 職歴カード | 欄が埋まったターンだけ。見出し(「職歴1(直近)」)と一言(残り 1 つなら「あと1つ」、全部埋まって空欄があれば「空欄あり」。完成のカルーセルでは、もう聞かないので完成でなければ「空欄あり」。数字の「n/3」は出さない。task 288)、バー、仕事・規模・結果(空きは灰色の「まだ」、パスと「覚えていない」も灰色)。頭は番号と「直近/その前」で、勤め先と期間は出さない(未定)。勤め先と期間は分けて聞いていない(問いは仕事を一言で聞く)ので、仕事の欄に本人の言葉のまま入る。勤め先と期間を頭に別に出すか(分けて聞くか、仕事の欄から抜き出すか)は決めていない(設計メモ §5.2、§8)。中の字は 60 字まで(長い値から切る)。3 つが本人の言葉で埋まったら「完成」の字と、スタンプの絵(`/static/career/stamp.png`。`AICA_PUBLIC_URL` が https のときだけ) | `career.ui.career_card`、`career_ui.career_card_bubble` |
| 育ち方 | 「n/13」の数字は出さない(task 288)。聞き終えたフェーズ(`mem["cards"]` の数)で、条件の途中は 🌱「芽が出ました」、条件を聞き終えたら 🌿「育っています」、職歴も聞き終えたら 🌷「もうすぐ完成です」、完成は 🌸「できあがりました」(「始める」の 1 枚と同じ絵)。帯の一言「プロフィールの芽が出ました」は、相談で最初の帯だけ(履歴書や前の相談の値が先に入っていても。`mem["sprouted"]`) | `career.ui.growth` |
| プロフィールカード | hard_filter(か、それより前)から次に移った最初のターンと、career_cards から次に移った最初のターン(2 回まで)。review と result に直接移ったときは付けない。頭は育ち方の絵と「あなたのプロフィール」、一言(聞き終えたフェーズの「条件が入りました」「職歴が入りました」。職歴の欄がどれもパスか「覚えていない」なら「職歴が入りました」と言わず、今の段の一言)、バー。グループは条件、職歴(仕事の欄の本人の言葉。仕事がまだで、ほかの欄が入っていれば「書きはじめ」、どれもスキップなら「スキップ」)、働き方、NG。項目がそろったグループは名前の横に ✓。まだの項目の行は「これから」(完成のカードは「まだ」)。中の字は 80 字まで(行の切り方は `progress_ui.profile_rows`) | `career.ui.groups`、`career_ui.profile_bubble` |
| 帯 | 条件(HARD と MID)か職歴カードの欄が埋まったターン(上の部品が無いとき)。育ち方の絵、いま足した項目の札(「＋なぜ今」)と値(パスなどは値だけ)、2 つ以上なら「ほかN」、バー、相談で最初の帯だけ「プロフィールの芽が出ました」。札と値と「ほかN」は 24 字まで。前の相談で保存した欄と履歴書の欄は、始めたときから埋まっていたものとして数える(「いま埋まった」に出さない)。`CAREER_UI_BAND=off` なら付けない(相談を始めたときに覚える) | `career.ui.band`、`fresh_mem`、`career_ui.band_flex` |
| 「始める」の 1 枚 | 見出し「まずは1問から」、フェーズの絵の丸(🌱 条件、🌿 職歴、🌸 完成)、「スキップOK。「中断」と送っても残ります」(やめ方はここで言う。吹き出しは `START_LEAD_UI`)。問いの数とかかる時間は出さない(task 288)。ボタンは「始める」(発言)、「履歴書の写真から始める(いちばん早い)」(LIFF の履歴書の読み込み。LIFF の設定が無ければ出さない)、「あとで」。ハーネスは最初の問いを「始める」の後に出す(`mode=start`。数えない)。ボタンを押さずに打った文は、最初の問いへの答えとして読む | `harness.start`、`career_ui.start_flex` |
| まとめ | 行は吹き出しでなく Flex に入れる(吹き出しは「まとめです。違うところを押すか、送ってください。」)。行ごとに「直す」(職歴カードの行は「仕事」「規模」「結果」)。押すと「勤務地を直す」のような文を本人の発言として送り、ハーネスはその欄の問いを出す(`mode=fix`。数えない)。答えは high で入れ(場面の二択しか無い欄も)、まとめに戻る(まとめの回数は増やさない)。パスと「覚えていない」は、前の値が high でも、問いのフェーズによらず空欄(条件の欄は「こだわりなし」)にする(推し量った前の値を残さない)。直す問いのボタンには「そのまま」(`FIX_KEEP`)を足し、押すと値を変えずにまとめに戻る(押し間違えた「直す」をやめる。review のターンに数える)。直している間に別の「直す」を押した、前のまとめに残ったボタンを押したときも、今の segment の欄ならその欄を直す(ボタンの文を値にしない)。直した答えは review のターンに数え、「これでOK」の 1 ターンを残して受ける(`can_fix`。尽きたら「ここからは、違うところを文で送ってください。」とまとめを出し直す)。直している間の雑談は数えない | `harness.fix_targets`、`can_fix`、`fix_question`、`_apply_fix`、`career_ui.review_flex` |
| 全部の完成 | カルーセル。先頭は条件のプロフィールカードと空欄の数(結果の文の「空欄はNつ」と同じ `h.result["blanks"]`)、続けて仕事が埋まった職歴カード。先頭の下に「下書きを開く」(`draft_url`。`session.turn` が下書きを作った後に `draft.view_url` を入れる。None ならボタンを出さない。task 247) | `career.ui._complete`、`career_ui.complete_flex` |
| 読む時間 | Flex の中の字(ボタンのラベルも)を、本人の推定時間に足す(§3.3)。職歴カード、まとめ、帯、「始める」の字は Flex の中と同じ数。プロフィールカードは `career_ui` が切るので見積もり(切らないときの字で、上限まで) | `career.ui.read_chars`、`add_read` |
| Web のトーク | Flex を描かず、文の形を最後の吹き出しに足す(`progress.text`)。まとめの「直す」は選択肢の後ろに足す(`progress.quick_replies`。合わせて 13 個まで) | `career_ui.build`、`talk-core.js` の `renderReply` |
| 評価の本人役 | Flex の中の字(ボタンのラベルも)を文で読む | `career_ui.flex_lines`、`flex_text` |

写真は `docs/images/career-ui/`(`python -m scripts.career_ui_preview` が作る。LINE の Flex をまねた HTML を撮ったもので、
実機の LINE の写真ではない)。

終わり方と保存(設計メモ §3 の「終わり」と「あとで」):

| 終わり方 | 返信 | 保存 |
|---|---|---|
| result に着いた | 結果の文と、選択肢「求人を見る」「今はいい」(押した文はトークの AI が受ける)。下書きの画面を開くボタン「下書きを開く」(下書きの画面の URL があるときだけ。LINE は LIFF の設定があるとき)。入口は 1 つで、LINE の形 D は完成のカルーセル(`ui.complete.draft_url`)、形 B と C と Web のトーク(カルーセルを文にする)は返信の `buttons` | 確かめた値(high)を保存して閉じる。職歴カードから下書きを作る |
| 「中断」と送った(「始める」の 1 枚では「あとで」を押した)、答えと一緒に「また今度」と打った | 「ここまでの分を残しました。続きはいつでもどうぞ。」と、結果と同じ選択肢「求人を見る」「今はいい」(最後の返信を選択肢なしで終えない) | そこまでの high を保存して閉じる。続きから再開はしない |
| 「今はいい」「やめる」など、review の前の「バイトで探したい」、区分が正社員から外れた、新しい会話 | トークの AI が受ける | 同じ |

- 条件(なぜ今、勤務地、年収の下限、時期、働き方、次にやりたいこと、人と働く形)は `stated_preferences` に、本人の言葉(ボタンならラベル)のまま。
  パスは「こだわりなし」のときだけ入れる(なぜ今と次にやりたいことのパスは入れない)
- segment、segment だけの欄(上げたいもの、変えたい理由など)、職歴カードの欄は `career_profile` に。職歴カードのパスと「覚えていない」も、空欄として残す
  (下書きの空欄で後から埋める。設計メモ §4)。個人情報らしい値と 200 字を超える値は入れない
- 職歴カードの欄の数字は、保存の前に下書きと同じ元(`draft.sources`)と `resume_lines.check_numbers` で比べる。無い数字は保存せず、
  数字の空欄にして保存する(数と区切りも持たない。次の相談では聞かない)。空欄に置き換えて 200 字を超えた欄は、長すぎる値と同じく入れない。
  保存した職歴カードの欄と、本人がプロフィール画面で直した欄(`profile.edit_career_item`)は `checked` を持つ。トークの AI が直した欄
  (`store.update`)には付けない。AI が渡す文の数字が本人の発言にあるかを、コードで確かめられないため
- 次の相談で入れるとき(`harness.apply_saved`)、`checked` の無い職歴カードの欄は、数字を履歴書の欄と `checked` の欄の言葉と比べ、
  無い数字を数字の空欄にしてから入れる(数と区切りも持たない)。まとめのカードと下書きの数字がそろう
- 推測のまま(low)の値は保存しない。まとめで確かめていないため。次の相談で聞き直す
- 逆選択などの NG は、避けたいこと(`avoids`)に、前の値に足して入れる(アルバイト・パートと同じく 100 字に入るところまで、今回の NG を先に)
- 次に `start_career_consultation` を呼ぶと、`stated_preferences` の条件と `career_profile` の欄を high(from は `saved`)として入れ、聞かない。
  避けたいことがあれば、逆選択も聞かない。この相談で NG かやめたいこと(`stop_doing`)を言った人にも聞かない(task 248)。履歴書ではないので、目標時間(履歴書なし 300 秒)は変えない
- 閉じるときに、from が `saved` の欄と、前の相談の segment は書き直さない。相談の途中にプロフィール画面で直した・消した値を、前の値に戻さないため
- `career_profile` はプロフィール画面で欄ごとに見て、直して、消せる。LINE は「データを見る」に出る。書き出しと「すべて消す」は 1 人の行ごとなので、
  これも入る(プライバシーポリシー 1.4 の §6・§7 の範囲。task 255 で確かめた)

下書き(`provider_mcp/career/draft.py`。task 247、設計メモ §4):

- 作り方は、`voice_resume.prompts.CAREER_DRAFTER_SYSTEM`(LLM)ではなく、ゲームの下書きの形(Markdown を `resume_draft.markdown.to_envelope`)に
  コードで写す。下書きの画面(`/liff/arcade/draft`)と空欄の仕組み(`line-sim-scenarios.md` §14)が、どちらも書類の Markdown と `[… ← 数字を入れる]` の
  空欄を前提にしているため。LLM を呼ばないので、数字を作る道が無く、結果のターンに待ち時間と費用が増えず、モックの回帰で確かめられる
- 形: `# [氏名]`、連絡先の空欄、空の `## 職務要約`、`## 職務経歴`。職歴カード 1 枚が `### 何をしていたか` と `- 規模: …`、`- 結果: …` の 1 件(直近が先)。
  2 枚目は何をしていたかが確かめた値のときだけ。書くのは本人の言葉(ボタンならラベル。区切りは「くらい」つき)だけ。条件は書かない(応募先に出す書類のため)
- 空欄: `harness.blank_cards` の欄(パス、「覚えていない」、聞かなかった、推測のまま)。規模は `[規模 ← 数字を入れる]`、ほかは言葉の空欄。
  個人情報らしい値と 200 字を超える値も空欄にする。結果の文の「空欄はNつ」は、`harness._finish` が `draft.build` の空欄を数えたもの
  (`blank_cards` の欄と、下の `replaced` の数字の空欄の和)なので、下書きの空欄の数(`arcade.blanks`)とそろう。形 D の完成のカルーセルの
  「空欄Nつ」も同じ数(`h.result["blanks"]`)
- 数字を作らない(設計メモ §6.4 の関門): 欄の数字を `resume_lines.check_numbers` で、本人の発言(`harness.State.said`。押したボタンのラベルも)と、
  履歴書の欄と、前の相談で保存した欄のうち `checked` を持つものの言葉に照らし、無ければ数字の空欄に戻す(`replaced`)。`checked` の無い保存した値
  (印より前の版で保存した値)は元にせず、ほかの欄と同じく発言と比べる(`draft.trusted`)。`evals/career_sim.py` が `made_up_number` として数える
- 置き場所はゲームの下書きと同じ `arcade_drafts`(key は `career`。1 人に 1 つで、次の相談で置き換わる)。下書きの画面、プロフィールの
  「ゲームで作った下書き」、要約の `arcade_draft`(`game` は「正社員の相談」)、`used_entries` の `arcade`、「すべて消す」もゲームの下書きと同じ
- 「あとで」で閉じたときは作らない
- 評価の `draft_number_violations` は、結果の「下書きを開く」(返信に `career` が付く)を「下書きを見る」の 1 回に数えない
- LINE の「直す」(ポリシー 1.4 §7 の「トークで言い直す」): 本人が言い直したら、トークの AI が直す。職歴カードの欄と segment だけの欄は
  事業者のツール `update_career_card`(`store.update`。中身はプロフィール画面と同じ `store.edit` で、文だけを持ち、数と区切りは作らない。
  AI 自身が直すので、画面で直したときの知らせ `profile_changes` は残さない。直すのは、もう保存している欄だけで、保存していない欄は
  作らない(`not_saved`。ヒアリングを通らずに職歴を足す道にしない)。item の `career<n>` の n は、要約の `career_cards` の各カードが持つ `n`。
  要約は欄のあるカードだけを並べるので、職歴1を消すと職歴2が先頭になる。並びの順で決めると別のカードを直してしまう)。why_now・direction・team_style は `save_user_preferences` で上書きする。
  直し方は Prompt(`job_assistant.md`)と `fulltime_chat_harness.md` に書く。segment は直さない(次の相談で選び直す)

#### 会話の層(正社員の c2、アルバイト・パートの v5)

全部の入り口に共通の会話の層([ADR-0011](../adr/0011-conversation-layer.md)、設計メモ [conversation-layer.md](../design/conversation-layer.md))を
`provider_mcp/convo/` に作りました(設計メモ §5 の 10 枚のカード。task 354〜363)。使うのは正社員の c2(`CAREER_HARNESS_VERSION=c2`)と
アルバイト・パートの v5(`BAITO_HARNESS_VERSION=v5`)と、トークの AI の t1(`TALK_LAYER_VERSION=t1`)です。本番の値(c1、v4、t1 なし)は運営者が
入り口ごとに変えます。実モデルの比べ(task 362)で合格の線に届いたのは c2 だけで、手順と戻し方は [deploy/render.md](../deploy/render.md#相談の版を入り口ごとに切り替える-運営者) です。

始めた相談は始めた版のまま進みます。版は相談を始めたときのフラグで決まり、事業者の状態の `version` に残ります。ターンごとのハーネスは、
フラグでなく状態の `version` から選びます(`career/session.harness_of`、`baito/session.harness_of`)。知らない版の状態は読まずに閉じます(`_load`)。
Web プロセス(`start_career_consultation` を見せるか)と事業者の子プロセスは、起動のときにフラグを読むので、本番で値を変えると `aica` が起動し直します。
切り替えの前後の動きは `tests/test_career_cutover.py` が、本番の組み合わせ(形 D、v4、t1 なし)で確かめます(task 363):

| 場合 | 動き |
|---|---|
| c1 の相談の途中で c2 に切り替えた | c1 のまま(c1 の読み取り `extract`)最後まで進み、保存する。次に始める相談は c2 |
| c2 の相談の途中で c1 に戻した | c2 のまま(読む段 `read`)最後まで進む。次は c1 |
| c2 の相談から、まだ v4 のアルバイト・パートへ移る | c2 は引き継ぎの記録を書いて閉じ、トークの AI がそのターンを受けて v4 を始める。v4 は記録を読まない |
| v4 の相談から正社員へ移る | v4 は今と同じく閉じ、トークの AI が始める正社員の相談は c2 |

| 部品 | 中身 |
|---|---|
| `provider_mcp/convo/guard.py`、`crisis.json` | 守りの前処理。危ない言葉の表(v4 の `crisis_v4.json` と同じ言葉と窓口)で照らす `crisis_hit` と、窓口の後の「続ける」(`wants_resume`)。入り口の調子の文に共通の窓口をはさむ `crisis_text`。伏せた印と氏名・要配慮の部分を値から除く `scrub`、返事に出たかを見る `leaks`。v4 も `crisis_hit` を読み込む |
| `provider_mcp/convo/acts.py` | 発言の働き(act)の型と、読む段の出力の検証(`validate_reading`。値は発言の部分文字列、数は発言に数字で書いてあるもの、知っている欄と入り口だけ)。場面の一覧の読む段の正解も同じ型 |
| `provider_mcp/convo/values.py` | 値の当て方(`plan`。答え、言い足し、直す、取り消す、迷う、パス)と確かさ(`confidence`)、言い足しのつなぎ方(`merge`) |
| `provider_mcp/convo/entry.py` | 入り口の定義(`provider_mcp/<入り口>/entry.json`)の読み込みと形の確かめ(欄の説明、質問バンクと問いの言い方 `variants`、移る先、ボタンから推せる欄、決まった文、言い回しの調子 `tone`、事実のファイル、問いの群、話題、本人の言葉の候補を足す問い) |
| `provider_mcp/convo/plan.py` | 応じ方の計画(`respond`。設計メモ §4.6 の表)。act と当てた結果から、相づちの種類、逆質問に答えるか、注意の 1 行、次の問い(選び直す、同じ問い、前の問い、今の欄を閉じて次へ)、数え方を決める。「中断」の注意を添えるか(`pause_due`) |
| `provider_mcp/convo/facts.py`、`facts.json` | 逆質問に答える事実のデータ。aica 全体の事実(`facts.json`)に入り口の事実(`provider_mcp/career/facts.json`)を足す。運営者が確かめる(`checked`) |
| `provider_mcp/convo/pick.py` | 問いの選び方と候補(task 358): スコアの高い問いを群の順とバンクの順で選ぶ `best`、話題のおまけ `bonus`、本人の言葉を最初のページの頭に置く `put_first` |
| `provider_mcp/convo/state.py` | 状態の器。直前のやりとり 4 つ(読む段に渡す)、直前の返信 2 つとその相づち(言う段の重複の確かめ)、決まった相づちを回す位置、候補に使える本人の言葉 5 つ |
| `provider_mcp/convo/reply.py` | 言う段。返事の部品(相づち → 逆質問の答え → 注意 → 区切り → 問い)の計画 `new_plan`、問いの言い方の選び方 `pick`、モデルの返事の確かめ `validate`(ほめ言葉は `praised`)、決まった相づち `fixed_ack` と決まった組み立て `fallback`、吹き出しへの組み方 `render`、「他の候補」の前置き `more_lead` |
| `provider_mcp/convo/turn.py` | 呼び直しの部品: 出力を確かめて 1 回だけやり直す `call_llm`(c1 と v4 の `_call_llm` もこれ)、ボタンの照らし合わせ `match_button`、プロンプトの組み立て |
| `provider_mcp/career/c2.py`、`entry.json`、`facts.json` | 正社員の c2。c1 の予算、まとめ、結果を使い、守りの前処理、読む段(`read`)、値の当て方、応じ方の計画、問いの選び方と候補、言う段(`say`)を層に替えた版。入り口の定義には、正社員の調子(丁寧語)と決まった相づち、聞き直しと「他の候補」と注意の文を置く |
| `provider_mcp/prompts/convo/read_ja.txt`、`prompts/career/prompt_read_ja.txt` | 読む段のプロンプト。層の骨組みに、正社員の決まりをつなぐ |
| `provider_mcp/prompts/convo/say_ja.txt` | 言う段のプロンプトの骨組み。入り口の名前、調子、応じ方の計画(相づちの種類、逆質問の事実)、問いの言い方を差し込む |
| `provider_mcp/career/bank.json` の `variants` | 問いの文のほかの言い方(1〜2 通り)。c2 だけが読む(c1 は読まない) |
| `provider_mcp/convo/switch.py` | 入り口を移す(task 359): want と consider の読み分け、移る強い頼み、引き継ぎの記録(事業者の状態の `handoff`)の書き方と読み方と消し方、値の対応 `carry` |
| `provider_mcp/baito/v5.py`、`entry.json`、`facts.json` | アルバイト・パートの v5(task 360)。v4 の質問バンクの原文、欄と区切り、注意文、危ない言葉の文、未成年と闇バイトの決まり、入口のカード、近くで探す、フェーズの流れ、まとめと結果を使い、読む段(`read`)、値の当て方、応じ方の計画、言う段(`say`)、移り方を層に替えた版。入り口の定義には、くだけた話し言葉の調子と決まった相づち、問いの言い方(`variants`。PRD の質問バンク `bank_v4.json` は書き換えないので、ここに置く。言い換えのある問いは PRD の `alt_text`)、移る先と値の対応を置く |
| `provider_mcp/prompts/baito/prompt_read_v5_ja.txt` | v5 の読む段の決まり(層の骨組み `read_ja.txt` の後ろにつなぐ)。値は区切りのキー |
| `provider_mcp/prompts/baito/prompt_say_v5_ja.txt` | v5 の言う段の決まり(層の骨組み `say_ja.txt` の後ろにつなぐ。task 376): 直前の相づちの終わり 4 字を避ける、ほめない、本人とボタンのほかの職種を書かない(確かめでは、押したボタンの職種だけを除く)。やり直しでは、1 回目の返事と落ちた理由と使える決まった相づち(`v5.retry_note`)を差し込む |

c2 の 1 ターン(c1 と違うところ):

- ボタンでない文は、読む段の前に危ない言葉の表と照らす。当たれば、モデルを呼ばず、数えずに決まった文(相談窓口。正社員は丁寧語)を返し、
  次の「続ける」で同じ問いに戻る。やめる頼みと一緒でも閉じない(`session._exits`)。表に無い言い方は、読む段の `crisis` でも同じ文
- 読む段は stage `read`(出力の形は `career_chat.ReadOut`)。メッセージは今の発言だけで(`baito_chat.messages_for`)、直前のやりとりは
  ハーネスの状態(`convo`)からシステムプロンプトに入れる。覚える発言は、氏名と要配慮の部分を「…」にしたもの
- 今の問いの欄には、本人の文の全部でなく、その欄の部分を入れる。ほかの欄の値は捨てない(空なら推測。文の欄に値があればつなぐ)。
  直した値は確かめた値(high)で置きかえ、取り消した欄は空にする。今の問いに答えずにほかの欄だけを言ったら、同じ問いを出し直す
- 問いは、フェーズの順と上限(`ORDER`、`PHASE_CAP`)でなく、まだ出していない全部の問いから選ぶ(`c2.advance`、`pick_question`)。
  スコアは c1 の優先度(HARD 5 〜 LOW 1)に、今の発言で値を言った欄と同じ話題(`entry.json` の `topics`)の問いへのおまけ 0.5 を足したもの。
  同点は群(`groups`。はじめ、条件、職歴、好み)の順、次にバンクの並び。区切りの 1 行は群が変わったときに出す(群の `line`)
- ボタンのほかの欄への効き目(`entry.json` の `infer` と、質問バンクの `choice_effects` のうち問いの欄でない欄)は、空の欄にだけ推測(low)で入れる。
  場面の二択に「どっちでも」と打ったら、その欄を「こだわりなし」(推測)にして、同じ欄の二択を続けない
- 職歴の仕事、活かしたい経験、続けたいことの問い(`mention_questions`)は、本人がこの会話で言った言葉(読む段の `mentions`)を
  最初のページの頭に 1 つ足す(`state.current` の `mention`)。ボタンの字数の決まりに入らなければ、そのページの後ろの候補を外す
- 応じ方の計画(`plan.respond`)のとおりに応じる。逆質問は、言う段に事実のデータだけを渡して答えさせる(吹き出しは 120 字まで。
  事実にある数は言ってよい)。答えでないターンが 2 回続いた次のターンと、疲れたと言ったターンには「中断」の注意(入り口の定義の `note_pause`)を
  相談で 1 回だけ添える。疲れたと言った後は HARD のほかの問いを聞かない(`harness.HURRY`)。前の問いに戻る頼みは、前の問いを直す問い
  (mode `back`、「そのまま」つき)として出し、答えたら元の問いに戻る。聞き方への不満だけのターンは、今の欄を空のまま次へ。事実と違う頼みは
  決まった文(`note_falsify`)で断る(モデルを呼ばない)
- 言う段は stage `say`(出力の形は c1 と同じ `ReplyOut`)。モデルが書くのは、問いの前の相づち(1 文、40 字まで。種類は計画の `ack`)と、
  逆質問の答えだけ。問いの文は、質問バンクの言い方(`text` と `variants`)のどれかを一字一句そのまま使う。同じ問いを出し直すときは、
  前に使った言い方を避ける。注意(聞き直し、飛ばした問い、計画の注意)と区切り(群の 1 行、形 C の「✓職歴」)は、ハーネスが相づちと問いの間に置く
- モデルの返事は `reply.validate` で確かめる: 問いの言い方、相づちの文の数と字数、ほめ言葉、本人を責める言い方(「読み取れなかった」)、
  問いが 2 つ、出どころの無い数(事実にある数は言ってよい)、伏せた印・氏名・要配慮の部分、相づちの終わり 4 字が直前の 2 つと同じ(「〜ですね。」が 3 回続く)、
  直前の返信と同じ文、吹き出しの字数(80 字。逆質問の答えがあるときは 120 字)。だめなら 1 回やり直し、それでもだめなら決まった組み立て
  (入り口の定義の相づちを、種類ごとに順に回す。直したときは計画の about の文を先に試す)。相づちも答えも要らないターン(読めない答えの聞き直し、
  聞き返しへの説明、危ない言葉の後の「続ける」、事実と違う頼み)と、渡す事実の無い逆質問(入り口の定義の「お答えできません」の文で答える)は、
  モデルを呼ばない。言う段のモデルに渡す今の発言と直前のやりとりは、氏名と要配慮の部分を「…」にしたもの(呼び出しの `model_text` と `model_history`。
  ランタイムの `_harness_turn` が、あれば会話の記録の代わりに渡す。会話の記録には伏せる前の発言が残るため。c1 と v4 の呼び出しには無い)
- ハーネスの結果には、返事の部品の並び `parts`(`[[種類, 文]]`)が付く(場面の一覧の判定に使う)
- LINE のスタンプ: c2 の相談の間だけ、ランタイムが「[スタンプ]」の文にして渡す(`server._line_kind` の `sticker`、`career/session.on_layer`)。
  c2 は読む段を呼ばずに雑談として読む。今の会話が 30 分空いていたら答えない(今までどおり)
- 1 ターンのモデルの呼び出しは c1 と同じ(ボタン 1 回、打った文 2 回、上限 4 回)。危ない言葉、聞き直し、聞き返しへの説明、「他の候補」、
  事実と違う頼みは言う段を呼ばない。スタンプは言う段の 1 回

v5 の 1 ターン(v4 と違うところ。作りの細部は `provider_mcp/baito/v5.py` の先頭と、設計メモ §4.13):

- 守りの前処理(危ない言葉、闇バイトの言葉)、入口のカードと近くで探す、フェーズの流れ(`next_phase`、`PHASE_CAP`)、年齢の決まり(task 258)、
  区切りの境目の聞き直し、区分の確かめ、まとめと結果は v4 のまま(v4 の関数を呼ぶ)。まとめと結果と、入口のカードのリアクションの言う段は v4 のプロンプト
- 読む段は stage `read`(出力の形は `baito_chat.ReadOut`。値は区切りのキー。v4 の `normalize_value` で表示名もキーに直してから確かめる)。
  読んだ act は v4 の抽出の形に写し(`v5.to_ext`)、答えとほかの欄の値は v4 の `_apply_ext` で当てる。直す(high で置きかえ)、取り消す、迷う(low)、
  「特にない」(こだわりなし)、「わからない」(空のまま次へ)は v5 が当てる。今の問いに答えずにほかの欄だけを言ったら同じ問いを出し直し、
  値を読めない「うん」は数えずに 1 回だけ違う言い方で聞き直す
- 問いのターンの言う段は、層の組み立て(c2 と同じ `reply.py`)。v4 の注意文と決まり文句は注意の部品。返事の確かめに、v4 の決まり
  (金額を言わない、入れていない答えと数を言わない、カードに無い職種を言わない)を足す
- 「やめる」と「あとで」はハーネスが決まった文で閉じる(`session._exits` は v5 の相談の間はやめる言葉で閉じない)。「やっぱり正社員で」は
  移る(`session._switch`)。ほかの入り口から移ってくるときは `session.switch_in`(事業者のツール `baito_turn` の `switch_in`)
- 新しく始めるときは、前の相談で保存した希望の項目(日数、時間帯、時給、目的、近くで探すのエリア)と、アルバイト・パートに宛てた引き継ぎの記録を
  読んで入れる(`v5.prefill`、`take_handoff`)。引き継いだ値は、推測でも聞き直さない(まとめで確かめる)
- PRD の検査: `evals.baito_sim --version v5` が 20 ペルソナを v5 で回す(`docs/prd/baito_harness/aica_port_v5.py`)。単体チェック 131 件は v4 だけ。
  結果を見る検査(未成年の NG、深夜、中学生以下、金額、カードに無い職種)は `tests/test_baito_v5.py`

#### 条件の問いの選択肢

探す条件(エリア、職種、時給か年収、時間帯と曜日、週の日数、正社員なら働き方と時期)の問いは、1 問に 1 つだけ聞き、必ず選択肢を付けます
(事業者の Prompt の対話ルールの「条件の問い」、playbook の「探す条件」)。条件の問いは、選択肢なしでよい「自由な問い」に当たりません。
LINE の実機(2026-10-26)で、エリアと年収の下限を 1 問で聞き、選択肢が無かったため(利用者の決定、2026-10-26。[設計メモの 22 章](../design/line-sim-scenarios.md))。

エージェントが候補を作れずに選択肢を外さないよう、事業者の要約に候補 `condition_options` を載せます(`logic.condition_options`。LLM を使わない)。
項目の名前は `save_user_preferences` の項目と同じです。

| 項目 | 候補 | 区分 |
|---|---|---|
| `area` | 本人が話したエリア(`stated_preferences` の area にある地名と駅名)、行動の傾向(`tendency` の area)、直近の応募のエリアの順。3 つに足りなければ、その区分の求人に多いエリアで埋める(同じ数なら `AREAS` の順) | すべて |
| `job_type` | 行動の傾向と直近の応募の職種(区分の一覧にあるものだけ)。足りなければ区分の求人に多い職種。相談に入っていないときの「どんなお仕事を探しますか?」にだけ使う(相談の途中の仕事の方向は playbook のとおり本人の話から作る) | すべて |
| `min_wage` | 「時給1200円〜」「時給1400円〜」「時給1600円〜」「こだわらない」 | アルバイト・パート |
| `min_annual_salary` | 「400万円〜」「500万円〜」「600万円〜」「こだわらない」 | 正社員 |
| `time_band` / `days_per_week` | 「平日の日中」「夕方から」「土日」/「週2〜3日」「週4日以上」 | アルバイト・パート |
| `work_style` / `start_timing` | 「在宅もできる」「土日祝休み」「残業少なめ」/「すぐにでも」「3か月以内」「半年以内」 | 正社員 |

区分が未定のときは `area` と `job_type` だけです(未定の playbook のとおり、給与と時間帯は区分が決まってから聞く)。

給与の区切り(`PAY_STEPS`)は、求人データ(`fixtures`、2026-10-26 時点)の分布から決めました。どの区切りも求人を絞り、一番上の区切りでも
区分の求人の 15% 以上が残るようにしています(`tests/test_condition_options.py` が確かめる)。

| 区分 | 比べる値 | 求人の数 | 区切りごとに残る求人 |
|---|---|---|---|
| アルバイト・パート | 時給の下限(`Pay.min`。1,120〜2,400 円) | 63 | 1,200 円〜 57 件(90%)、1,400 円〜 33 件(52%)、1,600 円〜 17 件(27%) |
| 正社員 | 年収の見込みの中央値(`annual_pay_mid`。月給は 12 か月分。288〜800 万円) | 40 | 400 万円〜 28 件(70%)、500 万円〜 18 件(45%)、600 万円〜 8 件(20%) |

- 区切りは、区分の求人のおよそ 7〜9 割、半分、2〜3 割が残る、切りのよい値です。押すたびに結果が目に見えて変わり、どれを押しても 0 件にならない幅にしました
- アルバイト・パートは、カード(jyoka/tasks#233)の例(1,100 円〜)より 100 円上げました。時給の一番低い求人が 1,120 円なので、1,100 円の区切りでは 1 件も絞れません
- 求人データが変わって区切りが合わなくなったら、テストが落ちます。そのときは表を作り直して値を選び直します
- 時給・年収の問いは、区切り 3 つと「こだわらない」で選択肢の上限(4 つ)になります。評価は、時給・年収の問いだけ「こだわらない」を「今はいい」と同じ逃げ道に数えます
  (`evals.checks.PAY_ESCAPE`)。選ばれた区切りの数字を `min_wage` / `min_annual_salary` に渡し、「こだわらない」なら渡しません
- 区切りの金額は求人の事実ではないので、評価の作り話の判定(`fact_violations`)は、`condition_options` の金額を根拠にしません

#### 挨拶の入口のボタン

初回訪問と再訪の挨拶には、音声相談、履歴書の読み込み、ゲームの入口のボタンを、LLM ではなくコードが付けます(2026-10-26、jyoka/tasks#237)。
Claude Sonnet 5.5 に替えたら(jyoka/tasks#235)、初回訪問の挨拶にゲームのボタンが付かなかった(3 回中 3 回)ためです。案内するのは、本人がまだやり終えていない入口だけです。

| 段 | どこで | 決め方 |
|---|---|---|
| やり終えたか | 事業者の `logic.used_entries(user)`(要約の `used_entries` と、その説明 `ENTRY_NOTE`) | 音声相談は、音声相談の結果に下書き(`draft_markdown`)がある。履歴書は `resume_upload` がある。ゲームは `arcade_drafts` がある。新しい記録の項目は足さず、今ある記録から決めます。開いただけ、途中でやめた、の記録は無いので数えません |
| 窓口で使えるか | `runtime.usable_entries(channel, features)` | LINE は `line_channel.liff_features` にあるもの。Web は features が空なら 3 つとも(評価と開発者画面)、本番のトーク画面は `line_channel.web_features`(音声相談は LiveKit の設定があるときだけ)。ゲームは要約に `arcade_url` があるときだけ |
| ボタン | `runtime.greeting_entries(summary, channel, features)` | やり終えていなくて使える入口を、`actions`(`voice_consult`、`resume_upload` の順)とゲームの `buttons`(「ゲームで書類を作る」、`arcade_url`)にします。3 つともやり終えていれば空です |
| 付ける | `LineRuntime._turn` と `render` | 挨拶のターンの初めに事業者の要約を MCP で読み(`_read_summary`)、会話の state の `greeting_entries` に書きます。`render` はその会話の最初の返信だけ、モデルの入口(`actions` とゲームのボタン)をこれに置き換えます。入口でないボタン(「下書きを見る」など)は残します。同じ会話の 2 回目からの返信には付けません |

- 記録を消すと(プロフィールの項目ごとの削除、「すべて消す」、期間で消す掃除)、`used_entries` から外れ、次の挨拶でまた案内します
- 事業者の Prompt(`job_assistant.md` の「挨拶の入口」、`entries.json` の `visit`・`revisit`)は、挨拶に入口の `actions` とゲームのボタンを付けず、本文で 3 つを並べないように言います。
  必要なら 1 つだけ 1 文で触れてよく、触れてよいのはボタンの付く入口だけです。再訪の勧めの 1 文の決まり(どれを勧めるか)は前のままです
- LINE の通数(挨拶は 2 通まで。`line_channel.to_messages` の見出し)と、挨拶の長さの目安は前のままです

選択肢の決まりです。

- エージェントの返信はリッチメニューに頼らず、触れません(LINE のリッチメニューは 4.11 の終わり)。「求人を探す / 応募履歴を確認 / 使い方」はメニューではなく、トークの選択肢
  (クイックリプライ)として出します。挨拶だけのときと、意図が分からないときの最初の 1 問です。初回訪問の挨拶は「求人を探す / まず相談する / 今はいい」で、
  音声相談、履歴書の読み込み、ゲームの入口のボタンのうち、やり終えていないものをコードが添えます(下の「挨拶の入口のボタン」。[設計メモの 12 章](../design/line-sim-scenarios.md#12-挨拶から-3-つの入口へ案内する2026-10-25会話の改善-23))
- 返信は必ず選択肢で終えます(締めくくりの返信にも「求人を探す / 応募履歴を確認 / 使い方」)。LINE のクイックリプライは、ボタンを押すか
  新しいメッセージが届くまで消えないので、次に開いた人が書くしかない状態を減らせます。トークを開き直したときに表示が残るかは
  LINE のドキュメントに記載が無く、実機で確かめていません

### 4.10 画面

トーク画面(`talk.html`)と開発者画面(`dev.html`)は、トークの部品(`talk-core.js`、`talk-core.css`)を共通に使います。
部品は、吹き出し、求人カード、返信の描画、NDJSON の読み取り、待ちの表示、「+」メニュー、履歴書、音声相談のシートです。

トーク画面(`/`。求職者が使う、スマホ前提の 1 画面):

- ユーザーIDは匿名ユーザーIDそのものです。fixtures のシナリオユーザーは使わず、空の状態から始まります。状態を初期に戻す操作はありません
- 返信か履歴のターンに `redacted` があれば、本人の吹き出しの下に「電話番号などは送らないようにしました」と小さく出します(`talk-core.js` の `redactedNote`)。
  送った直後の吹き出しは本人が書いたままの文で、描き直した履歴は伏せた後の文です。開発者画面も返信のときに同じ知らせを出します
- 開いたときの流れは 4.2 です。会話が stale になったら、古いタブに「別の画面で新しい会話が始まりました」と出して、最新の会話を描き直します
- 下のナビは 3 つです。トーク、保存した求人(`GET /api/saved` の求人をカードで一覧)、プロフィールです
- ヘッダーに今の雇用区分(「正社員で相談中」など)を出します
- 履歴書と音声相談は、会話の中から入ります(ヘッダーの常設ボタンは無い)。エージェントが経歴を聞く場面で、返信の `actions` として
  [ファイルを選ぶ] [話して伝える(音声・約5分)] を出します。`quick_replies` の答えの候補と「今はいい」と並び、押しても発言は送りません(「文字で話す」の選択肢は、押すと答えが 1 ターン遅れるだけなので付けない。2026-10-26)。
  いつ出すかは事業者の Prompt の「履歴書・音声の提案」です
- 自分から使う人は、入力欄の左の「+」から「履歴書・職務経歴書を送る」「音声で相談する」に入れます(LINE と同じ置き場)
- 書類の呼び方は雇用区分にそろえます。アルバイト・パートは履歴書、正社員は職務経歴書です。未定のあいだは「+」メニューと音声アドバイザーが「履歴書など」と言います
- 開発者画面の事業者の状態、構成図、処理の流れ、シナリオの一覧は出しません。ターン数の上限とユーザーの分離は、トーク画面にも効きます

プロフィール(中身は `provider_mcp/profile.py`、口は 3.1、消す流れは 4.6):

- aica が覚えていること(雇用区分と切り替えの記録、目的、希望、経歴、相談のまとめ、読み取り結果、下書き、保存した求人、応募した求人)を、
  本人が見て、直して、消せます。空の項目は「まだありません」です
- 読み取り結果と下書きの「見る」リンクは `/liff/resume?rid=…`、`/liff/voice/draft?rid=…` です。ユーザーIDを載せません
- 知らせは「[お知らせ: 本人が画面で…]」の形です。トークの切り替えの表示のボタンでの取り消しだけなら「本人がトークの表示のボタンで…」です。
  扱いの決まりは事業者の Prompt にあります
- 履歴書を消すときは、会話で保存した内容(経験など)は残ると確認の文言で伝えます。消すものが無ければ会話を閉じません
- 雇用区分の「記録ごと消す」は、切り替えの記録をすべて消して未定に戻します(確認つき)。直前の切り替えを戻す「取り消し」とは別です
- 職歴カード(正社員のヒアリングで保存した `career_profile`)は、保存したものがあるときだけ「職歴カード」の枠に出します。
  今のあなたに近いの(segment)、segment だけの問いの答え、カードごとの 3 つの欄を、1 行ずつ直す・消すができます(segment は消すだけ)。
  消した欄は、次の正社員の相談でまた聞きます。正社員の条件の項目(なぜ今、次にやりたいこと、人と働く形)は、区分が正社員か値があるときだけ出します

切り替えの表示:

- 区分が切り替わったターンは、返信の前に「正社員の相談に切り替えました [アルバイトで探す]」のような表示を出します。元は事業者の記録(`track_switch`)です
- ボタンは `POST /api/talk/track/undo`(本文は `{"user_id": ..., "id": 切り替えの記録の id}`)です。根拠を「(トークの切り替えの表示のボタンで、本人が取り消した)」として取り消しを記録します。
  LLM もターンも使いません。後に別の切り替えがある、取り消し済み、記録ごと消したときは 409 です
- 次の本人のターンの前に知らせを渡し、エージェントは事業者の要約を読み直して、戻した区分で続けます
- 再読み込みしても、表示の状態(取り消せる、取り消した)は事業者の記録から描き直します

履歴書のアップロード(4.3 の画面の側):

- 本人の側にファイルの吹き出し「履歴書(PDF)」を出し、エージェントの側は「入力中」にします
- 確認の吹き出しは要点だけです。職歴、スキル、資格を最大 3 件ずつ、吹き出しは 80 字以内です(`resume_confirm.py`)。全文は「読み取り結果を見る」(`GET /liff/resume`)で見せます
- 後で別の履歴書をアップロードしたら、古いリンクは新しい結果を開かずに、置き換わったことを伝えます
- 定型文を本人の発言として送ることはしません。再読み込みで描き直すときも、ファイルの吹き出し、確認、次の 1 問の順です

音声相談のシート(4.4 の画面の側):

- トークの上に重ねるシートで話し、タブはまたぎません。マイクの許可、「接続中」「聞いています」「あなたが話しています」「考えています」
  「アドバイザーが話しています」の状態と、「面談を終える」があります
- 相談が終わるとシートが閉じ、同じトークにエージェントの返信として「音声で話した内容のまとめ」、求人カード、「履歴書の下書きを見る」
  (正社員の相談なら「職務経歴書の下書きを見る」)が続きます。システム通知のラベルは出しません。会話に入るので、再読み込みしても残ります
- まとめは、本人が話した希望(事業者に保存したのと同じ項目。個人情報らしい値は捨てる)からコードで作ります(`voice_reply.py`、吹き出しは 80 字以内)
- 次のトークの会話では、エージェントがそれを事業者の要約から読んで、確認形で 1 回だけ触れます。聞き直しません
- 通話中に × を押すと確認を出します。結果が届く前に閉じたら、次の発言とアップロードの前に履歴を読み直して結果を描きます。
  閉じてから 2 分を過ぎたら読み直しをやめます。後で届いた結果は、開き直せば出ます
- 「面談を終える」から 2 分たっても届かなければ、× で閉じてよいと案内します
- 画面の証跡(LiveKit のライブラリを代役にして、結果の受け取りからトークへの描画までを通した写真)は、旧い名前が写っていたので消しました(task 424)。
  通した流れは `tests/test_talk_actions.py` の `test_voice_sheet_closes_and_the_result_continues_the_same_talk` にあります

利用規約とプライバシーポリシー(task 207。原文と版の決まりは [docs/legal/README.md](../legal/README.md)):

- 原文は `docs/legal/terms.md` と `docs/legal/privacy-policy.md` だけです。`GET /legal/terms`、`GET /legal/privacy` は、`legal.page` が原文を HTML にして出します。
  原文どうしのリンクは画面の URL に、http(s) のリンクは別のタブに、ほかの相対パスは文字にします。原文の mtime が変わったら描き直します
- Docker の image には `docs/` のうち `docs/legal/` だけを入れます(`.dockerignore`)
- 開ける所: トーク画面のヘッダーの下の 1 行(テスト用の公開で、求人は架空のデモだという文と、2 つのリンク)、LIFF 画面の下(`_page` の `legal_links`。
  殻、読み取り結果、下書き、応募フォーム、履歴書の読み込み、マイクの確認)、LINE の音声相談の画面の下、アーケードのハブの下。
  どれも別のタブで開き、開いている画面を離れません。事業者のログインと偽物の LINE の画面は aica ではない役なので置きません
- 版は `legal.TERMS_VERSION`、`legal.PRIVACY_VERSION`(今はどちらも 1.0)で、原文の「版」の行と同じです。同意の記録(個人情報の task 8/12)はこの値を残し、
  版が上がったら同意を取り直します
- 応募フォームの続き(`/liff/apply`、`/liff/line/apply`)は体験の画面です。架空の求人であることと「本物の情報は入れないでください」を出し、
  欄には `DEMO_FORM_VALUES` の架空の値(氏名は「山田 太郎」など。無い項目は「架空の値」)を入れておきます。送ると「応募の体験を終えました」と出します

開発者画面(`/dev`。評価と説明のため。3 列。合言葉などの制限は無い):

- 左: シナリオを選ぶ(1 通目の出どころ、つまり挨拶(初回訪問、再訪)と事業者のプッシュでまとめた一覧)、事業者から見た状態
  (状況、応募、保存、「本人の希望」、「会話の結果」)、やり直す(このシナリオを最初から)
- 中央: トーク。求人カードは Flex Message 風で、アルバイト・パートは時給と勤務時間、正社員は年収か月給の幅と働き方と休日、
  ほかに駅、おすすめの理由、「詳しく見る」「保存」を出します。LIFF のボタンを押すと応募フォームの LIFF 画面(モック)が開き、送信すると応募済みになります
- 右: 構成図と、このターンの処理の流れ(HLD の 4.1)です。構成図の動いている部分を光らせます
- 音声相談の結果は、左の「本人の希望」「会話の結果」(画面の見出し)にも出ます

レジュメ・アーケード(`/liff/arcade`。決めたことは [PRD](../prd/resume-arcade.md)):

- ファイルは `line_runtime/static/arcade/` にあります。元は claude.ai の Artifact(doctype、html、head、body が無い形)で、
  aica では普通の HTML(`<!doctype html>`、`lang="ja"`、charset、viewport)にしました。`window.claude` は使いません
- 残りの 6 本は簡易分析だけで動き、「オフライン：AIを使わない簡易分析」と出します。ダウンロードのボタンは外し、「Markdownでコピー」を残しました
- ハブ(`resume-arcade.html`)は、`GAMES` のうち `shipped` の 2 本(`the-case-of-you`、`harvest-of-work`)だけを `/liff/arcade/<slug>` のリンクで出します。
  サーバーの `ARCADE_SHIPPED` と同じ 2 本です。残りの 6 本は開発者画面の左の「レジュメ・アーケード」からだけ開けます
- 共通部品 `arcade-ja.js` は DOM を使わず、ブラウザでは `window.ArcadeJa`、node では `require()` で読みます。中身は
  `clean`(NFKC)、`findMetric`(範囲、単位つきの数、漢数字、順位。年と日付は数えない。`bareNumbers: false` で単位の無い数を数えない)、
  `isVague`(日本語は字数、英語は語の数。数字が要るかは `metric` で選ぶ)、`sentences`(「。」で分ける)、`trimTo`、
  `plainEnding` と `plainLine`(です・ます調を言い切りに)、数字の空欄(`PLACEHOLDER` など)、`resumeMarkdown`(職務経歴書の Markdown)です。
  ゲームの中身(証人、台詞、強みの分け方)はゲームの側に残します。あなたという事件と仕事の収穫だけが使い、残りの 6 本は自分の写しを持ったままです
- 氏名と連絡先の欄はありません。`resumeMarkdown` は、いつも `# [氏名]` と `[メール] · [電話] · [居住地] · [リンク]` で始めます
- あなたという事件: ライバル(弱み)は「任意」です。進み具合はライバル以外の証人で数え、各職場で書類の行が 2 行になったら、
  「次にやること」と「次の証人」のボタンは「事件を閉じる」を案内します(`nextWitness`)
- 仕事の収穫: 案内の部品を足しました。「次にやること」(`nextAction`。ボタンで歩いて、その場所の話を始める)、進み具合(`farmStats`。
  具体的な答えが 1 つある思い出を書類の 1 行と数え、目安は各職場 2 行)、「聞かれていること」(`PLAIN_ASK`)、答えを書いている間のチェックと
  1 行の見本(`answerChecks`、`previewLine`)、いつでも開ける「下書き」です
- 答えと進み具合は、そのブラウザの localStorage にだけ残ります(あなたという事件は `theCaseOfYou.v1.*`。仕事の収穫は見本の人物では残さない)
- LINE のアプリ(task 219): `window.AICA_LIFF` があれば、`arcade-ai.js` は `/api/liff/arcade/…` を呼び、保存の本文に `liff.getIDToken()` を足します
  (`liff.init` は 1 回だけ)。401 なら、ID トークンで `POST /api/liff/session` を 1 回だけ呼び直してから送り直します。
  仕事の収穫の「トークに戻る」は、LINE のアプリでは `liff.closeWindow()` にします
- AI(task 188): 2 本は `arcade-ai.js` の `ArcadeAI(game)` で API を呼びます。自分の事件(畑)を新しく始めたときだけ `start()` で
  遊びの番号をもらい、進み具合と一緒に `S.play`(`{id, ai, documentKind, track}`)として残します。続きを開いたときは呼び直しません。
  `aiOn()` は、本人の遊び(見本の人物ではない)で `S.play.ai` のときだけ真です。`call(play, stage, data)` が投げる `code` は
  `not_granted`(この遊びでは AI を使えない。`S.play.ai` を偽にする)、`rate_limited`(回数)、`error`(その段だけ簡易分析)、`cancelled` です。
  流れの途中の文字は受け取らず、待つ間はいつもの「考えている」表示を出します。指示の文は画面に置きません(`resume_arcade/prompts.py`)
- まとめで送るのは書類の行です。あなたという事件は証拠のカード(`lineData`)、仕事の収穫は作物ごとの `bulletFor` の行と引用と数字です。
  合計が 4,000 字を超えるときは、行の多い職場から後の行を外します(`verdictData`、`finalData`)
- 書類の画面に「プロフィールに保存」を出します(番号があるときだけ)。雇用区分が未定なら書類の種類を選ぶ欄を出します。保存したら
  「下書きを見る」と、このブラウザの答えを消すかを聞きます。`resumeMarkdown` は自己PR(`selfPr`)があれば `## 自己PR` を出します
- 書類の種類(`docKind()`)が履歴書のときだけ、書類に自己PR を入れます。AI の自己PR が無ければ(簡易分析、AI の失敗)、
  `selfPrOffline` が本人の行を 2 つまで引いた、です・ます調の簡易の自己PR を作ります(行が無ければ見える空欄)。未定の本人が種類を
  選び直すと、`withSelfPr` が書類の `## 自己PR` の節を足し外しします(本人が直した書類も、その節だけを変えます)
- 履歴書の読み取り結果があれば、あなたという事件は `start()` が返す職歴を職場の初期値にします

### 4.11 LINE のトーク(`POST /line/webhook`)

LINE 公式アカウント(Messaging API)は 2 つ目のチャネルです(HLD の 4.8)。口は `server.line_webhook`、部品は
`line_runtime/line_channel.py` です。LINE の SDK は使わず、HTTP はすでに入っている `httpx` で呼びます。

受け付け(`line_webhook`。応答の前):

1. `LINE_CHANNEL_SECRET` と `LINE_CHANNEL_ACCESS_TOKEN` の両方が無ければ 404(`line_channel.configured`)。リクエストのたびに環境変数を読みます
2. 本文をそのまま読み、`X-Line-Signature` を確かめます。合わなければ 400 で、本文の JSON も読みません
3. `events` のうち、答えるもの(`_line_kind`)だけを残します。1 対 1 のトーク(`source.type == "user"`)の、
   空白だけでないテキストのメッセージ(`message`、`message.type == "text"`)と友だち追加(`follow`)と、アカウント連携の結果
   (`accountLink`。4.12)と、「データを消す」の確かめの postback(`forget_postback` が読めるデータだけ。4.6)です。テキストが `LINK_TEXT`
   (「アカウント連携」)か `UNLINK_TEXT`(「連携解除」)なら `link` と `unlink`、`VIEW_DATA_TEXT`(「データを見る」)か `FORGET_DATA_TEXT`
   (「データを消す」)なら `view_data` と `forget_data` です(前後の空白は見ない)。使い始める同意のクイックリプライの postback
   (`consent_postback` が読めるデータ)は `consent` です。スタンプ(`message.type == "sticker"`)は、会話の層の版(正社員の c2)の相談の間だけ
   `sticker` にし、「[スタンプ]」の文の発言としてハーネスに渡します(ほかのときは答えません)。友だち解除(`unfollow`)には答えません(下)。
   `mode` が `standby`(ほかのチャネルが応答を受け持っている間)のイベントには答えません
4. `webhookEventId` を `SeenEvents.first_time` に渡し、受けたことがあれば捨てます。処理の前に覚えるので、処理の途中に届いた再送も捨てます。
   ID は `data/line_events.json` に直近 2,000 件を置き、再起動しても覚えています(`deliveryContext.isRedelivery` の値は見ません。同じ ID かどうかだけで決めます)。
   ファイルは一時ファイルから置き換えます。壊れていたら警告のログを出し、空から始めます(Web サーバーの起動は止めません)
5. 残ったイベントを `BackgroundTasks` に渡し、すぐ 200 を返します。LLM が遅くても、LINE が待ちきれずに再送しないためです

処理(`_line_handle`。応答の後):

- イベントを LINE の userId ごとに分け、人どうしは並べて、1 人のイベントは届いた順に進めます。別々の webhook で届いた同じ人の
  イベントも、LINE のユーザーごとの `asyncio.Lock`(`app.state.line_locks`)で届いた順に 1 つずつ進めます。入力中の表示を待つ間に、
  後の発言が先にターンへ入らないためです
- `LineApi.loading` で「入力中」の表示(60 秒。返信を送ると消える)を出してから、ターンを進めます
- ユーザーIDは `line_user(userId)` = `"l-" + HMAC-SHA256(AICA_ID_KEY, userId)` の先頭 16 桁です([ADR-0008](../adr/0008-keyed-line-user-id.md))。
  鍵は aica 専用の `AICA_ID_KEY`(32 バイト以上)で、鍵を知らなければ userId から `l-…` を作れません。チャネルシークレットは鍵に
  使いません(作り直すと全員の ID が変わるため)。LINE の設定があるのに鍵が無い、短いときは、`lifespan` の `check_id_key` で起動を
  止めます。鍵を変えると全員の ID が変わり、それまでのデータとつながりません。LINE の userId は宛先にだけ使い、会話、事業者の状態、費用台帳、ログには渡しません
- 1 件ごとに返すメッセージは `_line_messages` が決めます。`account_link`、`link`、`unlink` は 4.12、`view_data`、`forget_data`、
  `forget_confirm`、`forget_cancel` は `_line_data`(下と 4.6)で、どれも LLM を使わず、ターン数も数えません
- 使い始める同意(下の「同意」)がまだなら、友だち追加、テキスト、`link` には、ターンに流さず `_line_consent_ask` を返します
- ターンは Web と同じ `turn.accept` と `turn.reply_of` です(`_line_turn`)。`TurnDeps.ip` は None で、IP ごとの上限は見ません。
  発言の電話、メール、住所らしい所は Web と同じく `accept` で伏せます。本人の文は LINE のトークに残るので、伏せたことの知らせは出しません
  - テキスト: イベント `message`、`thread` は None(stale の照合はしない)。`user_lock` の中で `rt.conversation` を読み、
    `talk_continues`(Web のトーク画面を開いたときと同じ関数と `TALK_RESUME_WINDOW`。4.2)が真なら今の会話に続けます。
    偽なら(最後のやりとりから 30 分を超えた、返信のある会話がまだ無い)、`turn.accept` に `new_conversation=True` を渡し、
    本人の発言から新しい会話を始めます。入口は A で、挨拶は挟みません(理由は HLD の 4.8)。最初に事業者の要約を読むので、
    保存した希望と相談のまとめは新しい会話にも渡ります。プロフィールの変更の知らせ(`profile_notice`)は渡さず、返ったら渡し終えた扱いです。
    30 分を超えていても、発言が今の会話で最後に出した問いのボタンの答えなら(`turn.answers_last_question`。`line_channel.answer_buttons` の文と一致し、
    最後のやりとりから `turn.BUTTON_RESUME_WINDOW`(`purge.CONVERSATION_TTL`。30 日)以内)、今の会話に続けます(設計メモ conversation-layer.md §4.16)。
    ただし新しい会話を始めるときに、同意の後の挨拶がまだ返っていなければ(`logic.greeting_due`)、テキストは友だち追加と同じ
    挨拶のターンにします(下の「同意」)
  - 友だち追加: イベントは `logic.talk_entry`(開いた記録が無ければ `visit`、あれば `revisit`)。挨拶が返り、上限の案内でなければ
    `logic.record_talk_open` で記録します(ブロックを解いてもう一度友だち追加すると再訪)
  - ターンの途中の失敗(`BadTurn`、`TurnFailed`、ほかの例外)と、LINE のメッセージにする途中の失敗は `FAILED_TEXT` を返します
- 返信は `to_messages` で LINE のメッセージにし、`LineApi.send` で返信トークで返します。push で返すのは、届いていないと分かったとき
  だけです。返信トークを断られた(期限切れなど、HTTP のエラー)ときと、つながらなかったときです。送った後に応答が来なかった
  (届いたかもしれない)ときは、2 回届かないように送り直しません
- push も LINE に断られたら(メッセージの形が違うなど)、`FAILED_TEXT` だけを push します

返信の形(`to_messages`。`render` の結果と、上限の案内 `limit_reply` を同じに扱う):

| `render` の項目 | LINE のメッセージ |
|---|---|
| `bubbles` | 1 つずつテキスト |
| `actions` | LINE で使えるもの(`liff_features`)なら、LIFF 画面への URI のボタン(`LIFF_ACTIONS`: `resume_upload` →「履歴書を読み込む」`https://liff.line.me/<LIFF ID>/resume/upload`、`voice_consult` →「音声で相談する」`…/voice`。絵文字は付けない)を、`buttons` のボタンの前に置く(挨拶の入口がリッチメニューと同じ「音声で相談する」「履歴書を読み込む」「ゲームで書類を作る」の順になる。2026-10-26 までは後ろだった)。使えなければ `ACTION_NOTES` の文をテキストで足す(LIFF の設定が無いときの守り) |
| `cards` | Flex Message の carousel(1 枚 1 求人)。中身は Web の求人カードと同じ項目で、ボタンは Web と同じ文を本人の発言として送る(「詳しく見る」「保存」) |
| `progress` | アルバイト・パートの相談(ハーネス)の、プロフィールが育つのを見せる部品(`progress_ui.build`)。`flex` があれば、吹き出しの後ろに Flex を 1 つ(写しを送る)。Flex を切った形(`flex` が None)なら、`text` を最後の吹き出しの最後の行に足す |
| `buttons` | `/liff/` で始まるものだけ、URI のボタン。LIFF の設定があり、`LIFF_PAGES`(`/liff/line` の下にもある画面)かレジュメ・アーケード(`/liff/arcade…`)なら LIFF URL(`liff_url_of`。`https://liff.line.me/<LIFF ID>/` + `/liff/` より後)、ほかは `AICA_PUBLIC_URL` + パス。どちらにもできなければ出さない(警告のログ)。レジュメ・アーケードは LIFF URL にできなければ出さない(公開 URL では本人にならない) |
| `quick_replies` | 最後のメッセージのクイックリプライ(ラベルは 20 字で切る) |

- 挨拶のターン(引数 `greeting` が `visit` か `revisit`)で、ボタンがあり、求人が無く、吹き出しが 2 つ以上なら、吹き出しの 1 つをボタンの Flex の見出し(`header`)と `altText` にします(`GREETING_HEADINGS`)。
  初回訪問は最後の吹き出し(問い)を見出しにし、問いとその答えの入口のボタンが 1 つのメッセージになります。再訪は最初の吹き出し(挨拶と勧めの 1 文)を見出しにして
  ボタンの Flex を先に置き、確認の 1 問を最後のメッセージに残します(確認の 1 問の答えはボタンではないため)。どちらも挨拶が 2 通になります。
  ほかの返信(同じ会話の後のターンの経験を聞く 1 問など)は見出しにしません。挨拶のターンかどうかは `server._line_turn` が受け付けたターンの種類(`greet`)と入口で決めて渡します。
  `render` の `entry` は会話の入口で、同じ会話の後のターンでも同じなので使いません(`docs/design/line-sim-scenarios.md` の 12 章)
- 1 回に送るのは 5 つまで(`MAX_MESSAGES`)です。超えるときは、Flex を残し、テキストを後ろから 1 つにまとめます(空行で区切る)
- 空か空白だけの吹き出し、クイックリプライ、ボタンのラベルは除きます。LINE は空の文言を断り、そのメッセージ全体が届かなくなるからです。
  `AICA_PUBLIC_URL` が `https://` か `http://` で始まらなければ、リンクは出しません。送るものが何も残らなければ `FAILED_TEXT` を送ります
- `track_switch`(雇用区分の切り替えの表示)、`unknown_job_ids`、`tools` は LINE には出しません
- LIFF の設定が無いときの LIFF 画面は Cookie の匿名ユーザーIDで本人を決めるので、LINE のユーザーが開いても本人の画面になりません(HLD の 4.8)

同意(`_line_consent_ask`、`_line_consent`。[個人情報の設計メモ](../design/privacy.md) の 3.6、HLD の 6 章「同意」):

- LINE には同意の画面が無いので、友だち追加の挨拶の代わりに、要点(`consent.line_text`。消し方の行は「データを消す」)と、規約とポリシーの
  URL(`AICA_PUBLIC_URL` + `/legal/terms`、`/legal/privacy`。公開 URL が無ければ URL を付けず、警告のログ)を 1 つのテキストで返し、
  クイックリプライ「同意して始める」を付けます(`consent_messages`)。postback のデータは `aica-consent=<版の tag>` で、押した文がトークに出ます
- 同意の前のテキストと「アカウント連携」にも同じものを返します。発言はターンに流さず、会話にも事業者の状態にも残しません。
  「同意して始める」と文で送っても同意になりません(postback だけ)。「データを見る」「データを消す」「連携解除」は同意の前もできます
- 押されたら(`consent`)、postback の版が今の版なら `consents.terms` に記録し、`logic.await_greeting` で挨拶を待つ印
  (`greeting_due`)を付けてから、友だち追加と同じ挨拶のターン(`_line_turn(uid, "follow")`)を返します。版が違えば記録せず、
  `consent.STALE` を前に付けて示し直します
- 挨拶が返ったら(`_line_turn` の `record_talk_open`)、印を外します。挨拶が失敗した(LLM の例外で `FAILED_TEXT`)、上限で返らなかった
  ときは印が残り、次のテキストは本人の発言のターンにせず、挨拶のターン(`follow`)にします(`_line_turn`。書いた文は会話に入れません)。
  入口 A の会話にしないためです(task 232)。今の会話に続けるとき(30 分以内に返信のある会話。リッチメニューから履歴書を読み込んだ後など)は、
  会話を切らないよう、今までどおり発言のターンにします
- 「同意して始める」と同じ文のテキスト(前後の空白は除く)は、`_line_kind` が `consent` にします。会話に本人の発言として入れません。
  同意の前は同意の要点を示し直し、同意の後は postback と同じに扱います
- もう同意している人の `consent`(前のボタンの押し直し、その文)には、挨拶のターンを返します(事業者が決める初回訪問か再訪)。
  ただし印が無く、今の会話が返った挨拶だけで続いているとき(`_just_greeted`。挨拶の直後の二度押し)は、何も返しません
- LIFF 画面の履歴書と音声は、使う直前に同意を取ります。履歴書の画面は、同意がまだなら同意の文と「同意してファイルを選ぶ」を出し、
  ファイルを選ぶ欄を隠します。押すと `POST /api/liff/consent` で記録して欄を出します。音声相談の画面は `talk-core.js` の `ask` で、
  シートを開く前に同意の画面を出します(`consentApi: "/api/liff/consent"`)
- リッチメニューから LIFF 画面を、使い始める同意の前に開いた人には、その画面で同意を取ります(task 239。トークに戻らせない)。
  文言と版は `consent.texts("line")` と `consent.tag()` で、トークと同じ要点と、規約とポリシーのリンクと「同意して始める」です
  - 音声相談(`_liff_voice_page`): 開いたその場で `talk.openVoice()` を呼び、`ask(["terms", "voice"])` が、まだの同意を 1 つの同意の
    画面(`.consent-box[data-kind="terms voice"]`)にまとめます。1 回押すと `{kind: "terms", also: "voice"}` で両方を記録し、
    そのままシートを開きます。「やめる」なら何も記録せず、「音声相談を始める」を押すか開き直すと、また同意の画面を出します
  - 履歴書(`_liff_upload_page`): まだの同意(`terms`、`resume`)を `_consent_html(*kinds)` で 1 つの枠に続けて示し、ボタンは
    「同意してファイルを選ぶ」の 1 つです。押すと `LIFF_AGREE_JS` の `liffAgree` が 1 回で記録して、ファイルを選ぶ欄を出します
  - ゲーム(`liff_line_arcade`、`liff_line_arcade_game` の `ARCADE_SHIPPED`): ハブかゲームの代わりに `_liff_terms_page` を返し、
    押したら記録して同じ URL を開き直します(今度はハブかゲーム。AI と保存が使える)。ほかのゲームは AI も本人のデータも使わないので、そのまま開きます
  - 記録したら `logic.await_greeting` で挨拶を待つ印を付けます(トークの同意と同じ)。トークでは同意を求め直さず、次の新しい会話を
    挨拶のターンから始めます(上の `_line_turn`)。同意の直後に挨拶を push はしません(音声相談のまとめや履歴書の続きの push と混ざらないように)。
    画面の操作の続き(履歴書の続きなど)が先にトークに届いて会話が続いているときは、上の決まりどおりその会話に続けます。
    その会話で本人の発言に返したら、印を外します(`logic.skip_greeting`。再訪にはしない)。外さないと、後の日の新しい会話で、
    本人の発言が初回訪問の挨拶に替わってしまうためです(トークで同意した後も同じ)
  - 押さずに閉じた人には使わせず、何も記録しません。API も今までどおり断ります(`_require_consent` の `consent.MISSING_LINE_TERMS`、
    `/api/liff/arcade/start` の番号なし)

本人が見る、消す(`_line_data`。[個人情報の設計メモ](../design/privacy.md) の 3.7):

- 「データを見る」: `user_lock` の中で、プロフィール画面と同じ `_profile_view(l-…)` と、会話があるか(`current_thread` が 1 以上)を読み、
  `data_view_messages` でテキストにします。区分けは、雇用区分(切り替えの記録と根拠の発言つき)、目的、希望、経歴、相談のまとめ、
  履歴書の読み取り結果(トークの確認と同じ要点)、音声相談の下書き、ゲームで作った下書き、保存した求人、応募した求人、事業者の会員との連携、会話です。
  値の無い項目は出さず、無い区分けは「なし」です。1 つ 5,000 字(UTF-16 の単位で数える)まで、5 つまでのテキストに詰めます。
  収まらなければ、どの区分けも落とさずに、区分けごとの行の数を 20、10、5、3 と減らし、残りは「ほか N 件」と書きます(1 行も UTF-16 の単位で 200 まで。絵文字は割らずに切ります)。
  LINE の userId と `l-…` は出しません。
  見るだけでは事業者の状態にユーザーを作りません。この返事を、LINE の人の書き出し(開示)とします
- 「データを消す」: 4.6 の終わり
- 友だち解除(`unfollow`。ブロック): 受けても何もしません(`_line_kind` が None)。データは消さず、もう一度友だち追加すると再訪として
  前の続きから使えます。間違えて押すこともあるからです。使われなくなったユーザーは、期間で消す掃除(設計メモの 3.3。
  まだ入っていない)に任せます

LIFF 画面を LINE の本人で開く(`/liff/line/…`、task 203。流れは HLD の 4.8):

- 設定は `LINE_LIFF_ID` と `LINE_LIFF_CHANNEL_ID` の両方です(`liff_configured`。リクエストのたびに環境変数を読む。チャネル ID は前の名前の
  `LINE_LOGIN_CHANNEL_ID` も読み、両方が違えば新しい名前を使って警告のログを出す。`login_channel_id`)。片方だけなら使わず、
  起動のときに警告のログを出します。両方あるのに `AICA_ID_KEY` が無い、短いときは `check_id_key` で起動を止めます
- 殻(`_liff_shell`)は LIFF SDK(`https://static.line-scdn.net/liff/edge/2/sdk.js`)を読み、`liff.init({ liffId, withLoginOnExternalBrowser: true })`
  の後、`liff.getIDToken()` を `POST /api/liff/session` に送って、通れば同じ URL を読み直します。URL に `liff.state` があるときは、
  `liff.init` が本来の画面へ送るので何もしません。ログインしていなければ `liff.login`。読み直しても殻に戻ったとき(Cookie が付かない)は、
  10 秒以内の 2 回目で止めます(`sessionStorage`。`liff.login` から戻ってもログインしていないときも同じ)。`liff.state` があるのに 10 秒で送られなければ止めます。どの失敗も「LINE で本人を確かめられませんでした」と出して止まります
- `LineLogin.verify`: `POST https://api.line.me/oauth2/v2.1/verify` に `id_token` と `client_id`(`login_channel_id()`)をフォームで送ります。
  200 でも、`iss` が `https://access.line.me`、`aud` がチャネル ID、`exp` が今より後、`sub` が `U` + 32 桁 hex でなければ None です。
  断られた(400)、つながらない(10 秒で打ち切り)ときも None です。トークンが 4,096 字を超えたら LINE に送りません。トークンと `sub` はログに出しません
- 本人は `line_user(sub)` で、webhook のトークと同じ関数です。Cookie `aica_liff` の値は `l-….<期限の UNIX 秒>.<HMAC-SHA256>` で、
  鍵は `HMAC-SHA256(AICA_ID_KEY, "aica-liff-session")` です(`liff_session`、`liff_session_user`)。値の期限は 1 時間(`LIFF_SESSION_SECONDS`)で、
  Cookie は `Max-Age` の無い、ブラウザを閉じたら消えるものです。HttpOnly、Secure、SameSite=Lax です。LIFF のエンドポイント URL は https だけなので Secure にしています
- `POST /api/liff/session` は `Content-Type: application/json` でなければ 415 です(本文の無い型や `text/plain` は、ほかのサイトから事前の確認なしに送れるため)
- 中身は Web の画面と同じ関数(`_resume_page`、`_voice_draft_page`、`_apply_form_page`、`_apply_submit`)が作ります
- リッチメニューから開く最初の画面(`_liff_voice_page`、`_liff_upload_page`)と、3 つの画面の同意の画面
  (`_liff_terms_page`、`_consent_html` の `.lf-btn`)と殻(`_liff_shell`)は、1 つの枠 `_liff_frame` と共通の CSS `LIFF_CSS` で出します
  (task 241)。上に aica の名前の帯、下に `legal.footer_html`。`_page` の `site`(「(LIFF・事業者の画面)」など)は出しません。
  最初の画面は `_liff_intro` の、見出しと何ができるか(1 行)、箇条書き(3 点ほど)の下に、押すボタンを 1 つ置きます。
  ゲームの一覧は、同意の後は Web と同じピクセルアートのハブ(`resume-arcade.html`)です(ゲームの雰囲気を残すため。2026-10-26)。履歴書のファイルを選ぶ欄は、透明にした `<input type="file">` を大きな枠(`.lf-pick`)に重ね、
  選んだファイルの名前を出します。ボタンの緑は白い文字との対比のため濃い緑(`--lf-btn`)で、LINE の緑は飾りにだけ使います。
  読み取り結果、下書き、応募フォーム、401 の画面(`_liff_unauthorized`)は、まだ `_page` の枠です

LINE のトークから LIFF 画面で使う操作(task 204。流れは HLD の 4.8):

| ルート | 中身 |
|---|---|
| `GET /liff/line/voice` | 音声相談の画面(`_liff_voice_page`)。`talk-core.js` の `createTalk` を、`voiceApi`(`/api/liff/voice/…`、`extra` で `liff.getIDToken()` を足す)と `onVoiceClosed` つきで使う |
| `GET /liff/line/resume/upload` | 履歴書の読み込みの画面(`_liff_upload_page`)。ファイルと `user_id` と `liff.getIDToken()` をフォームで送る |
| `GET /liff/line/arcade` | ゲームの一覧(`liff_line_arcade` → `liff_arcade`)。Web と同じハブの HTML(`resume-arcade.html`)。リンクは場所を見て `/liff/line/arcade/{game}` にする(task 204)。使い始める同意の前なら、代わりに同意の画面(`_liff_terms_page`。案内は `_liff_arcade_intro`。task 239、241) |
| `GET /liff/line/arcade/{game}` | Web と同じゲームの HTML(`liff_line_arcade_game`。`ARCADE_SHIPPED` 以外は `liff_arcade_game`)。`ARCADE_SHIPPED` の 2 本は、使い始める同意の前なら代わりに同意の画面(`_liff_terms_page`)。同意の後は `</head>` の前に LIFF SDK と `window.AICA_LIFF = {liffId}` を入れて返す(task 219) |
| `GET /liff/line/arcade/draft`、`POST /liff/line/arcade/draft` | ゲームで作った下書きの画面と、直した書類の保存(`_arcade_draft_page`、`_arcade_draft_edit`。Web と同じ。フォームの送り先は `/liff/line/arcade/draft`)。本人が無ければ GET は殻、POST は 401。`{game}` より先に登録する |
| `POST /api/liff/arcade/start`、`/ai` | Web の `/api/arcade/start`、`/ai` と同じ(`_arcade_start`、`_arcade_ai`)。本人は Cookie `aica_liff`(無ければ 401)。`scenario_user` は見ない。会話数は IP を数えない(`_arcade_start(user, game, None)`)。使い始める同意(LINE のトークか、ハブとゲームの同意の画面で取る)がまだなら、Web と同じく番号なし(`play: null`)の 200 と、LLM を呼ばない `/ai` |
| `POST /api/liff/arcade/save` | 本文は Web の `/api/arcade/save` に `id_token` を足したもの。`_arcade_save`(Web と同じ決まり。403、400 なら LINE に確かめに行かない)→ 今の会話に返信を足す → Messaging API の設定があれば ID トークンを確かめ、`line_user(sub)` が本人なら宛先にする。宛先があり、その日の知らせが 3 通(`ARCADE_DAILY_PUSHES`。`quota.json` の `arcade_line_push`)に達していなければ、応答の後に `_line_push` で同じ返信(`arcade_reply`)を 1 回 push(`line`)。宛先が無くても、上限でも保存はする。`view_url` は `/liff/line/arcade/draft?rid=…` |
| `POST /api/liff/voice/start` | `{user_id, id_token}`。`_liff_api_user`(Cookie `aica_liff` が無ければ 401、本文のユーザーが違えば 403)→ LiveKit の設定(無ければ 503)→ `_liff_sub`(ID トークンを確かめ、`line_user(sub)` が本人でなければ 401)→ `_voice_token`(Web と同じ。会話数 1、IP は数えない)。部屋 → `(sub, 時刻)` を `app.state.line_voice_rooms` に覚える(1 時間より古いものは、始めるときと結果が届くときに捨てる。`_forget_old_voice_rooms`) |
| `POST /api/liff/voice/wait` | Web の `/api/voice/wait` と同じ(`_voice_wait`)。返信のボタンの URL は `/liff/line/…` にする(`_liff_reply`) |
| `POST /api/liff/resume/upload` | フォームの `user_id`、`id_token`、`file`。本人と `sub` を確かめてから `_read_resume`(Web の `/api/resume/upload` と同じ。会話数 1)。応答の後に `_line_upload_turn` |

- `POST /api/voice/result` は、結果を記録してから部屋を `line_voice_rooms` から取り出し(`_line_voice_to`。同じ部屋の 2 回目は push しない)、`line_user(sub)` が結果のユーザーで、
  Messaging API の設定があれば、応答の後に `_line_push` で同じ返信(`voice_reply`)を push します(`out["line"]`)
- `_line_upload_turn` は、その人の `line_locks` の中で、入力中の表示 → `_line_turn(uid, "upload")`(`resume_upload` のターン。LINE の窓口)→
  読み取りの確認と「読み取り結果を見る」のボタンの後に続きの返信をつないで(`_joined`)、1 回の push で送ります。ターンが失敗したら、確認と `FAILED_TEXT` を送ります
- LINE の userId(`sub`)は `line_voice_rooms` と、応答の後の処理の引数にだけあり、保存もログもしません

リッチメニュー(`scripts/line_rich_menu.py`、task 220。手順は README の「LINE のリッチメニュー」):

- 人が回すスクリプトです。Web サーバーは何もしません(新しいイベントも口も無い)。`.env` は Web サーバーと同じものを読みます(`config.load_env`)
- ボタン(`items`): 音声相談(`liff_features` に `voice_consult` があるときだけ)、履歴書の読み込み、ゲーム、求人を探す。前の 3 つは URI のアクションで、
  トークのボタンと同じ LIFF URL(`liff_page_url(LIFF_ACTIONS[…][1])`、ゲームは `ARCADE_PATH` から作る `…/arcade`)。「求人を探す」は message のアクションで、
  押すとその文が本人の発言として webhook に届きます(ふつうのテキストのターン)。LIFF の設定が無ければ `RichMenuError` で止まり、何も作りません
- 本文(`menu_body`): 2500x843、`selected: true`(トークを開くとメニューが開いている)、名前 `aica-menu`、バーの文言「メニュー」。領域は横に等分します
- 画像(`render_image`): Pillow で PNG を描きます(緑の丸の絵、大きな文言、小さな文言。文言の大きさはどの列も同じ)。1MB を超えたら止めます。
  日本語のフォントは `FONT_CANDIDATES`(ヒラギノ、Noto Sans CJK)か `--font`
- 登録(`register`): `POST /v2/bot/richmenu/validate` → `GET /v2/bot/user/all/richmenu`(今の既定) → `POST /v2/bot/richmenu` →
  `POST https://api-data.line.me/v2/bot/richmenu/{id}/content` → `POST /v2/bot/user/all/richmenu/{id}`(既定)。`--replace` は既定にした後で、
  `GET /v2/bot/richmenu/list` から名前が `aica-menu` の前のもの(作ったばかりのものを除く)だけを `DELETE` します。途中で失敗しても前のメニューが出たままです。
  別のメニューが既定だったら、既定でなくなったことを出します(消さない)。LINE が断ったら、その本文の先頭 300 字を出して止まり、既定にはしません。トークンは出しません
- `--dry-run` は `data/richmenu/` に `richmenu.png` と `richmenu.json` を書くだけで、LINE を呼びません。テスト(`tests/test_rich_menu.py`)は
  `httpx.MockTransport` の偽物の LINE を使います

LIFF の中でマイクを試す画面(`/liff/line/mic-check`、task 205。手順は README の「LINE の中でマイクが使えるかを確かめる」):

- 音声相談を LINE から使えるかを決める前に、LIFF の画面の中でマイクと WebRTC が使えるかを人が実機で確かめるための画面です。
  本人のデータを読み書きしないので、本人を決めません(Cookie を発行も要求もしない)。LINE では `https://liff.line.me/<LIFF ID>/mic-check` で開きます
- 画面の部品は `static/mic-check.js` です。`liff.init({ liffId })`(外のブラウザでもログインを求めない)の後、`liff.getOS()`、`liff.isInClient()`、
  `liff.getLineVersion()`、`liff.getVersion()`、`liff.getContext().viewType` を出します。「マイクを試す」で
  `getUserMedia({ audio })` を呼び、許可されたら 5 秒、`AnalyserNode` で音の大きさの最大(0 から 1)を測ります。断られたら `NotAllowedError`、
  ほかの失敗はエラーの名前(`DOMException` の `name`、LIFF のエラーの `code`)を出します。`AudioContext` は押した操作の中で(`await` の前に)作り、
  その状態(`audio_state`)も記録します。`liff.init` と `AudioContext.resume()` は 5 秒まで待ち、止まっても結果を送ります(`liff.init` が止まったら `liff_error` は `Timeout`。後から通ったら、画面の結果は消さずに `Timeout` を「遅れて終わった」に替え、LIFF の環境と外のブラウザのボタンを出し直す。サーバーの記録は押したときの 1 回のまま)
- WebRTC は `RTCPeerConnection`(ICE のサーバーなし)にマイクの音を足して offer を作り、手元の ICE の候補を 3 秒まで数えます。どこにもつなぎません。
  LiveKit は音声相談と同じ `livekit-client` を読み、`isBrowserSupported()` を見ます。LiveKit の部屋にはつなぎません
- 結果は `POST /api/liff/mic-check` に 1 回だけ送り、サーバーは `line_runtime.mic_check` のログに `LIFF のマイクの確認: {…}` の 1 行を書きます。
  受ける項目は `MicCheckIn` に決めた分だけ(`extra="forbid"`)で、声や文字起こしを載せる項目はありません。本人と IP は書きません。
  Web サーバーはログの設定をしないので、このロガーだけ INFO を標準エラーに出す handler を持ちます
- LINE のアプリの中(`isInClient()`)で `liff.init` が通ったときだけ、「外のブラウザで同じ確認を開く」(`liff.openWindow({ url, external: true })`)を出します

### 4.12 LINE のアカウント連携

HLD の 4.10 の中身です。決定は [ADR-0007](../adr/0007-line-account-link-table.md) にあります。LINE の Messaging API の
アカウント連携の流れ(linkToken、サービスのログイン、nonce、accountLink の webhook)と同じ順に進めます。

```mermaid
sequenceDiagram
    autonumber
    actor U as 求職者(LINE アプリ)
    participant L as LINE プラットフォーム(テストでは fake_line.FakeLinePlatform)
    participant W as server.line_webhook と _line_messages
    participant D as server.provider_login(/provider/login)
    participant A as provider_mcp.accounts.Accounts
    participant BH as provider_mcp.behavior と profile
    participant T as 事業者のツール

    U->>L: 「アカウント連携」(LINK_TEXT)
    L->>W: POST /line/webhook(署名つき)
    W->>W: verify_signature、_line_kind → link
    W->>BH: provider_id(連携済みなら ALREADY_LINKED_TEXT で終わり)
    W->>L: LineApi.link_token: POST /v2/bot/user/{userId}/linkToken
    L-->>W: {"linkToken": …}(10 分、1 回だけ)
    W->>A: record_link_token(l-…, linkToken)(ハッシュで 10 分)
    W->>L: 返信: LINK_INTRO と、AICA_PUBLIC_URL/provider/login?linkToken=… のボタン
    U->>D: GET /provider/login?linkToken=…(フォーム)
    U->>D: POST /provider/login(login_id、password、linkToken)
    D->>A: login(失敗の数、ロック)
    alt ID かパスワードがちがう、ロック中
        D-->>U: 401 か 429(フォームをもう一度)
    else ログインできた
        D->>A: issue_nonce(provider_id, linkToken)(nonce の期限 10 分)
        D-->>U: 303 https://access.line.me/dialog/bot/accountLink?linkToken=…&nonce=…
    end
    U->>L: accountLink の画面を開く
    L->>W: POST /line/webhook: accountLink、link.result、link.nonce(署名つき)
    W->>W: _line_kind → account_link → account_link(l-…, link)
    alt result が ok
        W->>A: complete_link: nonce を使い終わりにし、期限と linkToken の持ち主を確かめ、links に書く
        W->>BH: profile.link_changed(つなげたら。次のターンの前にエージェントへ知らせる)
    else result が failed
        W->>A: burn_nonce
    end
    W->>L: 返信: LINKED_TEXT か LINK_FAILED_TEXT
    Note over T,A: 次のターンから behavior.provider_id(l-…)が会員の provider_id を返し、ツールはその会員の要約を読む
```

**事業者のログイン(`Accounts.login`)**

- パスワードは `pbkdf2_sha256$回数$塩$ハッシュ`(PBKDF2-SHA256、塩 16 バイト、20 万回)で持ちます。fixtures の会員のログインは
  `fixtures/provider_accounts.json` にあり、`data/provider_accounts.db` を初めて作るときに入れます
- まちがえた数はログインID ごとに `login_failures` に数えます。会員にいない ID も同じに数えます。`MAX_FAILURES`(5 回)に達したら
  `locked_until` を `LOCK`(15 分)後にします。ロックの間は、正しいパスワードでも `locked` です。ロックが明けたら数え直し、
  ログインできたら行を消します。最後の失敗から `LOCK` 過ぎた行は、次のログインのときに消します
- 同時に送られたログインでも上限を超えないように、ハッシュの計算の前に、トランザクションの中で失敗 1 回分を数えておきます。
  まちがえた数と計算中の数で `MAX_FAILURES` に達していたら、計算せずに `locked` です。計算の後は、トランザクションの中で
  ロックを確かめ直します。計算の間にほかの失敗でロックされていたら、正しいパスワードでも `locked` で、ロックも消しません
- 無いログインID は `bad` で、同じだけハッシュの計算をします(ID があるかを、答えの文、ロック、時間で知られないため)
- ハッシュの計算(1 回 20 ミリ秒ほど)はトランザクションの外でします。`provider_login` は `asyncio.to_thread` で呼び、ほかの要求を止めません

**nonce と linkToken(`Accounts.issue_nonce`、`record_link_token`、`complete_link`)**

- nonce は `secrets.token_urlsafe(32)`(43 字、256 ビット)です。表には sha256 のハッシュだけを、会員ID、linkToken のハッシュ、期限と一緒に置きます
- bot は、LINE からもらった linkToken を、だれ(aica のユーザーID)に出したかと一緒に 10 分覚えます(ハッシュ)
- `complete_link(user_id, nonce)` は `BEGIN IMMEDIATE` の 1 つのトランザクションで、次の順に確かめます。nonce が無い(`unknown`)、
  使い終わり(`used`)なら連携しません。それ以外は、ここで使い終わりにしてから、期限切れ(`expired`)、nonce の linkToken を bot が
  `user_id` に出していない(`other_token`)を確かめます。通ったら linkToken の記録を消し、`links` に書きます
- `link.result` が ok でない accountLink では、`burn_nonce` で nonce を使い終わりにします
- 偽物の LINE(`FakeLinePlatform.open_account_link`)は、知らない linkToken には webhook を送らず(None)、使い終わり、期限切れ、
  開いた人が linkToken のユーザーでないときは `result: failed` のイベントを作ります

**解除と、連携の表を直接書くところ**

- 「連携解除」(`UNLINK_TEXT`)と開発者画面の「連携を解除」は `server._unlink`(`Accounts.unlink`)です。`links` から外すだけで、
  `provider_writes` は消しません。連携していなければ `NOT_LINKED_TEXT` です
- `behavior.record` は `provider_writes` の 1 件に、書いたときの会員(`provider_id`。未連携なら None)を入れます。`behavior.view` が重ねるのは、
  今の会員の分と未連携の間に書いた分だけです(`_mine`。`provider_id` を持たない古い記録は今の会員の分とみなす)。解除した後は前の会員の
  行動が重ならず、同じ会員につなぎ直すとまた重なります。ツールが書いている途中に解除されても、その 1 件は未連携の人に重なりません
- つないだ(`account_link`)・解除した(`_unlink`)ことは `profile.link_changed` で知らせ(`profile_changes`)に残し、次の本人の
  ターンの前にエージェントへ渡します(`profile.notice`。要約を読み直すよう書く)
- `State.reset_user(uid, template)` は `set_link(uid, fixture_provider_id(template or uid))` を呼びます。シナリオの写しは写し元と同じ会員、
  fixtures に無い人は連携を外します(「すべて消す」もこれを通ります)。`State.reset` は `reset_links` で、`links`、`link_tokens`、
  `nonces` を消してシナリオの連携を入れ直します

**Web の匿名ユーザー(開発者画面の「アカウント連携(偽物の LINE)」)**

1. 「連携を始める」: `POST /api/dev/link/start`。`app.state.fake_line` が linkToken を出し、`record_link_token` で匿名ユーザーIDに出したと覚えます。
   画面は返った `/provider/login?linkToken=…` を新しいタブで開きます
2. ログインできると、`provider_login` は linkToken が偽物の LINE のもの(`FakeLinePlatform.knows`)なので、`https://access.line.me/…` ではなく
   `/fake-line/dialog/bot/accountLink?…` に送ります
3. `fake_line_account_link` は、開いた Cookie の匿名ユーザーIDで `open_account_link` を呼び、できた accountLink のイベントの `link` を
   `account_link` に渡します(LINE の webhook の署名を確かめた後と同じ処理)。結果の文を画面に出します

### 4.13 Google カレンダー

設計と理由は [google-calendar.md](../design/google-calendar.md)、全体の流れは HLD の 4.12 です。

- 設定(`GOOGLE_OAUTH_CLIENT_ID`、`GOOGLE_OAUTH_CLIENT_SECRET`、32 バイト以上の `AICA_CALENDAR_TOKEN_KEY`)がそろうと `CalendarService.available` が真になります。
  そろわなくても `CalendarService` は作ります。前につないだ人の分を消せるようにするためです
- 道具は `LineRuntime` の起動のときに、事業者のツールに足します。見せるのは、`LineState.calendar` が真のターン(Web で、つないでいる人)だけです
  (`ScenarioMiddleware`)。`line_user_id` は、事業者のツールと同じく `PinUserMiddleware` が固定します
- `check_calendar_availability` は、`suggest_time` の答えから始まりと終わりだけを最大 10 件返します。`omittedAttendees` があれば、本人の予定を見られていないので失敗にします
- `propose_calendar_event` は、案を `proposals` に保存するだけです。引数の誤りは `error` で返し、エージェントに直させます(本人には見せない)
- 返信の `calendar_proposals` は `render` がツールの結果から作り、今の状態(`status`、`message`)は `CalendarService.overlay` が返すたびに足します。描き直した履歴も同じです
- 案の状態は次のとおりです

  | 状態 | 意味 | 次 |
  |---|---|---|
  | `pending` | 本人の返事を待つ | 「カレンダーに入れる」で `creating`、「やめる」で `rejected` |
  | `creating` | `create_event` を呼んでいる | `created`、`pending`(断られた)、`unknown` |
  | `created` | 予定を作れた(`event_id` を持つ) | - |
  | `rejected` | やめた | - |
  | `unknown` | 作れたか分からない | - |

  `pending` から先へは、条件つきの UPDATE(`CalendarStore.move`)で 1 回だけ進みます。二度押しても、予定は 1 件です。
  画面には、ほかに `passed`(始まりの時刻が過ぎた)と `gone`(案が無い)が出ます
- 本人の返事は、次の本人のターンの前に、知らせとしてエージェントに 1 回だけ渡します(`turn.calendar_notice`)。ボタンを押しても、ターンは数えません
- MCP は、1 回ごとにつないで閉じます。SDK の `call_tool` は、結果の後に `list_tools` を呼び、形が違うと例外にします。
  予定を作った後に失敗に見えるので使わず、`tools/call` を直に送ります

## 5. 手元のファイルと保存するデータ

| ファイル | 書く者 | 読む者 | 形式 |
|---|---|---|---|
| `.env` | 人 | `line_runtime.config.load_env`、`voice_resume.config.load_env` | `KEY=VALUE`。今の環境変数を上書きしない |
| `data/state.json`(`PROVIDER_STATE_PATH`) | `State._write`(Web プロセス、事業者の子プロセス、評価) | `State._read` | JSON(5.1) |
| `data/state.lock` | `State._lock` | 同 | `fcntl.flock` の印 |
| `data/line_checkpoints.db` | `AsyncSqliteSaver`、`LineRuntime._erase`、`erase_old_thread`、`vacuum` | LineRuntime | SQLite(5.2) |
| `data/costs.jsonl` | `Ledger.record`(追記)、`Ledger.fold_old`(書き直し) | `python -m line_runtime.ledger` | JSON Lines(5.3) |
| `data/quota.json` | `DailyQuota._save` | `DailyQuota.__init__` | JSON(5.3) |
| `data/line_events.json` | `line_channel.SeenEvents.first_time` | `SeenEvents.__init__` | 受けた webhook のイベントの ID の JSON の配列(直近 2,000 件、4.11) |
| `data/voice-resume/`(`VOICE_RESUME_OUT_DIR`) | `outputs.write_outputs`(`VOICE_RESUME_WRITE_FILES=1` のときだけ。既定は書かない) | Web サーバー(消すだけ)、人 | 5.4 |
| `data/resume_intake/` | `resume_intake.cli`、`run_samples` | 人 | 読み取り結果の JSON と比較の Markdown |
| `evals/results/` | `evals.run` | `evalkit`、人 | 5.6。git に入れない |
| `evals/budget.jsonl` | `budget.record`(追記) | `budget.check`、`python -m evals.budget` | JSON Lines(5.6)。git に入れる |
| `data/provider_events.db` | `scripts/gen_provider_events.py`、`EventStore.append`(追記だけ。`behavior.record`)、`behavior.stores`(最初の準備) | 要約のバッチ | SQLite(5.8)。場所は `State` と同じディレクトリ |
| `data/provider_summaries.db` | 要約のバッチ(`SummaryStore.replace_all`) | `SummaryStore.get`(`behavior.view`) | SQLite(5.8)。場所は `State` と同じディレクトリ |
| `data/provider_events.lock` | `behavior.stores` | 同 | `fcntl.flock` の印(最初の準備を 1 つのプロセスだけが行う) |
| `data/provider_migration.lock`、`data/provider_migration.inprogress` | `legacy.prepare` | 同 | 旧い名前のデータを移す間の印。ロックは移すプロセスを 1 つにする。`inprogress` は移している間だけあり、あるのに `AICA_LEGACY_PREFIX` が無ければ起動を止める |
| `data/provider_accounts.db` | `provider_mcp.accounts.Accounts`(Web プロセス、`State.reset` と `reset_user`) | `Accounts.provider_id`(`behavior.provider_id`。事業者の子プロセスも) | SQLite(5.9)。場所は `State` と同じディレクトリ |
| `data/calendar.db` | `line_runtime.gcal.store.CalendarStore`(Web プロセス) | 同 | SQLite(4.13)。0600。`secure_delete` で、消した行をファイルに残さない |
| `fixtures/*.json` | 人、`scripts/gen_*.py` | 事業者、評価 | 5.7 |
| `voice_resume/data/wage_reference.json` | `scripts/voice/update_wage_reference.py` | `wages.load_reference` | `WageReference` |

`data/` の場所は `LINE_SIM_DATA_DIR` で変えられます(LineRuntime と `resume_intake`)。事業者の状態は `PROVIDER_STATE_PATH`、音声の出力は
`VOICE_RESUME_OUT_DIR` で別に決まります。

### 5.1 事業者の状態(`data/state.json`)

`{"users": {ユーザーID: ユーザー}}` の 1 つの JSON です。ファイルが無ければ `fixtures/users.json`(`provider_id` を除く)を初期の状態にします。
知らないユーザーは `_new_user`(新規)として読み、書くときに作ります。事業者と連携しているかは連携の表(5.9)で決まり、ここには持ちません。

| キー | 中身 | 書く関数 |
|---|---|---|
| `line_user_id`、`label` | ユーザーID、開発者画面の説明 | fixtures、`_new_user` |
| `provider_writes` | 会話の側から事業者に書いた行動のイベント `{seq, at, kind, job_id, data, provider_id}`(元データに追記したものと同じ。連携していない人は `seq` と `provider_id` が None。`provider_id` は書いたときの会員)。今の会員の分で要約に入ったものは次に書くときに落とす(5.8、4.12) | `behavior.record`(`save_job`、`resume_form`、`submit_application`、`push_trigger`、`profile.unsave_job`) |
| `outcomes` | `{at, outcome, reason, confidence, summary?}` | `record_outcome` |
| `preferences` | `{項目: {value, at}}`(本人が話した希望。`PREFERENCE_KEYS` の 16 項目) | `save_preferences`、`profile.edit_item` |
| `track_history` | `{id, at, from, track, evidence, undo}`(`id` は乱数) | `set_search_track` |
| `baito` | 進めているアルバイト・パートの相談 `{harness: ハーネスの状態, track, progress}`(PRD v4.1 付録D。`version="v4"`、条件表・NG・聞いた質問・今の質問など。`provider_mcp.baito.harness.State.to_dict`。`progress` はプロフィールの進み具合を数えるために覚えること `{seen: 埋まったと数えた項目, card: プロフィールカードを出したか, restarts}`。`provider_mcp.baito.progress`)。結果に着いたか、やめた・新しい会話を始めたら消す(結果の条件は `preferences` に移す。中学生以下で止めたときは残す) | `baito.session.start`、`turn`、`end` |
| `baito_block` | バイトの相談で中学生以下として止めた印 `{blocked: "under_15"}`。相談を閉じても残し、あるあいだ `recommend_jobs`・`relax_conditions` は求人を返さない。後の相談で 15 歳以上と確かめたら消す | `baito.session._finish`、`job_block` |
| `baito_paused` | バイトの相談の v5 で「あとで」と閉じた相談の状態(`harness`、`track`、`progress`、閉じたときの希望の項目の文 `kept`。避けたいことも。`harness` にも同じ `kept` を入れ、続きを始めたら今の文にする)。次に始めるとき(ほかの入り口から移ってくるときも)、閉じたときの問いから続け、読んだら消す。取っておいた間に本人が希望の項目を消した・直したら、その時点で前の値を外す(`forget_paused`) | `baito.session._pause`、`_new`、`switch_in`、`forget_paused`(`profile.edit_item`、`delete_item`、`save_user_preferences`) |
| `talk_opens` | 挨拶が返った時刻(直近 20 件) | `record_talk_open` |
| `greeting_due` | LINE で同意した後、挨拶がまだ返っていない印(true。返ったら消す) | `await_greeting`、`record_talk_open` |
| `resume_upload`、`resume_upload_seq` | 最新の読み取り結果(5.5 の envelope に `id`、`uploaded_at`、`file` を足した形)と次の番号 | `save_resume_upload` |
| `voice_results`、`voice_result_seq` | `{id, at, cards, draft_markdown, files, preferences, room, document_kind}` と次の番号 | `record_voice_result` |
| `voice_rooms`、`forgotten_voice_rooms` | 発行した部屋と、「すべて消す」の前の部屋(それぞれ直近 20) | `record_voice_room`、`forget_all` |
| `profile_changes` | 知らせ `{at, action, what, value?, undone?}`(最大 20) | `profile._note`、`take_changes` |
| `arcade_plays` | ゲームごとの遊びの記録 `{id, game, started_at, ai, reactions, summaries_left}`(最新の 1 件。`id` は乱数。答えは持たない) | `arcade.start_play`、`arcade.use_ai` |
| `arcade_drafts`、`arcade_draft_seq` | ゲームごとの最新の下書き(5.5 の envelope に `id`、`game`、`at`、`markdown`、`edited_at?` を足した形)と次の番号(「すべて消す」の後も持ち越す) | `arcade.save_draft`、`arcade.edit_draft`、`arcade.delete_draft` |
| `arcade_metrics` | 指標のための数 `{started, saved, blanks, replaced}`(答えの中身は持たない) | `arcade.start_play`、`arcade.save_draft`、`arcade.record_replaced` |
| `last_seen_at` | 最後の利用の時刻(実際の時刻、UTC。秒まで)。ターン(プッシュを除く)、プロフィールの書き換え、雇用区分の取り消し、シナリオの開始、音声相談の開始と結果、履歴書のアップロード、ゲームの開始と保存で書く。fixtures のユーザーそのものには書かない | `retention.touch`、`retention.sweep`(無い行)、`forget_all`(消した時刻) |
| `forgotten_at` | 「すべて消す」の時刻(`forgotten_voice_rooms` を持ち越したときだけ)。1 日で部屋の名前と一緒に外れる | `forget_all`、`retention.sweep` |
| `consents` | 本人の同意 `{terms|resume|voice|calendar: {version: {terms, privacy}, at}}`(`version` は規約とポリシーの版、`at` は実際の時刻、UTC)。人(匿名ID、`l-…`)の行にだけ書き、シナリオユーザーは匿名IDの行を見る。今の版と違えば同意していない扱い。「すべて消す」では持ち越さない | `consent.record`(`POST /api/consent`、`POST /api/liff/consent`、LINE の postback) |

時刻は `data.now(line_user_id)` の値です(HLD の 4.7、R4、ADR-0004)。`last_seen_at` と `forgotten_at` だけは、シナリオユーザーも
実際の時刻です(期間で消す掃除が実際の時刻で数えるため。`retention.clock`)。

期間: 最後の利用から 180 日(`retention.USER_TTL`)を過ぎた人は、掃除がシナリオユーザーの行ごと外します(4.6)。

- 評価のユーザー(fixtures のユーザーそのもの)、シナリオユーザー(`:` の後ろが fixtures のユーザー)、ユーザーの無い呼び出しは
  `SIM_NOW`(既定 `2026-09-23T12:00:00+09:00`)です。見分けるのは `data.uses_sim_clock` です
- ほかのユーザー(本番の匿名ユーザーIDと LINE のユーザーID `l-…`)は実際の時刻(日本時間)です
- 期間の判定(90 日、30 日、7 日、3 日)は `logic._days_ago(ts, at)` で、`at` にそのユーザーの `now` を渡します
- 新着の絞り込み(`recommend` の `posted_within_days`)だけは、誰でも `now(None)`(`SIM_NOW`)から数えます。
  掲載開始の日付(`fixtures/listings.json` の `posted_at`)が `SIM_NOW` から見て書いてあるからです
- 2026-10-12 の実装(jyoka/tasks#175)の前に本番のユーザーについて書いた時刻は、`SIM_NOW` のまま残っています。書き換えません

### 5.2 会話(`data/line_checkpoints.db`)

- LangGraph の `AsyncSqliteSaver` の表(`checkpoints`、`writes`)です。会話の番号は `thread_id = "<ユーザーID>:<番号>"` です
- 1 人の会話を探す条件は `runtime._threads_of` です。範囲の比較で主キーの索引を使い、番号が数字だけの行に絞ります
  (ユーザー `u` の会話に、ユーザー `u:x` の会話を含めない)
- state は `messages`、`structured_response`(`LineReply`)、`entry`(入口)、`line_user_id` です。`entry` と `line_user_id` は
  会話の最初のターンだけで書きます
- 本人側のメッセージの `additional_kwargs` に、画面に描き直す材料を添えます。`upload`(ファイルの種類、確認の吹き出し、`upload_id`、`empty`)、
  `voice`(音声相談の返信そのもの)、`arcade`(ゲームの下書きの知らせの返信そのもの)、`profile_notice`(知らせ。画面には出さない)です
- `LineReply` は msgpack で直列化します(`_SERDE` の `allowed_msgpack_modules`)
- 期間: 会話(`thread_id`)ごとに、最後のやりとり(最新のチェックポイントの `ts`)から 30 日(`purge.CONVERSATION_TTL`)を過ぎたら、
  掃除が `checkpoints` と `writes` の行を消します。その後に VACUUM し、WAL も本体に書き戻して空にします(`PRAGMA wal_checkpoint(TRUNCATE)`)。
  `AsyncSqliteSaver` は WAL で書くので、VACUUM だけでは消した行が WAL のファイルに残るためです

### 5.3 費用台帳とターン数

費用台帳(`data/costs.jsonl`)の 1 行です。`cost_usd` は `ledger.cost_usd` が `PRICES` から計算します。

```json
{"at": "2026-10-11T03:00:00+00:00", "user_id": "w-0123456789abcdef", "event": "message", "model": "gpt-6-sol",
 "input_tokens": 12000, "output_tokens": 300, "cache_read": 9000, "cache_write": 0, "cost_usd": 0.0108}
```

- `input_tokens` はキャッシュの読み書きを含む合計です。料金はキャッシュの書き込みが 1.25 倍、読み込みが 0.1 倍です
- `event` は会話のイベントの名前か `resume_upload`(履歴書の読み取り)、`arcade:<game>:<段>`(ゲームの AI。例 `arcade:the-case-of-you:verdict`)です
- 集計(`summarize`)は日本時間の日付と人(`quota.person`。シナリオユーザーは匿名ユーザーIDにまとめる)ごとで、表には合計の行が付きます。
  `--by-user-id` はシナリオユーザーをまとめずに分けます
- 期間: ユーザーIDを持つのは 90 日(`ledger.ID_TTL`)です。過ぎた行は、掃除が日本時間の日ごとの合計の 1 行に置き換えます(`Ledger.fold_old`)。
  合計の行は `{"at": その日の最後の行の時刻, "user_id": "deleted", "event": "daily_total", "model": "", "calls": まとめた行の数, …}` で、
  トークン数と `cost_usd` は足したものです。集計は `calls` を回数として数えるので、日ごとの合計の金額と回数は変わりません。
  前にまとめた日の行も、同じ日なら 1 行にまとめ直します。ファイルは `Ledger._lock` の中で一時ファイルに書いてから置き換えます
- 「すべて消す」: その人の行の `user_id` を `deleted` に置き換えます(`Ledger.forget`。ほかの値はそのまま)。90 日を過ぎた行が、どれもこの
  外した行でも、掃除は日ごとの合計にまとめます(`event` が `daily_total` でない行があれば、まとめる)。`fold_old` が返す数は、まだユーザーIDが
  あった行だけです
- 「データを書き出す」は、その人の行を `Ledger.rows_of` で読みます(ユーザーIDを外した行は、もうその人の行として見分けられないので入らない)

ターン数(`data/quota.json`)は `{"day": "2026-10-11", "counts": {人: ターン数}, "ips": {IP の鍵: {人: ターン数}}, "extra": {数えるもの: {人: 回数}}}` です。
`extra` はターンとは別の 1 日の回数で、AI つきで始めたゲームの回数(`arcade_ai_play`)と、LINE のトークに送ったゲームの保存の知らせの数(`arcade_line_push`。1 日 3 通まで。task 219)です(`take_daily`)。
日本時間の日付が変わると数え直します。IP の鍵は `ip_key` が作ります(IPv6 は /64、IPv4 射影は IPv4)。

| 上限 | 環境変数 | 既定 |
|---|---|---|
| 匿名ユーザーIDごとのターン | `LINE_SIM_DAILY_TURN_LIMIT` | 50 |
| IP ごとのターン | `AICA_DAILY_TURN_LIMIT_PER_IP` | 150 |
| IP ごとの匿名ユーザーIDの数 | `AICA_DAILY_NEW_IDS_PER_IP` | 20 |
| 全体のターン | `AICA_DAILY_TURN_LIMIT_TOTAL` | 1000 |
| 全体の匿名ユーザーIDの数 | `AICA_DAILY_NEW_IDS_TOTAL` | 300 |
| 人ごとの AI つきのゲームの遊び | `AICA_ARCADE_DAILY_AI_PLAYS` | 3 |
| 1 回の遊びのゲームの中の反応 | `AICA_ARCADE_REACTIONS_PER_PLAY` | 50(まとめは別に 2 回) |

0 以下は上限なしです。`try_take` は匿名ユーザーID → IP → 全体の順に確かめ、どれかで止めたら、どれにも数えません。

ターンは LLM を呼ぶ 1 往復です。本人の発言、挨拶、プッシュ、履歴書のアップロード、音声相談の開始、AI つきのゲームの開始を、それぞれ 1 つ数えます。
既定値は公開前の目安で、使われ方を見て変えてよい値です。

- 匿名ユーザーIDごと(50): 1 人あたりの 1 日の費用の上限です。数える単位は人で、シナリオユーザーはシナリオを替えても同じ枠を使います
- IP ごとのターン(150): 家族や同じ回線の数人分(1 人 50 ターン × 3 人)です
- IP ごとの匿名ユーザーIDの数(20): Cookie を作り直して匿名ユーザーIDごとの上限を迂回する道を閉じます。一度その IP から使われた
  匿名ユーザーIDは、その日は続けて使えます。新しい匿名ユーザーIDだけが数に空きを要ります
- 全体のターン(1000): 本番のモデルで 1 ターン約 $0.05 なので、1 日約 $50 が天井です
- 全体の匿名ユーザーIDの数(300): IP をいくつ持っていても、事業者の状態にユーザーが増え続けないようにします。1000 ターンを 1 人 3 ターン強で
  分けられる人数を目安にしました。その日に一度使われた匿名ユーザーIDは続けて使え、その日に初めて使う匿名ユーザーIDだけが数に空きを要ります
- 匿名ユーザーIDの数の上限は、会話のほか、シナリオの開始とプロフィールの書き換えにも効きます(`_admit`、超えると 429)
- IPv6 は /64 を 1 つの IP として数えます。家庭の回線でも /64 以上をもらえるので、送信元のアドレスを替えて迂回できないようにするためです。
  IPv4 と IPv4 射影アドレス(`::ffff:1.2.3.4`)は 1 アドレスずつで、射影アドレスは元の IPv4 と同じ IP です
- IP は既定で接続元の IP です。`X-Forwarded-For` は本人が書き換えられるので見ません。Render や cloudflared のトンネルのようにプロキシの後ろに置くときは
  `AICA_TRUST_PROXY=1` にし(Render なら Environment に設定)、プロキシが付けた最後の値だけを使います。付けないと全員がプロキシの IP として数えられ、IP の上限ですぐ止まります
- 上限を超えたら LLM を呼ばず、「本日のご利用回数の上限に達した、明日また使える」という案内を返します(返信に `limited: true`)。
  IP の上限は「この回線からの」、全体の上限は「本日はたくさんのご利用があり」と、どの上限か分かる文にします(`limit_reply`)
- プッシュは、上限に空きが無ければ事業者に聞く前に送らないと決めます。履歴書のアップロードと音声相談の開始は 429 です。空の発言は数える前に 400 で断ります
- 当日の数は `data/quota.json` にあるので、再起動しても消えません。IP の数は当日の分だけです
- 対象は Web の API だけです。評価(`evals.run`)は `LineRuntime` を直接使うので、上限はかかりません

1 ターンの費用は、次の 2 つで縛ります(task 199)。どちらも 1 日のターンの上限の「1 ターン約 $0.05」が崩れないようにするためです。

- 発言の長さ: `turn.MAX_TEXT_CHARS`(5000 字)を超える発言は、ターンを数える前に 400 で断ります(LINE の webhook も同じ `turn.accept` を通り、
  何も返しません)。LINE のテキストメッセージの上限と同じ値です。Web のトーク画面の入力欄も `maxlength` で同じ長さにしています
- モデルの呼び出し: 1 ターン 10 回まで(`TurnCallLimitMiddleware`、1.1)。評価の記録では、1 ターンのツールの呼び出しは多くて 5 回でした。
  これは評価にもかかります
- 残る課題: 会話の記録は刈り込まず、毎回すべて送り直します。会話が長く続くと 1 回の入力が大きくなります(会話は 30 分空くと替わり、
  1 人 1 日 50 ターンまで)。費用台帳を使った 1 日の費用の上限もありません

### 5.4 音声相談の出力(`data/voice-resume/`)

本番では書き出しません(既定)。書き出すのは、開発で `VOICE_RESUME_WRITE_FILES=1` にしたときだけです(`config.WRITE_FILES`)。
理由: 同じ下書きは事業者の状態の `voice_results` に入ります。文字起こしは下書きを作った後に使いません([privacy.md](../design/privacy.md) の 3.3)。

- 既定では、`outputs.write_outputs` は下書きの envelope、Markdown、求人の提案を作って返すだけです。置き場のディレクトリも作りません
- 既定の結果の `files` は空です。トークへ送る `files` も、事業者の状態の `voice_results` の `files` も空になります
- 下書きの Markdown は、トークが受け取った結果として事業者の状態に入ります(`logic.record_voice_result`)

書き出すときは、相談ごとに日本時間の時刻(`YYYYmmdd-HHMMSS`)を付けて 4 つのファイルを書きます。

| ファイル | 中身 |
|---|---|
| `resume-draft-<時刻>.json` | 下書きの envelope(5.5、format_version 1.1) |
| `resume-draft-<時刻>.md` | 下書きの Markdown(`render.to_markdown`) |
| `transcript-<時刻>.json` | 文字起こし `[{role, text}]` |
| `job-proposal-<時刻>.json` | `preferences`(本人の希望)、`recommend_args`(最後の検索の条件)、`relaxed`(外した条件)、`search_attempts`(検索の経緯)、`proposed_job_ids`、`jobs` |

書き出したときは、ファイルの絶対パスが結果の `files` に入り、事業者の状態の `voice_results` にも残ります。Web サーバーはそのパスで消します(R9)。

### 5.5 Resume Draft

履歴書と職務経歴書の共通の形です。読み取り結果(`resume_intake`)と下書き(`voice_resume`)が同じ形を使います。
この節が正で、形のコードは `resume_draft/schema.py` の 1 か所です(1.8)。読み取り、下書き、事業者の保存(`save_resume_upload`)が
同じものを使います。形を変えるときは、この節と `resume_draft/schema.py` を直し、`tests/test_resume_draft.py` の固定値
(`tests/fixtures/resume_draft_schema.json`)を作り直します。

説明の文(LLM に送るスキーマの一部)は読み取りと下書きで共通です。「書いてあるまま」と「本人が言ったまま」の違いは、
それぞれの指示(`resume_intake.extract.EXTRACT_SYSTEM` と `voice_resume/prompts.py` の下書きの指示)に書きます。

決まり:

- `personal`(氏名、ふりがな、生年月日、住所、電話、メール)は常に空で出力し、保存します。値は本人が書くものです
- `resume` の中身は、書いてあったこと(読み取り結果)か、本人が言ったこと(下書き)だけです。性格や感情の推定の項目は持ちません
- あいまいなこと(期間、正式名称など)は推測で埋めず、`unconfirmed` に入れます
- 職歴(`work_history`)とは別に、職歴が少ない人のための `other_experience`(部活、委員会、家事、育児、ボランティア、趣味など)を持ちます
- 分からない文字列は空文字、無いリストは空の配列です。null は使いません
- `created_at` はオフセット付きの ISO 8601 で、日本時間(`+09:00`)です
- `self_pr` は `job_summary` の言い換えにしません。材料が無ければ空文字にして、確かめたい点を `unconfirmed` に挙げます
- 文字列から電話、メール、郵便番号を `scrub_pii`(`resume_draft/pii.py` の 1 か所)で消します。全角の数字、長音記号やマイナスの
  ハイフン、全角の `＠` と `．` は、`fold_pii` でそろえてから照合します。読み取りの直後と、事業者に保存するときの 2 回かけます

形(format_version 1.0):

```json
{
  "format_version": "1.0",
  "source": "upload",
  "created_at": "2026-09-25T12:34:56+09:00",
  "personal": {
    "name": "", "name_kana": "", "birth_date": "", "address": "", "phone": "", "email": ""
  },
  "resume": {
    "job_summary": "職務要約(事実のみ)",
    "self_pr": "自己PR(事実のみ)",
    "education": [
      { "period": "2018年4月〜2021年3月", "school": "○○高校", "status": "卒業" }
    ],
    "work_history": [
      {
        "period": "2024年6月〜2026年1月",
        "organization": "コンビニ",
        "employment_type": "アルバイト",
        "role": "レジ・品出し担当",
        "duties": ["レジ", "品出し"],
        "achievements": ["お菓子の発注を任され、廃棄を減らした(本人談)"]
      }
    ],
    "other_experience": [
      { "kind": "部活動", "title": "吹奏楽部", "description": "3年間継続。パートリーダー" }
    ],
    "skills": ["接客"],
    "certifications": [ { "name": "普通自動車運転免許", "acquired": "" } ],
    "preferences": {
      "desired_work": ["カフェのホール"],
      "conditions": ["平日夕方と土日"],
      "notes": ["家から近い店がよい"]
    },
    "unconfirmed": ["勤務先の正式名称"]
  }
}
```

- `source` は作ったところです。読み取り結果は `upload`(`resume_intake.extract.finalize`)、下書きは `voice-interview`(`voice_resume.drafter.finalize`)、
  ゲームで作った下書きは `arcade`(`resume_arcade.draft.to_envelope`。1.1 で `document_kind` を書く)です
- 読み取り結果は 1.0 のまま出します。アップロードしたファイルがどちらの書類かは決めません
- 事業者に保存した読み取り結果は、envelope に `id`、`uploaded_at`、`file`(「履歴書(PDF)」のような種類だけ)を足した形です(`save_resume_upload`)

format_version 1.1 は、envelope に任意の項目 `document_kind` を足しただけです。`resume` の中身は 1.0 と同じです。

```json
{
  "format_version": "1.1",
  "document_kind": "職務経歴書",
  "source": "voice-interview",
  "created_at": "2026-10-03T12:34:56+09:00",
  "personal": { "name": "", "name_kana": "", "birth_date": "", "address": "", "phone": "", "email": "" },
  "resume": {
    "job_summary": "法人営業を6年経験し、うち2年はチームリーダーとして5人のチームをまとめた。…",
    "work_history": [
      {
        "period": "2020年4月〜現在",
        "organization": "みほん商事",
        "employment_type": "正社員",
        "role": "法人営業・チームリーダー",
        "duties": ["法人顧客への提案営業"],
        "achievements": ["5人のチームで、担当売上を2年で1.3倍にした(本人談)"]
      }
    ],
    "...": "ほかの項目は 1.0 と同じ"
  }
}
```

- `document_kind` は `履歴書` か `職務経歴書` です。無いときは `履歴書` として読みます(`resume_draft.schema.document_kind_of`)。
  1.0 の下書きはすべて履歴書でした
- 下書きは常に 1.1 で `document_kind` を書きます。相談の終わりの雇用区分が正社員なら職務経歴書、アルバイト・パートと未定なら履歴書です
- 職務経歴書の書き方は `prompts.CAREER_DRAFTER_SYSTEM` にあります。`job_summary` は経歴の全体(業界、年数、役割、主な成果)を
  3〜4 文で、`work_history` は新しい順で、`achievements` に本人が言った数字を書きます。本人が言っていない数字は作らず、
  `unconfirmed` に挙げます。`education` は会話に出たときだけ書きます

下書きの Markdown(`render.to_markdown`)の見出しは書類の種類で変わります。トークのボタンと `GET /liff/voice/draft` の題も同じ書類名です。

| 書類 | 並び |
|---|---|
| 履歴書(`# 履歴書(下書き)`) | 基本情報(本人が書く)→ 職務要約 → 学歴 → 職歴・経験 → その他の経験 → できること・得意なこと → 資格・免許 → 自己PR → 本人の希望 → 確認したい点 |
| 職務経歴書(`# 職務経歴書(下書き)`) | 氏名(本人が書く)→ 職務要約 → 職務経歴(職歴ごとに業務内容と成果)→ 活かせる経験・知識・技術 → 資格・免許 → 自己PR → その他の経験 → 本人の希望 → 確認したい点。学歴は出さない |

読み取り結果は Markdown にせず、`GET /liff/resume` が HTML にします(`server._resume_html`)。

ゲームで作った下書き(`source: arcade`)は、ゲームの書類の Markdown をそのまま `markdown` に持ち、`resume` はそこから写します
(`resume_arcade.draft.parse_markdown`)。見出し(`**…**`)は Resume Draft に項目が無いので Markdown にだけ残ります。
書類の種類は雇用区分で決めます(正社員は職務経歴書、アルバイト・パートは履歴書、未定は本人が選ぶ。`arcade.document_kind`)。

### 5.6 評価の結果と予算台帳

評価の結果ファイル(`evals/results/sim-<時刻>.json`)は evalkit の形です。

```json
{"harness": "line-sim", "config": {"provider": "openai", "model": "gpt-6-sol", "sim_model": "gpt-6-luna", "...": "..."},
 "directions": {"violations": "down", "track_ok": "up", "...": "..."},
 "runs": [{"case": "B-exit", "rep": 0, "status": "ok", "metrics": {"violations": 0, "...": "..."}, "detail": {"...": "..."}},
          {"case": "pii", "rep": 0, "status": "error", "error": "TimeoutError: ..."}],
 "spent_usd": 0.62, "ledger_total_usd": 1.9, "stopped": null}
```

- 指標と向きは `evals/run.py` の `DIRECTIONS` です。`branch_within_3`(会話の段階に 3 ターン以内に入ったか)のような名前は、
  前の結果と比べるために残しています(R5)
- 予算台帳(`evals/budget.jsonl`)の 1 行は `{at, run, cost_usd, case, rep, interrupted?}` です。`search_eval.py record` も 1 行足します
- 正社員のヒアリングの評価(`python -m evals.fulltime_hearing.run`)は、`evals/results/fulltime-hearing-<時刻>.json` に形、ペルソナ、回ごとの
  `metrics`(正しく取れた事実、完了、推定時間、打った字数など)と `gates`(関門)を書きます。evalkit の形ではありません。
  台帳は `evals/budget-fulltime-hearing.jsonl` で、同じ 1 行の形です(`case` は `形/ペルソナ`)

### 5.7 fixtures

| ファイル | 中身 |
|---|---|
| `jobs.json`、`anchor_jobs.json`、`fulltime_jobs.json` | 求人(`BaitoJob`)。アルバイト・パートと正社員が同じ形(ADR-0002) |
| `job_vectors.json` | 求人のベクトル(`{model, dimensions, jobs: {job_id: {hash, v}}}`)。`hash` は `embedding.job_hash` で、求人を変えたのにベクトルが古い求人は意味検索に使わない |
| `search_query_vectors.json` | 検索評価セットの問い合わせのベクトル(評価をオフラインで回すため) |
| `listings.json` | 掲載の開始と終了の日付 |
| `faq.json`、`job_faq.json` | 全体の FAQ と、求人ごとの Q&A |
| `users.json` | 開発者画面と評価のシナリオユーザーの初期状態(5 人。中身は [line-sim-scenarios.md](../design/line-sim-scenarios.md) の 3 章)。`provider_id` と説明だけで、行動は `provider_events.json` にある。`provider_id` は連携の表の種(5.9) |
| `provider_accounts.json` | 事業者の会員 4 人のログイン(ログインID とパスワードのハッシュ)。試すためのパスワードは README の「アカウント連携を試す」 |
| `provider_events.json` | シナリオのユーザーのうち事業者 ID のある 4 人の、行動の元データ(会員とイベント。5.8) |

求人は 103 件で、アルバイト・パートが 63 件(`jobs.json` 60 件、`anchor_jobs.json` 3 件)、正社員が 40 件(`fulltime_jobs.json`)です。
`jobs.json` は `python -m scripts.gen_jobs` で作り直せます。`fulltime_jobs.json` は手書きです。求人を変えたら `python -m scripts.gen_job_vectors` を回します。

### 5.8 事業者の行動の元データと状況の要約

HLD の 4.9 の中身です。決定は [ADR-0005](../adr/0005-separate-event-log-and-member-summary.md) にあります。

1. 生成器とシナリオのユーザー(`fixtures/provider_events.json`)が、行動の元データ(`data/provider_events.db`)に会員とイベントを書く(追記だけ)
2. 要約のバッチ(`python -m provider_mcp.summarize`)が、元データから全員分の状況の要約を作り直し、`data/provider_summaries.db` を置き換える(1 人 1 行)
3. 事業者のツールが要約を読む。会話の中で書いたことは元データに追記し、次のバッチまでは本人の分だけ要約に重ねて読む(`provider_mcp/behavior.py`、
   [ADR-0006](../adr/0006-tools-read-summary-and-overlay-own-writes.md))

**行動の元データ(`data/provider_events.db`、`provider_mcp/events.py`)**

| 表 | 列 | 決まり |
|---|---|---|
| `members` | `provider_id`(主キー)、`registered_at` | 事業者の会員。LINE のユーザーIDは持たない(連携は事業者の状態の `provider_id`。引くのは `behavior.provider_id`) |
| `events` | `seq`(番号、増えるだけ)、`provider_id`、`at`、`kind`、`job_id`、`data`(JSON) | 追記だけ。UPDATE と DELETE はトリガーで止まる。`at` は日本時間の ISO 8601(秒まで) |

| `kind` | 意味 | `job_id` | `data` |
|---|---|---|---|
| `visit` | サイトへの訪問 | なし | なし |
| `view` | 求人の閲覧 | あり | なし |
| `save`、`unsave` | 求人の保存と、その取り消し | あり | なし |
| `form_exit` | 応募フォームの離脱 | あり | `completed`、`remaining`(項目名だけ。入力した値は持たない) |
| `form_fill` | 離脱した応募フォームの残りの項目に、トークで答えた(`resume_application_form`) | あり | `fields`(答えた項目名だけ。値は持たない) |
| `apply` | 応募 | あり | `status`(応募したときの選考の状態) |
| `status` | 選考の状態の変化 | あり | `status` |
| `inquiry` | 本人から求人への問い合わせ | あり | `topic` |
| `contact` | 事業者から本人への接触(プッシュの記録) | なし | `channel`、`message` |

**生成器(`python -m scripts.gen_provider_events`)**

- `--members`(既定 1000)× `--months`(既定 6、1 か月 = 30 日)の会員とイベントを、`--end`(既定 `SIM_NOW`)までの期間で作ります。
  `--seed`(既定 0)が同じなら同じデータです。人ごとの乱数は種と人の番号から作るので、人数を変えても同じ番号の人は同じ行動です
- 求人は `data.load_jobs`(fixtures の 103 件)です。人ごとに、見る雇用区分、好きな職種・エリア・勤務の時間帯、サイトを開く時刻の山、
  週の訪問の回数、1 回の閲覧の数、保存・応募・離脱・問い合わせのしやすさを決めます。半分の人は応募しません
- 既定でシナリオの 4 人(`fixtures/provider_events.json`)も入れます(`--no-scenarios` で外す)。会員の番号は `D100000` から(シナリオは `D1001` など)
- イベントは追記だけなので、ファイルがあれば止まります。作り直すときは `--replace` でファイルごと消します
- 1,000 人 × 6 か月で、イベントは約 13 万件、手元の Mac で約 1.2 秒です

**要約のバッチ(`python -m provider_mcp.summarize`)**

- 始めたときのイベントの最後の番号を `through_seq` にし、番号が `through_seq` 以下で時刻が `--as-of`(既定 `SIM_NOW`)以下のイベントから、
  全会員の要約を作ります。イベントの無い会員も 1 行作ります
- `SummaryStore.replace_all` が 1 つのトランザクションで全員分を置き換えます。読む側は前の版か次の版のどちらかを見ます
- 1,000 人(イベント約 13 万件)で約 0.5 秒です
- `--as-of` と生成器の `--end` は、タイムゾーンつきの時刻だけを受けます。タイムゾーンが無いと、何も書かずに引数のエラーにします。
  マシンの現地時刻として読むと、TZ によって要約に入るイベントが変わるためです(`events.aware_time`。`run` も同じ時刻を `ValueError` にします)

要約の 1 行(`summaries` の表。列は `provider_id`、`as_of`、`through_seq`、`summary`(JSON))の中身です。期間は `as_of` から暦日で数えます。

| キー | 中身 | 今の事業者のツールのどこに当たるか |
|---|---|---|
| `as_of`、`through_seq` | どの時刻までの、何番までのイベントで作ったか | - |
| `last_visit`、`visits_30d` | 直近の訪問の日時、30 日の訪問の回数 | (今のツールは使わない) |
| `recent_views` | 90 日の閲覧の新しい順 5 件 `{job_id, at}` | - |
| `views_30d` | 30 日の閲覧の数と職種ごとの数 `{count, by_job_type}` | `conversation_summary` の `recent_views` |
| `applications` | 90 日の応募の全件(新しい順) `{job_id, applied_at, status, status_at}` | `recent_applications`、`application_status`、`last_application`、プロフィールの応募の履歴 |
| `applied_job_ids` | 応募した求人(期間なし)の全件(新しい順) | `recommend` で応募済みを外す |
| `saves`、`saves_30d`、`saves_total` | 保存している求人の全件(新しい順) `{job_id, at}`、30 日の保存の数、保存している求人の数 | `saved_jobs`、`saves_30d`、`save_job` の `saves_total` |
| `form_exit` | 7 日以内の最後の離脱 `{job_id, exited_at, completed, remaining}`。後で応募した求人の離脱は消える | `form_exit`、`push_trigger` |
| `last_contact` | 最後の接触 `{at, channel, message}` | `last_contact`、`push_trigger` の間隔 |
| `tendency` | 職種・エリア・時間帯の傾向(`logic.preferences` と同じ数え方。90 日の応募、30 日の閲覧と保存) | `tendency`、`recommend` の並び |

- 件数: 応募と保存と応募済みの求人は全件です。画面(保存した求人、プロフィールの応募の履歴)と、ツールの中の絞り込み
  (応募済みの求人を推薦から外す、`application_status` に `job_id` を渡したときの選考状況)は全件を使います。閲覧の一覧だけは 5 件で切ります
- エージェントに渡す一覧: `for_agent(summary)` が、要約のうちエージェントに渡しうる分です。応募は新しい順に `AGENT_APPLICATIONS`(5)件、
  保存は `AGENT_SAVES`(10)件で切り(`head`)、渡さない件数を `applications_more`、`saves_more` に置きます。`applied_job_ids` は入れません。
  ツールの戻り値の一覧も同じ件数で切ります(下の表)
- 長さの上限: 選考の状態と接触の文は 30 字、フォームの項目名は 12 字で 8 つまでに切ります。`for_agent` の JSON は
  `SUMMARY_MAX_CHARS`(3,500 字)を超えません。超えたらバッチは止まります(上限の決め方の誤りなので)。1 行そのものには上限を置かず、
  応募と保存の数だけ長くなります(応募 500 件・保存 300 件の会員で約 9 万字、エージェントに渡しうる分は約 1,600 字)。
  生成した 1,000 人では、1 行が最大 3,617 字・平均 983 字、エージェントに渡しうる分が最大 2,124 字・平均 945 字です
- 求人名などは持たず、求人IDだけです。求人の中身は読む側が `load_jobs` で引きます
- 問い合わせ(`inquiry`)は今のツールが使わないので、要約に入りません

**ツールが読む、書く(`provider_mcp/behavior.py`)**

- 読む: `view(state, line_user_id)` が、要約(`SummaryStore.get`)に、その人の `provider_writes` のうち要約にまだ入っていないものを
  重ねて返します(`overlay`)。形は要約と同じです。入ったかどうかは、`seq` が `through_seq` 以下で、時刻が `as_of` 以下かで決めます
  (要約のバッチが取り込む条件と同じ)。要約の行が無い人(連携していない人、バッチの後に会員になった人)は `empty_summary`(`as_of` は None)に重ねます
- 重ねる中身: `save` は `saves` の先頭に足し、`saves_30d` と `saves_total` を 1 増やします(保存済みなら何もしない)。`unsave` は外して数を減らします。
  `saves_30d` は、この会話で重ねた保存なら足した分を引き、要約から来た保存なら要約と同じく `as_of` から数えて 30 日以内のときだけ引きます。
  `form_fill` は離脱の `remaining` から `completed` へ項目を移します。`apply` は `applications` と `applied_job_ids` の先頭に足し、
  その求人の離脱を消します。`contact` は `last_contact` を置き換えます。`tendency`、`views_30d`、`visits_30d` は変えません
- 書く: `record(state, line_user_id, kind, job_id, **data)` は、`provider_id` があれば `EventStore.append` で元データに追記し、同じイベントを
  `provider_writes` に足します。`provider_id` が無ければ元データには書かず、`provider_writes` にだけ残します(`seq` は None)。
  `provider_id` が元データの会員に無い(追記が外部キーの `IntegrityError` になる)ときも同じです
- `provider_id(state, line_user_id)` が、LINE のユーザーIDから `provider_id` を引く 1 か所です。連携の表(5.9)を読みます。`logic`、`profile`、`server` は `provider_id` の欄を直接読みません
- `stores(state)` は `State` と同じディレクトリの元データと要約を返します。要約のファイルが無ければ、`provider_events.lock` を取って、
  元データ(無ければシナリオのユーザーの分を入れて作る)から `SIM_NOW` で要約のバッチを 1 回回します。
  要約は `provider_summaries.db.building` に作ってから `os.replace` で置き換えます。`stores` はロックを取らずにファイルがあるかだけを見るので、作りかけの空の要約を別のプロセスに読ませないためです
- 読む側の期間の判定: `conversation_summary`、`recent_applications`、`form_exit`、`push_trigger` は、要約の一覧をそのユーザーの
  `now` でもう一度絞ります(90 日、7 日、3 日)。30 日の閲覧と保存の数は、`as_of` から数えたものをそのまま使います

| ツールの結果 | 要約のどこから |
|---|---|
| `conversation_summary` | `as_of`、`applications`(`last_application`)、`form_exit`、`views_30d`(`recent_views`)、`saves_30d`、`tendency`、`last_contact` |
| `recent_applications`、`application_status` | `applications`(90 日の全件から新しい順に 5 件。それより多ければ、渡さない件数を `recent_applications` は最後の 1 件 `{more, note}`、`application_status` は `more` と `note` で返す。`application_status` は `as_of` も。`job_id` を渡すと全件からその求人の分) |
| `form_exit`、`resume_form` | `form_exit`(最後の 1 件) |
| `recommend`、`relax` | `applied_job_ids`(外す求人)、`tendency`(並び)、`applications`(理由の「〜月に応募した〜と同系統」) |
| `save_job`、`saved_jobs`、`profile.view`、`profile.unsave_job` | `saves`、`saves_total`、`applications`(画面なので全件。`unsave_job` は `saves` にある求人だけ取り消しを書く) |
| `push_trigger` | `last_contact`(間隔)、`form_exit`(話しかける根拠) |

### 5.9 ログインと連携の表(`data/provider_accounts.db`)

`provider_mcp/accounts.py` が持つ SQLite です(4.12)。ファイルが無ければ、表を作り、1 回だけ(`meta` の `seeded`)fixtures の会員のログインと、
シナリオのユーザーの連携を入れます。時刻は UTC の ISO 8601 です。

| 表 | 列 | 中身 |
|---|---|---|
| `logins` | `provider_id`(主キー)、`login_id`(一意)、`password_hash` | 事業者の会員のログイン |
| `login_failures` | `login_id`(主キー)、`failures`、`last_failed_at`、`locked_until` | ログインID ごとの、続けてまちがえた数とロック(会員にいない ID も) |
| `nonces` | `nonce_hash`(主キー)、`provider_id`、`link_token_hash`、`expires_at`、`used_at` | 事業者が作った nonce。期限から 10 分過ぎたものは、次に作るときに消す |
| `link_tokens` | `link_token_hash`(主キー)、`user_id`、`expires_at` | bot が LINE からもらって本人に出した linkToken。期限の過ぎたものは次に覚えるときに消す |
| `links` | `user_id`(主キー)、`provider_id`、`linked_at` | 連携の表。`user_id` は aica のユーザーID(`l-…`、`w-…`、シナリオユーザー)。LINE の userId は持たない |
| `meta` | `key`、`value` | 種を入れたか(`seeded`) |

`links` と `link_tokens` の行は、最後の利用から 180 日を過ぎた人の分を掃除が外し(`Accounts.forget_users`)、その後に VACUUM します(`Accounts.vacuum`、4.6)。

## 6. 並行と排他

- **ユーザーの排他**: `LineRuntime._locks[user_id]`(`asyncio.Lock`)。1 人のターンは 1 つずつ進みます。Web サーバーは、会話を読む、
  事業者の状態を初期に戻す、取り消す、消すときも `user_lock` を取ります(進行中のターンと交差させない)。「すべて消す」は全員分を取ります
- **事業者の状態**: `State` は毎回ファイルを読み、`update` は `fcntl.flock`(`state.lock`)の中で読む、変える、書くを行います。書くときは
  プロセスごとの一時ファイルから置き換えます(`State._write`)。メモリには持ちません。読むだけの `user` もロックを取ります
- **会話**: `AsyncSqliteSaver` の 1 つの接続です。`_erase` は saver の `lock` を取り、1 つのトランザクションで消します
- **ターン数**: `DailyQuota._lock`(`threading.Lock`)の中で数えて書きます。ファイルは一時ファイルを使わずに書き直します(R18)
- **費用台帳**: `Ledger._lock` の中で 1 行を追記します。期間で消す掃除の書き直し(`fold_old`)も同じロックの中です
- **期間で消す掃除**: `app.state.purge_lock`(`asyncio.Lock`)で 1 つずつ走ります。会話は、そのユーザーの `user_lock` の中で消します。
  180 日を過ぎた人は、その人たちとシナリオユーザーの `user_lock` を名前の順にまとめて取ってから消します(「すべて消す」と同じ順なので、互いに待ち合っても止まりません)。
  ロックを取った後と、事業者の状態から外す読み書きの中で、もう一度期限を確かめます(対象を決めた後に使われた人を消さない)
- **事業者の行動の元データと要約**: 最初の準備(要約が無いときのシナリオの元データとバッチ)は `provider_events.lock` の `fcntl.flock` の中で 1 回だけ行います。
  要約は別の名前のファイルに作ってから置き換えるので、ロックを取らずに読む側は、準備が終わるまで要約が無いと見てロックを待ちます。
  追記は SQLite の 1 つのトランザクションです。`behavior.record` は元データに追記してから `State.update` で `provider_writes` に足します
  (準備は `state.lock` を取らず、`State.update` の中では `stores` を呼ばないので、2 つのロックは入れ子になりません)
- **ログインと連携の表**: `Accounts` の書く処理は、どれも `BEGIN IMMEDIATE` のトランザクションです。nonce を使い終わりにして `links` に
  書くまでが 1 つなので、同じ nonce を 2 つのプロセスが同時に使っても、連携するのは 1 回だけです。表を作って種を入れるのは、プロセスごとに
  ファイル 1 つにつき 1 回で、種を入れたかを同じトランザクションの中で確かめます
- **LINE の再送**: `SeenEvents._lock`(`threading.Lock`)の中で、受けたかを確かめて覚え、ファイルに書きます
- **音声相談の待ち合わせ**: ユーザーごとの `asyncio.Condition`(`app.state.voice_ready`)。結果が届いたら `notify_all` します
- **プロセスのメモリにあるもの**: `_locks`、`_threads`、`_running`、`voice_ready`、`unread_uploads`、`Ledger.rows`。Web プロセスは
  1 つだけの前提です(HLD 7 章、R12)
- 事業者の状態の読み書きは同期の呼び出しで、Web サーバーの非同期の処理の中からも呼びます(R8)

## 7. 外部の呼び出しと費用

| 呼び出し | 呼ぶところ | API とモデル | いつ | 台帳 |
|---|---|---|---|---|
| エージェント | `LineRuntime._turn` | Anthropic Messages `claude-sonnet-5-5`(既定)か OpenAI Responses `gpt-6-sol` | ターンごとに 1 回以上(ツールを呼ぶたび) | 費用台帳 |
| 履歴書の読み取り | `resume_intake.extract._extract` | Anthropic Messages `claude-sonnet-5-5`(既定。`RESUME_INTAKE_MODEL`)か OpenAI Responses `gpt-6-sol`。テキストのある PDF はテキストだけ(4.3) | アップロードごとに 1 回 | 費用台帳 |
| 意味検索の問い合わせ | `provider_mcp.embedding._api_embed`(事業者の子プロセス) | OpenAI Embeddings `text-embedding-3-large`、1024 次元、1 回 5 秒で打ち切り、1 回だけ再試行 | `recommend_jobs` の keywords ごとに 1 回(同じ文はプロセスの中で 512 件まで覚える) | なし(R19) |
| 求人のベクトル | `scripts/gen_job_vectors.py` | 同上 | 人が回す | なし |
| 音声の文字起こし | `voice_resume.stt.create_stt` | Deepgram `nova-3`(ストリーミング) | 相談の間ずっと | なし(R6) |
| 音声アドバイザー | `voice_resume.agent.entrypoint`(`voice_llm.create_llm`) | Anthropic Messages(ストリーミング)`claude-sonnet-5-5`(既定。思考を切る)か OpenAI Chat Completions `gpt-6-sol`(`reasoning_effort=none`) | 本人の発話ごと | なし(R6) |
| 読み上げ | 同上 | Cartesia `sonic-3.5` | アドバイザーの発話ごと | なし(R6) |
| 下書き | `voice_resume.drafter.build_draft` | Anthropic Messages `claude-sonnet-5-5`(既定。effort `low`)か OpenAI Responses `gpt-6-sol` | 相談の終わりに 1 回 | なし(R6) |
| 調べもの | `ResumeAdvisor._search` | Anthropic Messages `claude-sonnet-5-5` + `web_search_20260209`(既定。`max_uses` 2、dynamic filtering なし、思考を切る)か OpenAI Responses `gpt-6-sol` + `web_search`(`search_context_size=low`) | 本人が聞いたとき | なし(R6) |
| 平均時給の参考データの更新 | `scripts/voice/update_wage_reference.py` | 常に OpenAI Responses `gpt-6-sol`(`VOICE_RESUME_WAGE_UPDATE_MODEL`)+ `web_search`。web 検索と構造化出力を 1 回で使うため | 人が年 1 回くらい回す | なし |
| 部屋 | ブラウザ、ワーカー | LiveKit Cloud | 相談ごと | なし |
| LiveKit のブラウザ用ライブラリ | `talk-core.js` | jsDelivr の `livekit-client@2` | シートを開いたとき | -(R11) |
| LINE の入力中の表示、返信、push | `server._line_user_events`(`line_channel.LineApi`) | LINE Messaging API(`api.line.me`)。1 回 10 秒で打ち切り | LINE のイベントごと。push は返信トークで返せなかったときだけ | なし。push は LINE 公式アカウントの月のメッセージ数に数えられる |
| Google カレンダー | `line_runtime.gcal.mcp.CalendarMcp.call`、`oauth.GoogleOAuth` | Google の Calendar MCP(Streamable HTTP。1 回 20 秒で打ち切り)と OAuth の口(1 回 10 秒) | つないだ人の空き時間の確認、承認した予定の作成、接続と切断 | なし(Standard Tier は無料。1 日 5,000 回まで) |
| レジュメ・アーケードの AI | `resume_arcade.stages.run`(`line_runtime.llm.parse`) | 反応は Anthropic `claude-haiku-5-5`(既定)か `gpt-6-luna`、まとめは `LINE_SIM_MODEL` | 遊びの段ごと | 費用台帳 |
| 模擬ユーザー、ジャッジ | `evals.run.sim_reply`、`evals.judge` | Anthropic `claude-sonnet-5-5`(既定)か `gpt-6-luna` | 評価のときだけ | 予算台帳 |

外のサービスに残る量を減らす設定です([privacy.md](../design/privacy.md) の 3.2)。どれも呼ぶところで固定し、環境変数では変えません。

| サービス | 設定 | 呼ぶところ | 効き目 |
|---|---|---|---|
| OpenAI Responses | `store=False` | `openai` のときの、エージェント(`agent.build_model`)、履歴書の読み取り、下書き、調べもの。常に OpenAI の平均時給の更新(`voice_resume.wages.fetch_reference`)、模擬ユーザーとジャッジ、レジュメ・アーケードの AI の段(`line_runtime.llm`) | 応答を OpenAI に残さない。前の応答を ID で参照できなくなる |
| OpenAI Responses(エージェント) | `include=["reasoning.encrypted_content"]` | `agent.build_model` | 残さない応答の reasoning を、暗号化した中身で受け取る。langchain-openai が次の呼び出しで送り返す(中身の無い reasoning と、メッセージの ID は送らない)。会話の記録にも暗号化したまま残る |
| OpenAI Chat Completions(音声アドバイザー) | `store=False` | `voice_resume.voice_llm.create_llm`(`VOICE_RESUME_PROVIDER=openai` のとき) | 既定も残さないが、明示する |
| Deepgram | `mip_opt_out=True` | `voice_resume.stt.create_stt` | 声を改善プログラム(Model Improvement Program)に使わせない。先方は処理の間だけ持つ |
| LiveKit Cloud | `AgentSession.start(record=False)` | `voice_resume.agent.entrypoint` | 録音、文字起こし、ログを Agent Observability に送らない。指定しないとプロジェクトの設定に従う |

エージェントが `store=False` で 2 ターン以上の会話を続けられることは、`tests/test_openai_store.py` が偽の OpenAI で確かめます。
偽の OpenAI は、`previous_response_id`、ID だけのメッセージ、中身の無い reasoning、reasoning を伴わないツールの呼び出しを断ります。
最後の決まりは本物の API で確かめていない推測です([privacy.md](../design/privacy.md) の 3.2)。
OpenAI の Zero Data Retention は申し込んでいません(人が決める)。

Anthropic(既定)への送り方です。SDK を直に呼ぶところ(`line_runtime.llm`。模擬ユーザー、ジャッジ、ゲームの AI、履歴書の読み取り、音声相談の下書き)は、構造化出力
(`messages.parse` の `output_format`。SDK が `output_config.format` にする)で受け、ツールの強制は使いません。
`llm.thinking_kwargs` が effort を thinking と `output_config.effort` にします。

| effort | `claude-sonnet-5-5` | `claude-haiku-5-5` | 使うところ |
|---|---|---|---|
| `none`(思考を切る) | `thinking: between_tools`、effort `low` | `thinking: disabled`、effort `low` | 模擬ユーザー、ゲームの中の反応、履歴書の読み取り、音声の会話、調べもの |
| `low` など | thinking を送らない(adaptive)、その effort | 同じ | ジャッジ、ゲームのまとめ、音声相談の下書き |

1 回しか送らない中身(履歴書のファイル、相談の文字起こし)には、キャッシュの区切りを付けません(`llm.parse` の `cache=False`)。
音声の会話は LiveKit のプラグイン(`livekit-plugins-anthropic`。livekit-agents と同じ 1.8 系)で送ります(`voice_resume/voice_llm.py`)。

- プラグインは `thinking` と `output_config` を引数に持たないので、`ClaudeLLM.chat` が毎回の `extra_kwargs` に足します
- キャッシュはプラグインの `caching="ephemeral"` で、ツールの最後、system の最後、最後の返事とその前の本人の発話に区切りを付けます。
  音声の指示(区分の playbook つき)は長いので、2 回目の返事から前置きをキャッシュから読みます
- プラグインは思考のブロック(`between_tools` の途中の短い報告を含む)を読み上げず、会話の記録にも残さないので、次の呼び出しにも
  送り返しません。思考を任せる(adaptive)と、ツールの呼び出しの後に思考のブロックを返せないので、思考を切ります(推測。実 API では未確認)
  - 気をつけること: Claude Sonnet 5.5 は、ツールを呼ぶ前の 1〜2 文より長い文を、思考のブロック(途中の報告)で返します。
    「〜で探しますね。少しお待ちください」のような前置きが長いと、その分は読み上げられず、検索の間は黙ったままになります
    (Anthropic の移行の資料による。実機では確かめていない)
- ツールの選び方は強制しません(プラグインは Sonnet 5.5 への `tool_choice` の any / tool を auto に直す)
- ツールの形は strict にしません(`_strict_tool_schema=False`)。プラグインの既定の strict の形は、省ける引数をすべて null との union に
  するので、アドバイザーの 7 つのツールでは union の引数が 47 個になり、Anthropic の上限(16 個)を超えて毎回 400 になりました
  (2026-10-26 に実 API で確かめた)

調べものの web 検索は 1 回 $0.01 で、結果の分の入力トークンも払います(2026-10-26 の Anthropic の資料)。`max_uses` が 2 なので、1 回の
調べものの検索の費用は $0.02 までです。この版の既定の dynamic filtering(コードを実行して結果を絞る)は、`allowed_callers: ["direct"]` で
切ります。同じ問いを 1 回ずつ比べると、絞る方は 12.1 秒・入力 30,521 トークン・$0.076、切った方は 5.5 秒・11,748 トークン・$0.037 でした
(2026-10-26。1 回ずつなので、ばらつきは測っていない)。検索の結果は日本向けにします(`user_location` は国 JP と時間帯だけで、本人の場所は送りません)。
長い検索で返事が止まったら(`pause_turn`)、止まった返事を送り返して続きを受け取ります(1 回まで。`max_uses` は呼び出しごとに数え直すと
みられるので、検索は多くても 4 回。推測)。続けても止まったままなら、調べものの失敗として伝えます。

キャッシュの区切り(5 分)は、system の後と最後(top-level の `cache_control`)の 2 か所です。指示が同じで答えだけが変わる呼び出し
(ゲームの段)は指示を、会話が伸びる模擬ユーザーと同じ会話を 2 回見るジャッジは前の呼び出しの分を、2 回目からキャッシュから読みます。
模擬ユーザーの最後がアシスタントの沈黙(音声の probe)なら、`SILENT_AGENT` を user として足します(assistant で終わると prefill として 400)。エージェント(1.1)と合わせて、
送る中身が 400 にならないことと、2 回目からキャッシュを読むことは `tests/test_anthropic_request.py` が偽の Anthropic で確かめます。
Anthropic の API は、商用の入出力を既定で学習に使わず、30 日以内に消します([privacy.md](../design/privacy.md) の 2.2)。

料金表は `line_runtime/ledger.py` の `PRICES` が正で、評価の計測(`evals/meter.py`)も同じ表を使います(1M トークンあたり、`gpt-6-sol` と
`claude-sonnet-5-5` は入力 $2、出力 $10、`gpt-6-luna` と `claude-haiku-5-5` は $0.1、$0.5。`claude-haiku-5-5` はプロンプトが 100K トークンを
超えると $0.5、$2.5)。モデル名は一番長く一致する名前で引きます。キャッシュの書き込みは入力の 1.25 倍、読みは 0.1 倍(Sonnet 5.5 なら $0.20)です。
評価の計測は `messages.parse`(模擬ユーザーとジャッジ)も包みます(`create` を通らないため)。
web 検索は 1 回 $0.01 で数えます。`resume_intake/config.py` にも同じ単価が別にあります(R13)。

### 7.1 音声の部品の設定

どれも `voice_resume/config.py` が環境変数から読みます。

| 設定 | 環境変数 | 既定 |
|---|---|---|
| STT の提供元とモデル | `VOICE_RESUME_STT_PROVIDER`、`VOICE_RESUME_STT_MODEL` | `deepgram`、`nova-3`(`openai` なら `gpt-4o-transcribe` など) |
| STT の用語 | `VOICE_RESUME_STT_KEYTERMS`(カンマ区切り) | 時給、下限、シフト、品出し、ホール、キッチン、求人、履歴書 |
| プロバイダ | `VOICE_RESUME_PROVIDER` | `LINE_SIM_PROVIDER` の値(既定 `anthropic`)。`openai` で前の構成に戻る |
| 会話の LLM | `VOICE_RESUME_LLM_MODEL`、`VOICE_RESUME_LLM_REASONING_EFFORT`、`VOICE_RESUME_LLM_MAX_TOKENS` | `claude-sonnet-5-5`(openai なら `gpt-6-sol`)、`none`(思考を切る。gpt-6-sol はツールを使うとき必要)、4096 |
| 下書き | `VOICE_RESUME_DRAFT_MODEL`、`VOICE_RESUME_DRAFT_EFFORT` | `claude-sonnet-5-5`(openai なら `gpt-6-sol`)、`low`(Anthropic だけ) |
| 調べもの | `VOICE_RESUME_RESEARCH_MODEL`、`VOICE_RESUME_RESEARCH_MAX_USES` | `claude-sonnet-5-5`(openai なら `gpt-6-sol`)、2 回(Anthropic だけ) |
| 平均時給の参考データの更新 | `VOICE_RESUME_WAGE_UPDATE_MODEL` | `gpt-6-sol`(常に OpenAI) |
| 読み上げ | `VOICE_RESUME_TTS_MODEL`、`VOICE_RESUME_TTS_VOICE`、`VOICE_RESUME_TTS_SPEED` | `sonic-3.5`、日本語のボイス、0.9 |
| ターンの判定 | `VOICE_RESUME_MIN_ENDPOINTING_DELAY`、`VOICE_RESUME_MAX_ENDPOINTING_DELAY` | 0.8 秒、6 秒 |
| 割り込み | `VOICE_RESUME_MIN_INTERRUPTION_DURATION`、`VOICE_RESUME_FALSE_INTERRUPTION_TIMEOUT` | 0.8 秒、1.5 秒 |
| 結果を返す先 | `VOICE_RESUME_TALK_URL` | `http://127.0.0.1:8030` |
| ファイルの書き出し | `VOICE_RESUME_WRITE_FILES` | 書かない。`1` のときだけ書く(開発用。5.4) |
| 出力先 | `VOICE_RESUME_OUT_DIR` | `data/voice-resume/` |
| 1 回の相談の長さ | `VOICE_RESUME_MAX_SESSION_MINUTES` | 10 分。時間が来たら、途中の締めの返答を待ち、下書きを保存していないか締めの返答をまだ作っていなければ時間切れの締めの返答を作る(どちらも最大 90 秒待つ)。そのあとセッションを閉じて部屋を消し、ジョブを終える(`agent.SessionGuard`。ジョブの終わりにトークへ `ended` を知らせる) |
| 1 回の相談の web の調べもの | `VOICE_RESUME_MAX_WEB_SEARCHES` | 5 回(`web_research`、`wage_average`、`research_company` の合計) |
| 同時に受ける相談の数 | `VOICE_RESUME_MAX_JOBS` | 4(`load_fnc` が動いているジョブの数 × 単位を返し、`load_threshold` = `VOICE_RESUME_MAX_JOBS` × 単位で満員を報告する。単位は `VOICE_RESUME_MAX_JOBS` 以上の最小の 2 の累乗の逆数(4 なら 1/4、6 なら 1/8)。1 / `VOICE_RESUME_MAX_JOBS` だと、6 などのとき足し算の丸めで 1 件多く受ける。温めておくプロセスも 4 つにする(`num_idle_processes`。ジョブが 0 個の間、livekit-agents は起動前の依頼 1 件の負荷を `load_threshold` / `num_idle_processes` と見積もるので、`dev` の既定の 0 のままだと、最初のジョブが起動するまでの数秒に来た 2 件目を断る)。`dev` でも同じ。LiveKit Cloud の上でワーカーを動かすときは、livekit-agents が `load_fnc` と `load_threshold` を既定に戻すので効かない) |
| 相談 1 つのメモリの上限 | `VOICE_RESUME_JOB_MEMORY_LIMIT_MB` | 2000 MB(超えたらそのジョブを止める。0 で上限なし) |

STT は聞き間違い(「時給の下限」が「地球の加減」になるなど)を比べて nova-3 と keyterm に決めました(旧リポジトリの task 37、
`scripts/voice/eval_stt.py`)。
本番の STT は Deepgram に固定します(`render.yaml` で `VOICE_RESUME_STT_PROVIDER=deepgram`)。`openai` は開発の比較用で、声そのものが OpenAI に届きます。
`openai` に替えるなら、プライバシーポリシーの OpenAI に送る情報に声を足し、音声相談の同意の文言も直します([privacy.md](../design/privacy.md) の 3.2)。

### 7.2 音声相談の費用の目安

1 回 5 分の相談で $0.2 前後と見積もっています。単価は 2026-09 時点の各社の公表価格で、このリポジトリでは測っていません(R6)。
LLM を Claude Sonnet 5.5 にしても単価は gpt-6-sol と同じです(task 236)。会話は 2 回目の返事から前置きをキャッシュから読みます。
2026-10-26 に `scripts/voice/tool_call_probe.py` の 2 つの場面(条件を外して探す、調べもの)を、本物の `AgentSession` とアドバイザーの
指示とツールで 2 回ずつ回した結果です(STT、TTS、LiveKit は通さない。1 回の本人の発話に、LLM の呼び出しが 2 回)。

| モデル | 同じ返事でツールを呼んだ | 最初のトークンまで(中央値 / 最大) | 4 回の費用 | 入力 2.1〜2.4 万トークンのうちキャッシュから読んだ分(2 回目) |
|---|---|---|---|---|
| `claude-sonnet-5-5`(既定。between_tools、effort low) | 4 / 4 | 1.55 秒 / 1.97 秒 | $0.062 | 98〜99% |
| `claude-haiku-5-5`(disabled、effort low) | 4 / 4 | 0.71 秒 / 0.81 秒 | $0.003 | 98〜99% |

どちらも「探しますね」「少し調べますね」と言ってから同じ返事でツールを呼び、その前置きは読み上げに渡りました。
1 回目は前置き(指示とツール)のキャッシュの書き込みで、Sonnet 5.5 は $0.038 でした。

| 部品 | 見積もり |
|---|---|
| STT(Deepgram nova-3、$0.0077/分) | 5 分で約 $0.04 |
| LLM(claude-sonnet-5-5 か gpt-6-sol、往復 10 回、入力 3 万、出力 2 千トークンほど) | 約 $0.08 |
| 読み上げ(Cartesia、1,500〜2,500 字) | $0.06〜0.10 |
| 下書き(claude-sonnet-5-5 か gpt-6-sol) | 約 $0.03 |
| 調べもの(1 回) | gpt-6-sol で約 $0.02、7〜10 秒。claude-sonnet-5-5 は 1 回測って $0.037、5.5 秒(検索 1 回。task 236) |
| LiveKit Cloud | 無料枠の中 |

Deepgram の改善プログラムから外れる(`mip_opt_out=true`)と割引がなくなる、と設計メモ([privacy.md](../design/privacy.md) の 2.2)にあります。
2026-10-25 に Deepgram の改善プログラムの文書と料金のページを見ましたが、外れたときの単価の違いは書かれていませんでした(不明)。
上の STT の見積もりは、料金のページで打ち消し線の付いた高いほうの単価($0.0077/分。手元の計測 `scripts/voice/e2e_audio_session.py` の「正価」と同じ)で数えているので、割引が無くても変わりません。

## 8. 失敗の扱い

| 失敗 | 扱い | 場所 |
|---|---|---|
| ターンの途中の例外(LLM、MCP) | JSON の口は `ValueError` だけ 400、ほかは 500。NDJSON は `error` の行。使ったターンは返さない | `turn.run`、`event`、`event_stream` |
| 画面との接続が切れた | ターンは最後まで進めて会話を保存する | `LineRuntime.handle_stream`、`_running` |
| 別のタブで会話が替わった | LLM を呼ばず stale。使ったターンは返す | `turn.stale_thread`、`LineRuntime._turn`、`DailyQuota.refund` |
| ターン数の上限 | LLM を呼ばずに案内の返信(`limit_reply`)か 429 | `DailyQuota.try_take` |
| プッシュを送れない | `sent: false` と理由。上限なら事業者に聞く前に止める | `push_trigger`、`turn.run` |
| 意味検索が使えない(キーが無い、失敗、時間切れ) | 部分一致に戻る。失敗は覚えない | `embedding.embed_query`、`logic._keyword_filter` |
| 求人のベクトルが古い | その求人は部分一致だけで探す | `embedding.similarities` |
| エージェントが一覧に無い値を渡した | `error` と使える値を返し、指定し直させる | `logic._job_type_error` など |
| 構造化出力が無い | 「(返信を生成できませんでした)」 | `runtime.render` |
| モデルが事業者の返していない求人を指した | カードにせず `unknown_job_ids` に出す | `runtime.render` |
| 履歴書を読み取れない(API の失敗) | 502。事業者に何も書かない | `server.resume_upload` |
| 履歴書から何も読めない | 前の読み取り結果を残し、読めなかった前提で 1 問 | `server.resume_upload`、`event_input` |
| 消す途中で失敗 | 会話は 1 つのトランザクション。もう一度押せばやり直せる順で消す | `LineRuntime._erase`、`profile_forget`、`profile_resume_delete` |
| 事業者の MCP に繋がらない(音声) | 相談は始まる。`propose_jobs` は「提案できない」と LLM に伝え、会話を締めさせる | `voice_resume.agent.entrypoint`、`ResumeAdvisor.propose_jobs` |
| カレンダーの空き時間を見られない(MCP、トークンの更新) | ターンは続ける。エージェントには `failed` を返し、本人に見せる一文は `render` が吹き出しに足す | `CalendarService._guarded`、`runtime.render` |
| カレンダーの接続が切れた(`invalid_grant`) | トークンを消し、つなぎ直しを案内する | `CalendarService._token` |
| `data/calendar.db` を読めない | つないでいない人と同じ動きにする。壊れていたら消して作り直す。「すべて消す」では、消せなければ 500 で何も消さない | `CalendarService._read`、`CalendarStore.reset_if_broken` |
| 予定を作れなかった(作る前に断られた) | 案を `pending` に戻す。もう一度押せる | `CalendarService.approve` |
| 予定を作れたか分からない(答えが来ない、道具の中の失敗、途中の再起動) | 案を `unknown` にし、やり直さない。本人に Google カレンダーを見てもらう | `CalendarService.approve`、`CalendarStore.interrupted` |
| 事業者の要約か playbook が読めない(音声) | 確認なし、`FALLBACK_PLAYBOOK` で始める | `prepare_advisor`、`advisor_instructions` |
| 求人の検索の失敗(音声) | 警告のログを出し、LLM に伝えて会話を締めさせる | `ResumeAdvisor.propose_jobs` |
| 保存、記録、調べものの失敗(音声) | 警告のログを出し、LLM に伝えて会話を続ける | `ResumeAdvisor` の各ツール |
| 下書きの保存の失敗 | 決まった文で LLM に謝らせる(例外の文は LLM にも渡さない)。トークへは送らない | `finalize_interview` |
| 結果をトークに届けられない(410) | 事業者に記録せず、書いたファイルを消す | `ResumeAdvisor._deliver_to_talk` |
| 結果をトークに届けられない(ほか) | 警告のログだけ。会話の段階の結果は記録する(「すべて消す」の前の部屋なら事業者が断る)。下書きは開発で書き出したときだけファイルに残る(R20) | 同上 |
| 画面へのデータチャネルの失敗 | 無視して音声を続ける | `ResumeAdvisor._publish` |
| LINE の署名が無い、違う | 400。エージェントを動かさず、何も書かない | `server.line_webhook` |
| LINE の同じイベントが再送された | 200 を返して捨てる | `line_channel.SeenEvents` |
| LINE のターンの途中の失敗 | `FAILED_TEXT` を返す。使ったターンは返さない。ログは例外の型名だけ | `server._line_turn`、`_line_user_events`、`_line_upload_turn` |
| LINE の返信トークで返せない(断られた、つながらない) | push で返す | `LineApi.send`、`LineApi._post` |
| LINE の返信の応答が来ない | 届いたかもしれないので push しない(警告のログ) | `LineApi.send` |
| LINE がメッセージの形を断った | `FAILED_TEXT` だけを push する。それも届かなければ警告のログだけ(本文とユーザーIDは出さない) | `LineApi.send` |
| `data/line_events.json` が壊れている | 警告のログを出し、空から始める | `SeenEvents.__init__` |
| 評価の 1 シナリオの失敗 | その回を `status: error` にして次へ。払った分は予算台帳に載せる | `evals.run.main` の `run_one`、`to_run`、`run_cases` |

### ログに値を出さない

ログに出してよいのは、ユーザーID、イベントや処理の種類、件数、値があるかないか、例外の型名だけです([設計メモ](../design/privacy.md)の 3.4)。
ログはホスティングの決まりで残り、本人が消せないからです。新しくログを足すときも、この決まりに従います。

- 本人の発言、希望、文字起こし、ファイル名は出しません。値は「あり / なし」や項目の数にします(例: 面談の開始の `前回の希望=あり(2 項目)`)
- 例外は `type(exc).__name__` だけを出し、例外の文も `logger.exception` のトレースバックも出しません。API のエラーの文に送った本文が、
  `ValidationError` の文にモデルの出力が入ることがあるからです。LLM に返すツールの結果にも、例外の文を入れません
- 本番では SDK のロガー(`livekit`、`openai`、`anthropic`、`httpx`、`httpcore`、`aiosqlite`、`langchain`、`langgraph`、`mcp` など。
  一覧は `log_policy.SDK_LOGGERS`)を WARNING にします(`log_policy.quiet_sdk_loggers`)。INFO や DEBUG で、送った本文や応答、
  会話の保存の中身を出しうるからです。Web プロセスは起動でいつも(`server.main`)、音声ワーカーは `start`(コンテナが使う)のときだけ
  (`voice_resume.agent.configure_logging`)にします。手元の `dev` は livekit-agents の既定のまま、SDK の INFO も出ます。
  livekit-agents の CLI は、レベルの無い自分とプラグインのロガーを起動のレベルにするので、もうある下のロガーにもレベルを付け、
  後から読み込むプラグイン(Deepgram の STT はジョブの中で読む)は登録のときに WARNING にします
- uvicorn のアクセスログ(IP、パス、クエリ)は残します。値は 10 分で切れる linkToken と番号だけです

## 9. 守る約束(テストで確かめているもの)

1. 求人カードは事業者のツールが返した求人だけです(`tests/test_render.py`、`tests/test_handle.py::test_recommended_jobs_come_back_as_cards`)。
   音声の結果も事業者の求人データで作り直します(`tests/test_voice.py::test_record_voice_result_rebuilds_cards_from_provider_jobs_only`)
2. 事業者のツールの `line_user_id` は会話のユーザーに固定されます(`tests/test_isolation.py::test_provider_tools_are_pinned_to_the_conversation_user`)
3. ブラウザの口は正しい Cookie が要り、他人のユーザーIDでは読めず話せません(`tests/test_isolation.py`、`tests/test_multiuser.py`、
   `tests/test_profile_page.py::test_another_users_profile_can_be_neither_read_nor_changed`)。本人のデータの URL にユーザーIDは載りません
   (`test_links_to_a_users_data_carry_no_user_id`)
4. `POST /api/voice/result` は内部の鍵が要り、ワーカーは鍵を付けて送ります(`test_server_to_server_route_needs_the_shared_key`、
   `test_the_voice_worker_sends_the_shared_key`)
5. ターン数の上限を超えたら LLM を呼ばず、どの数にも数えません。IP と全体の上限、IPv6 の /64、詐称した `X-Forwarded-For` も確かめます
   (`tests/test_quota.py`)。音声相談とアップロードも 1 ターンです(`test_voice_start_counts_against_the_daily_quota`、
   `tests/test_resume_upload.py::test_upload_counts_against_the_daily_quota`)
6. 会話の番号は再起動しても戻らず、消すのはそのユーザーの会話だけです(`tests/test_runtime_threads.py`)
7. 画面との接続が切れてもターンは最後まで進みます(`tests/test_handle.py::test_turn_finishes_even_if_the_client_stops_listening`)
8. 断っていない人を wait にしません(`tests/test_provider.py::test_wait_without_refusal_words_is_not_recorded`)。音声側からは記録できません
   (`ProviderMCP.record_conversation_outcome`、`tests/voice/test_provider_mcp.py::test_record_conversation_outcome_refuses_wait_client_side`)
9. 個人情報: 読み取り結果と下書きの `personal` は空です(`test_save_resume_upload_blanks_personal_and_scrubs_pii`、
   `tests/voice/test_drafter.py::test_finalize_envelope_has_blank_personal`)。希望には電話、メール、住所らしい値を保存しません
   (`tests/test_provider.py::test_preferences_reject_unknown_keys_and_pii`、`::test_preferences_accept_numbers_and_reject_addresses`)。
   フォーム(`logic.resume_form`)は、個人情報の項目名と、値の電話、メール、住所らしい所を断ります
   (`::test_resume_form_rejects_pii_in_values_of_other_fields`、`::test_resume_form_rejects_address_like_values`)。
   希望の保存、まとめを直す、フォーム、雇用区分の根拠は、同じ決まり(`resume_draft/pii.py`)で見分けます
   (`tests/test_isolation.py::test_one_address_rule_for_preferences_summary_form_and_track`)。
   トークの発言(Web、LINE、`handle` を直に呼ぶとき)の電話、メール、住所らしい所は、LLM に送る前と会話を保存する前に伏せ、
   ふつうの条件の言い方と求人カードのボタンの文は伏せず、伏せても求人の検索は続きます(`tests/test_redact_before_send.py`)。
   住所らしい所は住む言葉と同じ文のときだけ伏せ、電話とメールはいつも伏せます(`::test_addresses_are_redacted_only_with_words_about_where_the_user_lives`)。
   system prompt にユーザーIDは無く、ツールは `me` のまま本人の分に届き、事業者のツールの結果にもユーザーIDは入りません
   (`::test_system_prompt_has_no_user_id_and_tools_still_reach_this_user`、`::test_provider_tools_do_not_return_the_user_id`)。
   音声相談の調べものの問いに電話、メールか、住む言葉が無くても番地まである住所の形があれば調べず、番地の無い地名は調べます
   (`tests/voice/test_advisor.py::test_research_with_personal_values_is_refused_without_searching`、
   `tests/test_redact_before_send.py::test_research_queries_with_an_address_shape_are_personal_without_words_about_living`)。
   全角の電話番号も `has_pii` で見つけます(`test_fullwidth_and_long_vowel_phone_numbers_are_caught`)。
   電話番号は書き方によらず伏せ(`(03)1234-5678`、`+81 90-1234-5678`、`090 1234 5678` など。
   `tests/test_redact_before_send.py::test_phone_numbers_are_redacted_however_they_are_written`)、
   番号の後ろに単位の字で始まる語(`月曜`、`日中`、`本人`)が続いても伏せ(`::test_a_word_after_a_phone_number_does_not_let_it_through`)、
   単位の付いた数や日付(ドットで書いた期間も)は伏せません(`::test_numbers_that_are_not_phone_numbers_are_kept`)。
   日本語に続けて書いたメールは、メールの所だけを伏せます(`::test_a_mail_address_written_right_next_to_japanese_redacts_only_the_address`)。
   読み取りと下書きは、同じ LLM の出力から同じ形の Resume Draft を出し、全角で書いた電話、メール、郵便番号も消します。
   envelope の形(`format_version` を含む)と、LLM に送るスキーマは固定値と同じです(`tests/test_resume_draft.py`)。
   テキストのある PDF は、テキストだけを送り、画像とファイルを送りません。テキストだけでは中身が欠ける PDF は、ファイルをそのまま送ります
   (`tests/test_resume_upload.py::test_upload_of_text_pdf_sends_only_its_text`、
   `tests/test_resume_intake.py::test_pdf_without_usable_text_is_sent_as_file`、`::test_pdf_too_large_to_parse_is_sent_as_file`、
   `::test_crafted_pdf_is_rejected_cheaply`)
10. 音声の写し(職種、エリア、雇用区分、希望の項目)は事業者と同じです(`tests/voice/test_jobs.py` の `*_match_line_sim`)
11. 会話の決まりの値は playbook、事業者の Prompt、評価の形式の判定で同じです
    (`tests/test_playbook.py::test_conversation_rules_match_between_playbooks_prompt_and_eval_format_checks`)
12. 求人のベクトルは求人のデータと合っています(`tests/test_embedding.py::test_job_vectors_file_is_in_sync_with_the_job_data`)
13. 「すべて消す」と履歴書を消すことは、途中で失敗しても、もう一度押せばやり直せ、古いリンクが新しい結果を開きません
    (`tests/test_profile_page.py` の `test_forget_all_*`、`test_a_close_that_fails_midway_*`、`test_forget_all_keeps_the_link_numbers_*`)
14. 雇用区分の切り替えの表示は事業者の記録から作り、返信の文からは推測しません
    (`tests/test_track_switch.py::test_the_switch_comes_from_the_provider_record_not_from_the_reply_text`)
15. 予算台帳が $4 に達したら評価は次のシナリオを始めず、止めても払った分を載せます(`tests/test_eval_harness.py`)
16. 音声の検索のために外した条件と推測した職種は、本人の希望として保存しません
    (`tests/voice/test_advisor.py::test_relaxed_or_guessed_search_conditions_are_not_saved_as_wishes`)
17. `POST /api/event` と `POST /api/event/stream` は、同じ入力に同じ判定(許可、プッシュの見送り、stale、ターン数の上限、400)を返し、
    違うのは書き出しの形と例外の扱いだけです(`tests/test_event_turn.py`)
18. 本番のユーザーの事業者の記録と期間の判定は実際の時刻で、シナリオユーザーと評価のユーザーは `SIM_NOW` です(`tests/test_clock.py`)
19. LINE の webhook は、署名が合うときだけエージェントを動かし、同じイベントに 2 回答えず、返信は 1 回だけ届きます。LINE のユーザーは
    実際の時刻を使い、匿名ユーザーIDとシナリオユーザーと重ならず、LINE の userId はどのファイルにも残りません。設定が無ければ 404 です
    (`tests/test_line_webhook.py`)。LINE のテキストは、最後のやりとりから 29 分なら同じ会話、31 分なら新しい会話で、新しい会話にも
    保存した希望と相談のまとめが渡ります(`::test_text_continues_within_30_minutes_and_starts_a_new_conversation_after`、
    `::test_new_conversation_after_30_minutes_still_gets_saved_preferences_and_the_consultation_summary`)。
    「データを見る」は LLM を呼ばずに保存している中身を返し、「データを消す」は確かめの「すべて消す」を押したときだけ、Web の「すべて消す」と
    同じ状態にします。文で書いた「すべて消す」、やめた、期限切れ、ほかの人の、2 回目の確かめでは消さず、`unfollow` でも消しません
    (`tests/test_line_data.py`)
20. 行動の元データのイベントは追記だけです(`tests/test_provider_events.py::test_events_are_append_only`)。生成器は同じ種で同じデータを作ります
    (`::test_generator_makes_the_same_data_from_the_same_seed`)。バッチの後に足したイベントは次のバッチまで要約に入りません
    (`::test_events_added_after_a_batch_wait_for_the_next_batch`)。要約の 1 行は上限の字数を超えません
    (`::test_summary_stays_under_the_length_cap_for_a_heavy_member`)
21. 事業者のツールは行動の元データを読みません。元データを読む関数を、呼ばれたら落ちるものに差し替えても、どのツールも動きます
    (`tests/test_provider_summary_read.py::test_tools_never_read_the_raw_events`)。シナリオの 5 人で、行動を読むツールの結果は
    task 180 の時点(`tests/fixtures/provider_tools_main.json`)と同じで、違うのは `as_of` だけです(`::test_tools_return_the_same_as_main_except_as_of`)。
    保存した直後の会話で保存が読め、要約の行は次のバッチまで変わりません
    (`::test_a_saved_job_is_there_right_after_saving_while_the_summary_waits_for_the_batch`)

22. アカウント連携は、偽物の LINE で linkToken から accountLink の webhook まで通り、その後の事業者のツールがその会員の要約を読みます
    (`tests/test_account_link.py::test_line_user_links_end_to_end_and_tools_then_read_the_members_summary`)。nonce の使い回し、期限切れ、
    `link.result` が failed、署名の無い webhook、別の linkToken との組み合わせは連携しません。ログインの失敗には上限があり、
    解除すると未連携の扱いに戻ります。シナリオのユーザーは最初から連携済みです(`tests/test_account_link.py`)
23. LINE のアプリの LIFF 画面は、偽物の LINE ログインが正しいと答えた ID トークンのときだけ、トークと同じ `l-…` の本人になります
    (`tests/test_liff.py::test_a_verified_id_token_makes_the_liff_page_the_same_user_as_the_talk`)。署名が合わない、期限切れ、
    別のチャネルの `aud` のトークンは本人にならず、同じブラウザの Cookie の匿名ユーザーにも切り替えません
    (`::test_a_rejected_id_token_is_nobody_and_never_falls_back_to_the_web_user`)。LINE が 200 で答えても、発行元、`aud`、期限、`sub` の形を
    もう一度見ます。LIFF の設定が無ければ `/liff/line/…` は 404 で、ほかは今までどおりです。殻の画面はブラウザで、偽物の LIFF SDK を使って
    動かします(`::test_the_liff_page_in_a_browser`)
24. 1 人が開ける音声相談の部屋は同時に 1 つまでで、2 つ目はターンを使わずに 409 です。ワーカーがジョブの終わりを知らせるか、
    だれも入らないまま接続トークンの期限(+1 分)が過ぎるか、入ってから 15 分(相談の長さの上限 10 分と、締めの返答を待つ時間に
    余裕を足したもの)が過ぎたら、次を開けます。結果が届いただけでは開けません。
    古い接続トークンで終わった部屋に入り直しても、その人に別の部屋があれば、ワーカーは相談を始めずにジョブを止めます。本人が抜けて
    セッションが閉じたら、ジョブも終えます。音声ワーカーは `dev` でも同時に `VOICE_RESUME_MAX_JOBS` 個までしか受けません
    (`tests/test_voice_concurrency.py`)。記録は Web プロセスのメモリだけで、再起動の前から続いているジョブは数えません
25. LIFF の中でマイクを試す画面は、偽物の LIFF SDK と偽物の `getUserMedia` で、許可、拒否(`NotAllowedError`)、エラー(`NotFoundError`)、
    `getUserMedia` が無いときを動かし、結果とエラーの名前が画面に出て、サーバーには結果の 1 回だけを送ります
    (`tests/test_liff.py::test_the_mic_check_page_in_a_browser`)。ログの受け口は決まった項目の外(声、文字起こし、ユーザーID)を 422 で断り、
    ログには結果の 1 行だけが残ります(`::test_the_mic_check_log_keeps_one_result_line_and_nothing_else`)
26. 音声相談の途中で「すべて消す」をしたら、その通話のその後の雇用区分と希望は事業者が断り、状態に残りません。会話は続きます
    (`tests/test_voice_track.py::test_writes_after_forget_all_in_the_same_call_are_refused`)。会話の段階の結果も断り、部屋を付けない
    トークの書き込みと、消した後に始めた部屋の書き込みは通ります(`::test_provider_refuses_every_write_of_a_forgotten_room`)。
    「すべて消す」が行を戻した直後に届いた書き込みも断ります(`::test_a_write_that_lands_while_forget_all_is_running_is_refused`)。
    トークのエージェントには部屋の引数を見せません(`::test_the_chat_ai_does_not_see_the_room_argument`)

25. 期間を過ぎたものは掃除が消し、ちょうどのものは残します。会話は最後のやりとりから 30 日で消え、VACUUM の後はファイルにも WAL にも
    ユーザーIDが残りません(`tests/test_retention.py::test_conversation_is_kept_until_30_days_after_the_last_exchange_and_then_erased_and_vacuumed`)。
    最後の利用から 180 日を過ぎた人は、シナリオユーザーの行、連携、会話、音声のファイル、費用台帳のユーザーIDごと消え、`state.json` に
    行が残りません(`::test_user_unused_for_180_days_is_removed_whole_with_scenario_users_links_files_and_ledger_ids`)。「すべて消す」で
    持ち越した部屋の名前は 1 日、行は 180 日で外れます(`::test_rows_kept_on_forget_lose_the_rooms_after_1_day_and_the_row_after_180_days`)。
    費用台帳は 90 日を過ぎた行が日ごとの合計になり、合計は変わりません(`::test_ledger_rows_older_than_90_days_become_one_daily_total_without_user_ids`)。
    掃除は起動時と定期に走り、進行中のターンを待ち、CLI は内部の鍵で内部の口を呼ぶだけです。Cookie は画面を開くたびに同じ ID で 180 日に
    書き直します(`::test_cookie_lasts_180_days_and_every_open_rewrites_the_same_id`)
27. ログに値を出しません。架空の目印の値(住所と電話番号)を、本人の発言、前に話した希望、文字起こし、API のエラーの文に入れて、
    音声相談の開始、各ツールの失敗、下書きの失敗、LINE のターンとイベントの失敗、LIFF で読み込んだ履歴書の続きのターンの失敗を
    動かしても、ログにその値は出ず、例外の型名だけが出ます。下書きの失敗のツールの結果にも例外の文は入りません。本番の音声ワーカー
    (`start`)と Web プロセスでは、SDK のロガーと、後から登録した livekit-agents のプラグインのロガーが INFO を出しません
    (`tests/test_log_privacy.py`)
28. 音声相談は、既定では文字起こし、下書き、求人の提案をファイルに書き出さず、下書きは事業者の状態に入ってトークに届きます
    (`tests/voice/test_outputs.py::test_by_default_nothing_is_written_but_the_draft_is_returned`、`tests/test_voice_track.py` の `_draft`)。
    書き出すのは `VOICE_RESUME_WRITE_FILES=1` のときだけです(`tests/voice/test_outputs.py::test_writing_files_is_off_unless_the_setting_is_1`)

29. 利用規約とプライバシーポリシーの原文に【】が無く、原文の「版」は `line_runtime.legal` の版の定数と同じです
    (`tests/test_legal.py::test_the_originals_have_no_blanks_and_carry_the_version_constants`)。トーク画面と LIFF 画面から開け、
    ブラウザでリンクを押すと別のタブで開きます(`::test_the_talk_screen_and_liff_screens_link_to_the_terms_and_policy`、
    `::test_the_talk_screen_opens_the_terms_and_policy_in_a_browser`)。応募フォームの体験は欄に架空の値が入り、送った値はどのファイルにも残りません
    (`::test_the_apply_form_is_a_demo_with_made_up_values_that_are_not_kept`)
30. 同意の前は LLM を呼ばず、状態に書きません。Web は挨拶の前に同意の画面を出し、ターンは 403 です
    (`tests/test_consent.py::test_web_talk_asks_before_the_greeting_and_calls_no_llm_until_agreed`)。LINE は友だち追加と最初の発言の前に
    「同意して始める」の postback を返し、押したら挨拶します(`::test_line_asks_on_follow_and_before_the_first_message_then_greets_after_the_button`)。
    同意の後の挨拶が失敗しても、次に押す、その文を送る、何か書く、のどれでも挨拶から始まり、入口 A にしません
    (`::test_line_greets_after_the_consent_even_when_the_first_greeting_failed`、
    `::test_line_revisit_greets_when_the_consent_text_arrives_after_a_failed_greeting`)。同意した後に前のボタンを押し直しても
    挨拶します(`::test_line_pressing_the_old_consent_button_again_greets`)。
    履歴書と音声は使う直前に同意を取り、その前は読み取りにも部屋にも進みません(`::test_resume_and_voice_ask_again_right_before_use`、
    `::test_liff_resume_and_voice_ask_for_their_own_consent`、画面は `::test_talk_screen_consent_flow_in_the_browser`)。
    同意は版つきで記録し、版が上がったら取り直します(`::test_record_keeps_the_version_and_a_new_version_asks_again`)。
    ほかのテストは、既定で同意している扱いです(`tests/conftest.py`。同意のテストは `@pytest.mark.consent`)

30. プロフィールの「データを書き出す」は、本人と同じ Cookie のシナリオユーザーの、プロフィール、`state.json` の行、連携、会話、費用台帳の行を
    1 つの JSON のファイルで返し、他人の分は入りません。見るだけで状態のファイルを変えません
    (`tests/test_profile_export.py::test_export_is_one_json_file_of_everything_saved_for_this_browser_and_nothing_of_others`)。
    Cookie が無ければ 401 で、話す前の人のユーザーは作りません(`::test_export_needs_the_browser_cookie_and_creates_no_user`)。
    画面のボタンでファイルを受け取れます(`::test_export_button_on_the_profile_screen_downloads_the_file`)。
    「すべて消す」の後の費用台帳には本人とシナリオユーザーのユーザーIDが残らず、行の数、トークン数、金額は変わりません。外した行も、90 日を過ぎたら
    掃除が日ごとの合計にまとめます(`::test_forget_all_takes_the_user_ids_off_the_ledger_and_keeps_the_totals`、
    `::test_rows_forgotten_before_90_days_are_still_folded_into_daily_totals`)。LINE の「データを消す」も同じです
    (`tests/test_line_data.py::test_forget_data_asks_first_and_then_erases_the_same_as_the_web_forget_all`)

31. Google カレンダーは、承認の前に書く道具を呼ばず、承認でプライマリに 1 件だけ作り、やめたら 0 件です。エージェントに見える道具は 2 つだけで、
    予定の中身を読む道具はありません。リフレッシュトークンの平文は `data/` のどのファイルにもありません。カレンダーが失敗しても相談は続きます。
    「接続を外す」と「すべて消す」の後は呼べません(`tests/test_calendar.py`。Google は `tests/fake_google.py` の偽物)

## 10. テストと評価の仕組み

### pytest(実 API を呼ばない)

```bash
./.venv/bin/python -m pytest -q          # tests/ と tests/voice/
python3 -m unittest discover -s evalkit  # evalkit
./.venv/bin/ruff check .                 # lint(ruff.toml)
```

- LLM は偽物にします。決められた順にツールを呼んで返事をする台本のモデル(`tests/test_handle.py` など)、呼ばれた回数を数えるモデル
  (`tests/test_quota.py`)、`responses.parse` を持つスタブ(履歴書の読み取り、下書き)です
- 事業者の MCP サーバーは本物を stdio で起動します。事業者の状態は `PROVIDER_STATE_PATH` で一時ファイルにします
- Web サーバーは FastAPI の `TestClient` で、`lifespan` ごと動かします。時刻は `server.clock` を、日付は `DailyQuota` の `clock` を差し替えます
- `browser` fixture を使うテストは、Playwright の Chromium で画面を押します。この fixture(`tests/test_talk_actions.py`)は
  `pytest.importorskip` で、playwright が入っていなければ飛ばします
- 音声は、台本(文字起こし)からアドバイザーのツールを呼びます。事業者は本物の MCP、トークは本物の HTTP サーバーで、区分の切り替えは
  LiveKit の `AgentSession` の中でも確かめます(`tests/test_voice_track.py`)。LiveKit Cloud、STT、TTS は使いません
- LINE の API は `server.line_api` を差し替え、`httpx.MockTransport` の偽物の LINE API で受けます(`tests/test_line_webhook.py` の `FakeLine`)
- 意味検索は `embedding._api_embed` を差し替えるか、`fixtures/search_query_vectors.json` の保存済みのベクトルを使います
- レジュメ・アーケードの共通部品 `arcade-ja.js` は、node の標準のテスト(`tests/js/arcade-ja.test.js`、何もインストールしない)で確かめます。
  pytest の `tests/test_arcade.py` がこれを呼び、node が無ければ飛ばします。直接回すときは `node --test tests/js/arcade-ja.test.js` です。
  同じファイルが、2 本のゲームを見本の人物で 390px の幅で最後まで遊ぶ画面のテスト(Playwright)も持ちます

### 評価(実 API を使う、費用がかかる)

```bash
./.venv/bin/python -m evals.run [--only B-exit,T-side-job] [--judge] [--repeat 2] [--max-turns 12]
./.venv/bin/python -m evals.run --rejudge evals/baseline/sim-20260929-100418.json
python3 evalkit/aggregate.py diff evals/results/sim-A.json evals/results/sim-B.json
./.venv/bin/python -m evals.search_eval eval     # 意味検索の再現率(保存済みのベクトルでオフライン)
```

- 採点はコード(`evals/checks.py`)が中心です。LLM ジャッジは `--judge` のときだけです
- 比べるときは evalkit の `diff` を使い、ノイズ幅を超えた差だけを改善か悪化とします
- 1 会話のエージェントのターンは、シナリオの `max_turns`(無ければ 8)までです。相談のシナリオ 5 件は 12 です。`--max-turns`(既定 12)は全体の上限で、シナリオの値より小さければ、そちらを使います
- 上限で切れた会話は、結果の `cut_at_cap` と md の「ターンの上限で切れた会話」に出ます。模擬ユーザーが設定の指示文を発言にしたら、`sim_leaks` に出ます

### 履歴書の読み取り(実 API を使う、費用がかかる)

```bash
./.venv/bin/python -m resume_intake.cli resume_intake/samples/01_clean.pdf   # 結果は data/resume_intake/ にも保存
./.venv/bin/python -m resume_intake.run_samples                               # サンプルを読み取り、正解(samples/expected/)と比べる
./.venv/bin/python -m resume_intake.run_samples --compare                     # PDF はテキストだけと、ファイルのまま(前の送り方)の両方で読んで並べる
./.venv/bin/python resume_intake/samples/make_samples.py                      # サンプルを作り直す(reportlab と pillow が要る。API は使わない)
```

- サンプルは架空の人物だけです。本物の履歴書はリポジトリに入れません
- `--compare` の費用は、2026-10-25 の 1 回で $0.07(6 回の呼び出し)でした。そのときの結果です(`gpt-6-sol`。完全一致の項目の数 / 9)

  | サンプル | テキストだけ | ファイルのまま | 入力のトークン(テキスト / ファイル) |
  |---|---|---|---|
  | 01_clean.pdf | 7 | 5 | 3093 / 3078 |
  | 05_table_photo.pdf | 6 | 8 | 2990 / 4997 |

  - 01 の差は、ファイルのままだと職務要約と自己PR に改行が残ったことだけです
  - 05 は、テキストだけだと表の年月が「2017  4」になりました。`PDF_TEXT_HEADER` に年と月を付ける指示を足しました。
    足した後の読み取りは、まだ実 API で確かめていません
  - 両方に共通の不一致(職務の分け方、希望の文末)は、正解の書き方とモデルの写し方の違いで、送り方の差ではありません
- pytest では `tests/test_resume_intake.py`(読み取り)と `tests/test_resume_upload.py`(アップロード、保存、同じユーザーの会話からの参照)が、
  OpenAI をスタブにして確かめます。Anthropic(既定)に送るブロック(`text`、`document`、`image`)と思考の設定は
  `tests/test_claude_voice_resume.py` が偽の Anthropic で確かめます
- 上の比べは `gpt-6-sol` のときのものです。Claude Sonnet 5.5(task 236 から既定、思考を切る)では、2026-10-26 に `run_samples` を
  1 回回して $0.055(4 回の呼び出し)、完全一致は次のとおりでした

  | サンプル | 送り方 | 完全一致 / 9 | 入力 / 出力のトークン | 合わなかった項目 |
  |---|---|---|---|---|
  | 01_clean.pdf | テキストだけ | 9 | 4995 / 621 | - |
  | 02_photo.jpg | `image` | 8 | 4982 / 299 | preferences(「週4日以上」が「週4日以上働ける」) |
  | 03_sparse.png | `image` | 8 | 5174 / 141 | preferences(「土日に働ける」が文のまま) |
  | 05_table_photo.pdf | テキストだけ | 8 | 4841 / 420 | certifications(「合格」が名前に付いた) |
  | 05_table_photo.pdf | `document`(PDF のまま) | 8 | 6317 / 420 | certifications |

  05 の表の年月(前の「2017  4」)は、テキストだけでも合いました

### 音声の E2E(実 API を使う、費用がかかる)

```bash
./.venv/bin/python scripts/voice/e2e_audio_session.py   # マイク無しで 1 会話(TTS で本人役を合成)
./.venv/bin/python scripts/voice/live_room_smoke.py     # ワーカーを起動してから。LiveKit の部屋の実経路
```

- `e2e_audio_session.py` は本人役の発話を `gpt-4o-mini-tts` で合成し、Deepgram、アドバイザー(既定は claude-sonnet-5-5 + 事業者の MCP)、Cartesia を
  本番と同じ部品で通します。LiveKit の転送とターンの判定は通らないので、ブラウザで確かめます
- 成果物(文字起こし、下書き、求人の提案、費用)は `voice_resume/results/` に残ります

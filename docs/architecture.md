# LiveDub（仮称）技術設計

最終更新: 2026-12-30

## 1. 構成の全体

```mermaid
flowchart LR
  APP[取り込み元のアプリ<br/>ブラウザ・Zoom など] -->|音| WIN[Windows の音声エンジン]
  WIN -->|プロセスループバック| CAP[Rust: capture<br/>48kHz float → 16kHz mono]
  CAP -->|WebSocket バイナリ<br/>20ms ごと| SEG[engine: VAD と区切り]
  SEG --> ASR[faster-whisper]
  ASR --> SEN[文に組み直す]
  SEN --> LLM[Ollama<br/>muse-glimmer-1.5]
  LLM --> TTSQ[読み上げの順番待ち]
  TTSQ --> TTS[AivisSpeech Engine<br/>:10101]
  TTS --> PLY[engine: 再生<br/>sounddevice]
  PLY -->|読み上げ開始・終了| DUCK[Rust: ダッキング<br/>アプリの音量]
  DUCK -.->|音量| APP
  SEN -->|WebSocket| UI[Next.js 画面<br/>Tauri WebView]
  LLM -->|WebSocket| UI
  PLY -->|WebSocket| UI
  SEN --> DB[(SQLite)]
  LLM --> DB
  PLY --> DB
```

| 部分 | 技術 | 役割 |
|---|---|---|
| shell | Tauri 2（Rust） | ウィンドウ（メイン・字幕の小窓）、engine の起動・監視・終了、**音の取り込み**、**アプリの音量操作（ダッキングと復元）**、全体のショートカット |
| ui | Next.js（App Router、`output: 'export'`）＋ TypeScript | 画面 |
| engine | Python 3.12、uv 管理、FastAPI ＋ uvicorn | 区切り、文字起こし、翻訳、読み上げの順番待ち、再生、遅れの制御、記録 |
| 外部のローカルサービス | Ollama（:11434）、AivisSpeech Engine（:10101） | 翻訳と音声合成。LiveDub を開いたとき、動いていなければアプリを起動する（§3）。起動しているかを確かめて案内する |
| データ | SQLite（WAL）。`data/livedub.sqlite` 1つ | 設定、セッション、文、時刻 |

ネットワークは 127.0.0.1 のみ。

### 1.1 なぜ取り込みとダッキングを Rust に置くか

- アプリ単位の録音（`ActivateAudioInterfaceAsync` ＋ `AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS`）は COM の非同期の初期化が要り、Python からは扱いにくい。Rust の `wasapi` クレートに単一アプリの録音の例（`record_application`）がある。
- engine が落ちても音量を元に戻せるよう、音量を触る側（Rust）が「下げる前の値」を持つ。

### 1.2 なぜ再生を engine に置くか

- 読み上げの順番待ち・速さの調整・遅れの計測を1か所で扱うため。
- 音を出すプロセスが engine の1つだけになり、「LiveDub 以外の全部の音」を拾う方式でも、そのプロセスを除けば読み上げの音は入らない。engine は自分のプロセス番号を `/ws/audio` で Rust に伝える。**LiveDub 本体（Tauri）の番号を除いても、engine の音は除けない**（docs/engines.md C6）。

## 2. フォルダ構成

```
live-dub/
├─ CLAUDE.md
├─ README.md
├─ config/
│  └─ livedub.example.toml
├─ docs/
├─ apps/
│  ├─ desktop/                   # Tauri 2（src-tauri）
│  │  └─ src-tauri/
│  │     ├─ src/
│  │     │  ├─ main.rs
│  │     │  ├─ place.rs          # 開発時とインストール版の、ファイルの置き場所。記録の引き継ぎ
│  │     │  ├─ sidecar.rs        # engine の起動・監視・終了
│  │     │  ├─ capture/
│  │     │  │  ├─ mod.rs         # 録音の共通部分、engine へ送る処理
│  │     │  │  ├─ win_process.rs # プロセスループバック（include / exclude）
│  │     │  │  └─ resample.rs    # 48kHz → 16kHz、ステレオ → モノラル
│  │     │  ├─ sessions.rs       # 音を出しているアプリの一覧（IAudioSessionManager2）
│  │     │  ├─ folder.rs         # フォルダーを選ぶ窓
│  │     │  ├─ services.rs       # Ollama と AivisSpeech のアプリを探して起動する
│  │     │  ├─ mixer.rs          # Windows の音量ミキサーを読む・変える
│  │     │  ├─ duck.rs           # 音量を下げる・戻す・異常終了後の復元
│  │     │  ├─ overlay.rs        # 字幕の小窓（枠なし・半透明）。場所と大きさを覚える
│  │     │  └─ hotkey.rs         # 全体のショートカット（読み上げの一時停止）
│  │     ├─ examples/capture_probe.rs  # アプリ単位の録音の確認用
│  │     ├─ tauri.conf.json
│  │     └─ tauri.bundle.conf.json  # インストーラーを作るときだけ重ねる設定
│  └─ ui/                        # Next.js
│     ├─ app/                    # 画面（main, overlay, history, settings, measure）
│     ├─ components/
│     └─ lib/                    # WebSocket、型
├─ engine/
│  ├─ pyproject.toml
│  ├─ livedub/
│  │  ├─ main.py                 # 起動引数、サーバーの起動（PORT= を出す）
│  │  ├─ config.py               # 設定の読み込み。127.0.0.1 以外の接続先を拒否
│  │  ├─ services.py             # Ollama と AivisSpeech が動いているか
│  │  ├─ exports.py              # 書き出し先のフォルダーとファイルの名前
│  │  ├─ glossary.py             # 用語集の CSV
│  │  ├─ history.py              # 過去のセッションの一覧、字幕の書き出し、消去
│  │  ├─ subtitles.py            # SRT と Markdown
│  │  ├─ recording.py            # 読み上げた音声の保存と、1本の WAV への書き出し
│  │  ├─ settings.py             # 画面で変えられる設定
│  │  ├─ models.py               # 文字起こしのモデルの有無とダウンロード（外へ通信するのはここだけ）
│  │  ├─ carry_over.py           # インストール版が、開発版の記録を引き継ぐ
│  │  ├─ check.py                # 疎通確認（CLI と /api/check で共用）
│  │  ├─ bench.py                # エンジン単体の速さ（measurement.md M2）
│  │  ├─ report.py               # セッションの遅れと内訳（M1）を文字で出す
│  │  ├─ clock.py                # セッションの時計（テストでは速く回せる）
│  │  ├─ gpu.py                  # GPU の情報、VRAM の使用量
│  │  ├─ cuda_libs.py            # cuBLAS の DLL を先に読み込む
│  │  ├─ api/                    # REST と WebSocket
│  │  ├─ sources/                # 入力：ws（Rust から）、file（WAV）
│  │  ├─ pipeline/
│  │  │  ├─ vad.py               # silero-vad
│  │  │  ├─ segmenter.py         # 区切り（無音・最長・強制分割）
│  │  │  ├─ runner.py            # 1セッション分のつなぎ（段ごとにスレッド1本）
│  │  │  ├─ hallucination.py     # 勝手な文の判定
│  │  │  ├─ partial.py           # 話している途中の字幕、文字起こしの順番待ち
│  │  │  ├─ sentence.py          # 文に組み直す（保留と結合）
│  │  │  ├─ translate.py         # プロンプト、文脈、用語集、要約訳
│  │  │  ├─ speak.py             # 読み上げの順番待ち、先読み合成
│  │  │  ├─ pacing.py            # 遅れの制御（速さ・要約・飛ばす）
│  │  │  └─ lag.py               # 時刻の記録と集計
│  │  ├─ engines/
│  │  │  ├─ base.py              # AsrEngine / LlmEngine / TtsEngine の共通インターフェース
│  │  │  ├─ asr_faster_whisper.py
│  │  │  ├─ asr_mlx_whisper.py   # Mac 用
│  │  │  ├─ llm_ollama.py
│  │  │  ├─ llm_openai_compat.py # LM Studio など
│  │  │  ├─ tts_voicevox_compat.py  # AivisSpeech と VOICEVOX
│  │  │  └─ fake.py              # テスト用の偽物
│  │  ├─ playback.py             # sounddevice で再生、再生開始・終了の通知
│  │  ├─ store.py                # SQLite
│  │  └─ export.py               # SRT / Markdown
│  └─ tests/
├─ tools/
│  ├─ build_installer.py         # インストーラーを作る（§3.1）
│  ├─ livecaptions_dump.py       # ライブキャプションの字幕を書き出す（比較用。measurement.md）
│  ├─ wer.py                     # 単語誤り率の計算
│  └─ bench_sentences_{en,ja}.txt  # bench 用の文（各 50 文）
├─ samples/                      # 検証用の音声と正解の字幕（git に入れない。置き場所だけ）
└─ data/                         # git に入れない。文ごとの読み上げの音声は sessions/番号/tts/
```

## 3. プロセスと起動の順番

1. Tauri が起動し、`data/duck_state.json` に「下げたままの音量」が残っていれば元に戻す。
2. Tauri が engine を子プロセスとして起動（開発時は `uv run livedub-engine --port 0`）。engine は使ったポートを標準出力の1行目に `PORT=xxxxx` で出す（ログは標準エラー）。`uv run` では engine の本体が LiveDub の孫になるので、Windows のジョブオブジェクトに入れ、LiveDub が終わったら（強制終了でも）全部まとめて終わるようにする。窓を閉じて 5 秒たっても本体が終わらなければ、元の音量に戻し、engine を止めて自分で終わる。
3. engine が `check` を走らせる：GPU、faster-whisper のモデルの読み込み、Ollama（`/api/tags`、`/api/show`）、AivisSpeech（`/speakers`）。結果を画面に出す。
4. 本人が取り込み元のアプリを選んで「開始」を押すと、Rust が取り込みを始め、engine の `/ws/audio` に音を送る。

**Ollama と AivisSpeech の起動：** 画面が engine の `GET /api/services` で動いているかを確かめ、動いていなければ Tauri のコマンド `service_start` で Rust に起動してもらう。

- 起動するのは engine ではなく Rust。engine の子プロセスは、LiveDub を閉じると全部まとめて終わるため。さらに、エクスプローラーに渡して起動し、LiveDub と切り離す。どちらも他のアプリが使っているかもしれないので、LiveDub を閉じても終わらせない。
- 探す場所は、Windows の「インストールされているアプリ」の記録、次に `%LOCALAPPDATA%\Programs`。
- 入っていなければ `service_download` で公式のダウンロードページを開く。開けるのは決まった2つのページだけ。
- つなぐ先のポートが公式のもの（11434、10101）でなければ、別のソフトを使っているとみなし、起動も案内もしない。

**文字起こしのモデルのダウンロード：** 本人が設定画面で押したときだけ、engine が別のプロセス（`python -m livedub.models <名前>`）を動かして取る。

- 別のプロセスにするのは、途中でも確実に止められるようにするため。LiveDub を閉じると一緒に止まる。
- 保存してある Hugging Face のログイン情報と利用状況は送らない（`token=False`、`HF_HUB_DISABLE_TELEMETRY`）。
- huggingface_hub 2.8 は、別のプロセスが途中まで取ったファイルの続きを取らない（毎回別の名前で作る）。残すと最大 3GB が使われないまま残るので、やめたときと次に始めるときに消す。通信が一時的に切れたときは、同じプロセスの中で続きから取る。
- ほかのときは `local_files_only` で読むので、通信しない。

### 3.1 インストール版

`uv run --no-project tools/build_installer.py` で作る（NSIS）。管理者の権限は要らず、本人のフォルダーだけに入る。

| 置くもの | 場所 |
|---|---|
| アプリ本体 | `%LOCALAPPDATA%\LiveDub`。`LiveDub.exe` の隣に `python/`（Python 本体と部品）、`engine/`、`config/` を、リポジトリと同じ並びで置く |
| 記録（履歴、設定、用語集、保存した音声、engine のログ） | `%LOCALAPPDATA%\local.livedub.desktop\data`。インストール先と分けて、更新で消えないようにする |
| 文字起こしのモデル | Hugging Face の共通の置き場所（開発版と同じ。入れ直さなくてよい） |

- **入れないもの：** 文字起こしのモデル、Ollama、AivisSpeech。はじめて開いたときに案内する（ui-spec.md §6）。WebView2 は Windows 11 に入っているものを使い、インストーラーからは取りに行かない。
- **engine の動かし方：** `python.exe -I -B -m livedub.main`。`-I` で、この PC に入っているほかの Python の設定や部品を混ぜない。`-B` で、インストール先に書き込まない。
- **記録の引き継ぎ：** はじめて開いたとき、組み立てた PC の開発版の `data/` に記録があれば、引き継ぐかを聞く。「はい」ならコピーし（`livedub-engine carry-over`）、元は残す。一度答えたら、もう聞かない。
- **二重起動：** すでに開いていれば、その窓を手前に出す。2つ動くと、音量の上げ下げがぶつかるため。開発版とインストール版は別のものとして動くので、同時に開かない。
- **ログ：** `engine.log`（前回の分は `engine.old.log`）。字幕や訳の文は書かない。

## 4. Rust と engine のやりとり

### 4.1 音（Rust → engine）

- WebSocket `ws://127.0.0.1:{port}/ws/audio`、バイナリ。
- 始め方：画面が engine の `POST /api/session/start` を呼び、続けて Tauri のコマンド `capture_start` を呼ぶ。Rust が `/ws/audio` につなぎ、録音を始める。engine がセッションを止めると接続が切れ、Rust も録音をやめる。
- つなぐと、まず engine が設定を送る：`{"frame_ms":20,"stall_after_sec":5,"engine_pid":1234}`。
- 時計合わせ：Rust が `{"type":"clock"}` を3回送り、engine が単調時計（`{"clock_us":…}`）を返す。往復がいちばん短かった回で差を求め、以降は Rust 側の時刻を engine の時計に直してから送る。
- 音：1つのメッセージ＝ 20ms 分（320 サンプル）の 16kHz・モノラル・float32。先頭に、録った時刻（engine の時計のマイクロ秒、u64）と、元の音を下げていた倍率（f32。音は Rust がもう元の大きさに戻してある）。すべてリトルエンディアン。録った時刻は、WASAPI が音に付けた時刻を使う。
- 録れなくなったら `{"type":"error","message":…}`、取り込み元のアプリが終わったら `{"type":"end","message":…}` を送る。
- engine は、録った時刻と届いた音の長さが `resync_ms`（60ms）以上ずれたら、無音を足すか余りを捨てて合わせる（長く流しても、遅れの数字がずれないように）。
- `Origin` の付いた接続（ブラウザ）は拒否する。Rust は受信をしないので、WebSocket の生存確認（ping）は切ってある（付けたままだと 40 秒で切られる）。

### 4.2 ダッキング（engine → Rust）

- 取り込みを始めるとき、Rust が `/ws/control` につなぐ。engine はまず設定（`[duck]` と `engine_pid`）を送る。セッションが終わると engine が切る。
- engine の WebSocket `/ws/control` で、再生の開始・終了を `{"type":"tts_start","utt":123}` / `{"type":"tts_end","utt":123}` として Rust に送る。読み上げを一時停止したときも `tts_end`、再開で `tts_start` を送る。
- 画面のつまみとオン・オフは、Tauri のコマンド `duck_set` で Rust に直接渡す（初期値は engine の `GET /api/duck`）。
- 接続が切れたら（停止、engine の異常終了）、すぐ元に戻す。
- Rust の `duck.rs` は、開始で `fade_ms` かけて `duck_level` まで下げ、最後の終了から `release_ms` たったら戻す。
- 下げている間、Rust は取り込んだ音に `1 / duck_level` を掛けて戻してから送る（`docs/pipeline.md` §7）。

### 4.3 ショートカット（Rust → engine）

- 画面が、開いたときと設定を変えたときに、Tauri のコマンド `hotkey_set` でキーを渡す。使えないキー（Ctrl も Alt もない、ほかのアプリが使っている）なら断り、前のキーのままにする。
- 押されたら、Rust が engine の `POST /api/speak/toggle` を直接呼ぶ。画面に頼むと、設定や履歴を開いている間は受け取る相手がいないため。画面には `paused` で伝わる。

### 4.4 字幕の小窓と、窓どうしのやりとり

- 小窓（`/overlay`）は、LiveDub を開いたときに隠して作る。中の画面が自分で `/ws/events` と設定を受け取り、Tauri のコマンド `overlay_show` で出し入れする。メイン画面を最小化していても動く。
- 押してもフォーカスを奪わない窓（`focusable(false)`）にし、動画のキー操作や全画面表示を邪魔しない。
- 場所と大きさは、しまうときと LiveDub を閉じるときに `data/overlay.json` に残す。画面を外したなどで見えない場所になっていたら、いちばん使う画面の下に戻す。
- メイン画面を閉じるときに小窓も閉じる（残っていると本体が終わらない）。小窓だけを閉じようとしたとき（Alt+F4 など）は、「閉じる」ボタンと同じ扱いにする。
- 設定を保存した窓は、Tauri の知らせ `settings-changed` で、ほかの窓に新しい設定を渡す。`overlay-sample` は見本の出し入れ。

### 4.5 画面向け（engine → ui）

WebSocket `/ws/events`。JSON。

| type | 中身 |
|---|---|
| `partial` | 話している途中の英語（確定前） |
| `source` | 確定した英語の文（id、テキスト、音の開始・終了時刻） |
| `translation` | 訳（id、テキスト、要約訳かどうか） |
| `speaking` | 読み上げの開始・終了（id、速さ） |
| `lag` | 直近の遅れ、たまり、各段階の時間 |
| `status` | 各エンジンの状態、GPU メモリ |
| `error` | エラーの説明（画面に出す文） |

このほかに `session`（`preparing` / `running` / `stopped`）と `paused`（一時停止しているか）を送る。どちらも、つないだ直後にいまの状態を送る。読み上げの音声を保存したセッションが終わると `voice`（セッションの番号、保存した文の数）を送り、次に始めるまでは、つなぎ直した画面にも送る。`speaking` は開始・終了のほかに、飛ばした（`skipped`）・読めなかった（`unspoken`）も知らせる。

画面以外のサイトからの接続は、REST も WebSocket も `Origin` を見て拒否する。

### 4.6 REST（ui → engine）

| メソッド | パス | 用途 |
|---|---|---|
| GET | `/api/health` | 生きているか |
| GET | `/api/check` | 疎通確認の結果 |
| GET/PUT | `/api/settings` | 画面で変えられる設定（項目と数値の範囲は `engine/livedub/settings.py`）。`ranges` は数値の項目の範囲と初期値。`downloads_dir` は `export.dir` が空のときの書き出し先 |
| GET | `/api/services` | Ollama と AivisSpeech が動いているか |
| GET | `/api/setup` | 始めるのに要るもののうち、GPU と文字起こしのモデル |
| GET | `/api/asr/models` | 選べる文字起こしのモデル、入っているか、ダウンロードの進み具合 |
| POST | `/api/asr/download` / `download/cancel` | モデルを Hugging Face から取り始める（すぐ返る）、やめる |
| GET | `/api/llm/models` | 翻訳に使えるモデル（この PC の外で動くものと、文章を作れないものは除く） |
| POST | `/api/llm/try` | いまの翻訳モデルで、決まった3文を訳してみる（動いている間は 409） |
| GET | `/api/tts/speakers` | 話者とスタイルの一覧 |
| GET | `/api/tts/devices` | 音の出力先の一覧 |
| POST | `/api/tts/preview` | 選んだ声と出力先で、決まった文を読む。読み終わったら返る（`fastest` で最大の速さ。動いている間は 409） |
| GET/PUT/DELETE | `/api/glossary` | 用語集。PUT は1語を足すか直す、DELETE は `?en=` の語を消す |
| POST | `/api/glossary/import` / `export` | CSV の読み込み（中身をそのまま送る）と書き出し |
| POST | `/api/session/start` / `stop` | セッションの開始・終了 |
| POST | `/api/speak/pause` / `resume` / `toggle` / `skip` | 読み上げの操作。`toggle` は画面のボタンとショートカットが使う |
| GET | `/api/sessions` | 履歴の一覧 |
| GET/DELETE | `/api/sessions/{id}` | 字幕の全文、記録と文ごとの音声を消す（動いているものは 409） |
| POST | `/api/sessions/{id}/export?format=srt-ja|srt-en|srt-both|md` | 字幕を書き出し先のフォルダーに作る |
| POST | `/api/sessions/{id}/voice` | 保存した読み上げを1本の WAV にする（動いている間は 409） |
| GET | `/api/sessions/{id}/measure` | 遅れの集計と、文ごとの遅れ |
| POST | `/api/sessions/{id}/times` | 文ごとの全時刻を CSV で書き出し先のフォルダーに作る |
| GET/PUT | `/api/sessions/{id}/ratings` | 評価する訳と結果、点を付ける（動いているものは 409） |
| GET/PUT/DELETE | `/api/listening` | いまの声での読む速さの評価。PUT は答えを残す、DELETE はその声の答えを消す |
| POST | `/api/listening/play` | 評価する文を1つ読む。読み終わったら返る（動いている間は 409） |

## 5. DB（SQLite）

```sql
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE sessions (
  id INTEGER PRIMARY KEY,
  started_at TEXT, ended_at TEXT,
  source_kind TEXT,            -- process_include | process_exclude | file
  source_name TEXT,            -- アプリ名やファイル名
  asr TEXT, llm TEXT, tts TEXT, -- 使ったエンジンとモデル（JSON）
  settings_json TEXT,          -- そのときの設定の写し
  note TEXT
);

CREATE TABLE segments (        -- 文字起こしにかけた音のかたまり
  id INTEGER PRIMARY KEY, session_id INTEGER,
  audio_start_ms INTEGER, audio_end_ms INTEGER,   -- 音の時刻（余白を含む。セッション開始からの ms）
  speech_end_ms INTEGER,       -- 最後に声が聞こえた時刻
  cut_ms INTEGER,              -- 区切ると決めた時刻
  cut_reason TEXT,             -- silence | max_len | flush | sentence | clause
  asr_start_ms INTEGER, asr_end_ms INTEGER,
  text TEXT, avg_logprob REAL, no_speech_prob REAL,
  dropped INTEGER DEFAULT 0, drop_reason TEXT      -- 勝手な文と判断して捨てたか
);

CREATE TABLE utterances (      -- 訳と読み上げの単位（文）
  id INTEGER PRIMARY KEY, session_id INTEGER,
  segment_ids TEXT,            -- どの区切りから作ったか（JSON 配列）
  src_text TEXT, src_start_ms INTEGER,
  src_end_ms INTEGER,          -- 英語の文で最後に声が聞こえた時刻
  ready_ms INTEGER,            -- 文として確定した時刻
  llm_start_ms INTEGER, llm_first_token_ms INTEGER, llm_end_ms INTEGER,
  ja_text TEXT, mode TEXT,     -- full | summary | skipped | filler（相づち） | untranslated | unspoken
  tts_start_ms INTEGER, tts_end_ms INTEGER,
  audio_sec REAL, speed REAL, level INTEGER,       -- level は遅れの制御の段階（0〜3）
  play_start_ms INTEGER, play_end_ms INTEGER,
  backlog_sec_at_enqueue REAL
);

CREATE TABLE glossary (en TEXT PRIMARY KEY COLLATE NOCASE, ja TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');

CREATE TABLE translations (    -- あとから訳し直したもの（retranslate コマンド）
  id INTEGER PRIMARY KEY, utterance_id INTEGER, model TEXT, think TEXT,
  mode TEXT,                   -- full | summary
  ja_text TEXT, created_at TEXT, UNIQUE (utterance_id, model, think, mode)
);

CREATE TABLE ratings (         -- 訳の評価（M5）
  utterance_id INTEGER, translation_id INTEGER,   -- translation_id が 0 なら、動かしたときの訳
  score INTEGER, rated_at TEXT, PRIMARY KEY (utterance_id, translation_id)
);

CREATE TABLE heard (           -- 読む速さの評価（M6）
  speaker_name TEXT, style_name TEXT, speed REAL, text TEXT,
  result TEXT,                 -- ok | partly | no
  heard_at TEXT, PRIMARY KEY (speaker_name, style_name, speed, text)
);
```

用語集の例を写したかどうかは `PRAGMA user_version`（1 なら済み）で見分ける。使った設定はセッションごとに `settings_json` に写す。

設定は、toml の初期値、`settings` 表（画面で変えたもの）、コマンドの `--set` の順に重ねる。動いている間に変えた設定は、次の開始から効く。ただし声と速さ（`tts` の `speaker_name`、`style_name`、`base_speed`、`max_speed`）は、次に合成する文から効く（`settings_json` に残るのは、始めたときの値。文ごとの速さは `utterances.speed` に残る）。翻訳モデルを変えたら、前のモデルは次に使うときに GPU から降ろす。

時刻はすべて engine の単調時計をセッション開始からの ms に直した値。壁時計（ISO 時刻）は sessions にだけ持つ。

## 6. GPU のメモリの見積もり（RTX 5090・32GB）

| 載せるもの | 目安 | 根拠・備考 |
|---|---|---|
| muse-glimmer-1.5（Ollama） | 19.3GB（実測） | 文脈の長さ（`num_ctx`）8192 のとき |
| faster-whisper large-v3（float16） | 3.7GB（実測の最大） | `int8_float16` で 2.7GB、`large-v3-turbo` で 2.1GB |
| AivisSpeech Engine | 0（CPU モード） | CPU モードで足りた（1文 0.5 秒）。GPU モード（DirectML）は同時に動かしたときの最大が 1.4GB 増える |
| Windows・ブラウザなど | 3.1GB（段階0の時点の実測） | 開いているアプリで変わる |

3つ同時の実測の最大は 26.8GB で、収まる（`docs/measurements.md`）。

足りないときの順番：① `num_ctx` をさらに絞る ② faster-whisper を `large-v3-turbo` や `int8_float16` にする ③ AivisSpeech を CPU モードにする。どれにしたかは `docs/measurements.md` に残す。

## 7. Mac への持ち出し（段階6の前提）

- 取り込み：Core Audio のプロセスタップ（アプリ単位で選べ、元の音も消せる）を Rust から使う。だめなら ScreenCaptureKit。1つファイルを足すだけで済むよう、OS ごとの録音は `record` という同じ形の関数にしてある。
- 文字起こし：faster-whisper は Mac で GPU が効かないので、`asr_mlx_whisper.py` を使う（`[asr] engine = "auto"` が選ぶ）。
- 翻訳：24GB では muse-glimmer-1.5（19GB）と他を同時に載せるのは厳しい見込み。軽いモデルを設定で選ぶ。
- 読み上げ：AivisSpeech は Mac 版がある。再生と音量操作は Mac 用を別に作る（ダッキングは最初は無しでもよい）。

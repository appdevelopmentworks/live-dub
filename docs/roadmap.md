# LiveDub（仮称）開発の順番

最終更新: 2026-12-29

先に「各エンジンが手元で動き、どれだけ速いか」を確かめ、次に音の取り込み、最後に画面を整えます。各段階の終わりに「確かめること」を満たしてから次へ進みます。

## 段階0　土台と疎通確認

- モノレポの骨組み（`apps/desktop`、`apps/ui`、`engine`）。
- engine：FastAPI の `/api/health`、`livedub-engine check`（GPU、faster-whisper のモデル、Ollama の `/api/tags`・`/api/show`、AivisSpeech の `/speakers`）。
- engine：`livedub-engine bench asr|llm|tts`（`docs/measurement.md` M2）。
- エンジンの共通インターフェースと偽物（`engines/base.py`、`engines/fake.py`）。
- Rust：開発時は `uv run` で engine を子プロセスとして起動・終了。`PORT=` の行を読んで画面に渡す。
- Rust：アプリ単位の録音の小さな確認プログラム（`examples/capture_probe.rs`。engines.md C1、C2）。

**確かめること：**
- check がすべて緑になる。muse-glimmer-1.5 の `think` に使える値が表示される（engines.md L1）。
- bench の結果を `docs/measurements.md` に書く（A1、A2、L2、L4、T1〜T3）。
- 3つを同時に載せて VRAM が 32GB に収まる。収まらなければ architecture.md §6 の順番で軽くし、どれにしたか書く。

## 段階1　ファイルから通しで動かす（取り込みなし）

- `sources/file.py`：WAV・動画（PyAV で 16kHz に変換）を実時間の速さで流す。
- `vad.py`、`segmenter.py`、`asr_faster_whisper.py`、勝手な文を捨てる処理、`sentence.py`。
- `translate.py`、`llm_ollama.py`。
- `speak.py`、`tts_voicevox_compat.py`、`playback.py`、`pacing.py`、`lag.py`、`store.py`。
- 画面はまだ最小限（字幕の履歴と遅れの数字だけ）。

**確かめること：**
- pytest：区切り（無音・最長・強制分割）、文の組み直し（略語、小数、保留、短い文の結合）、勝手な文の判定、遅れの制御（偽物のエンジンで、話す速さ＞処理の速さのとき段階1→2→3と進み、戻ること）。
- 音声1を流して最後まで止まらず、全部の文に時刻が埋まる。M1 の数字を出して書く。

## 段階2　アプリ単位の録音

- Rust：`capture/win_process.rs`（include / exclude）、`resample.rs`、`sessions.rs`（音を出しているアプリの一覧）。
- engine：`sources/ws.py`（`/ws/audio`）、時計合わせ（`/api/clock`）。
- 画面：取り込み元の選択、開始・停止。

**確かめること：**
- Chrome で YouTube、Zoom、動画プレーヤーの3つで音が拾える（engines.md C3）。
- 「LiveDub 以外の全部」で、自分の読み上げの音が文字起こしに出てこない（読み上げを流しながら 5 分、英語の音を止めて日本語だけ流し、segments に何も出ないこと）。
- M4（文字起こしの精度とライブキャプションの比較）を行い、表を書く。→ 段階3の後に行う。

## 段階3　ダッキング

- Rust：`duck.rs`（下げる・戻す・フェード・`duck_state.json`・起動時の復元）、`/ws/control` の受け取り。
- 取り込みの戻し（`compensate`）。
- 画面：元の音の大きさのつまみ、オン・オフ。

**確かめること：**
- M3 を行い、`compensate` を決める（engines.md C4、C5）。
- 停止、engine を強制終了、LiveDub を強制終了の3通りで、元の音量に戻る（強制終了は次の起動で戻る）。

## 段階4　画面と使い勝手

- メイン画面、字幕の小窓、履歴、設定、測定（ui-spec.md）。
- 用語集、書き出し（SRT・Markdown）、ショートカット、初回起動の流れ。
- M5（訳の質）、M6（読み上げの速さ）を行い、`ja_chars_per_sec`、`base_speed`、`max_speed`、プロンプトを決め直す。

**確かめること：** 30 分の講座を、画面だけの操作で開始から書き出しまでできる。M5 の平均が 4 以上、M6 で決めた速さで聞き取れる。

## 段階5　遅れを詰める（必要なら）

M1 で目標に届かなかった区間から順に手を打つ。

**先に行った分（2026-12-29、段階3より前）：** 間を空けない講座で約 10 秒遅れたため、文の終わりで切ること（`early_cut`）と、合成した声の前後の無音を切ることを先に入れた。前後の数字は pipeline.md §11 と measurements.md。

残りの候補：

- 区切り待ち：`silence_end_ms` を 500 → 350ms。文の途中で切れる割合と引き換え。
- 文字起こし：large-v3-turbo、`beam_size` を 5 → 1〜3。
- 保留：`hold_max_sec` を 2.0 → 1.2 秒。
- 翻訳：考える量を減らす（`think: false` は効かない。engines.md L1）、プロンプトを短く、文脈を 3 → 1 組、LM Studio や Muse Inference と比べる。
- 合成：先読みを 2 つに。GPU モードは同時のとき 0.1 秒しか縮まらない（段階0の実測）。
- ASR の方式：SimulStreaming を ASR エンジンとして足して比べる（engines.md §2）。

**2026-12-30 に試した分**（measurements.md）：訳を短くする指示、文脈 3 → 1 組、gemma4、translategemma は、どれも採らない。読む速さ（基本 1.5・最大 1.7）は効きそうなので、聞き取れるかを確かめてから決める。残りは 2027-01-10 の後に行う。

**確かめること：** 変えるたびに M1 を測り、pipeline.md §11 に前後の数字を残す。

## 段階6　Mac 対応

2027-02-24 と 3-02 の交流会で見せるため、段階5の残りより先に行う（2026-12-30 に決めた）。1-10 に友人に見てもらう。手順は `docs/mac.md`。

| 期限 | すること |
|---|---|
| 1/3 | Mac で3つを同時に動かして速さを測り、1/10 に Mac で見せるかを決める |
| 1/8 | アプリの音の取り込みと画面を Mac で動かす |
| 1/9 | 通しの練習 |
| 1/10 | 友人に見せる。間に合わなければ Windows 版か、その録画 |
| 2/10 | 感想の反映、元の音を下げる機能、Mac 用のインストール方法 |
| 2/11〜23 | 新しい機能は足さず、当日と同じ環境で練習する |

- 取り込み：Core Audio のプロセスタップ（macOS 14.2 以降とされる。アプリごとに元の音を消せる）。だめなら ScreenCaptureKit。`capture/` に `record` を足す。
- 文字起こし：mlx-whisper（`asr_mlx_whisper.py`）。→ 作った（2026-12-30。Mac 実機ではまだ動かしていない）
- 翻訳：24GB に収まる軽いモデル（gemma4:12b、translategemma:12b）を M2・M5 で比べる。
- 読み上げ：AivisSpeech の Mac 版。ダッキングは最初は無し。

**確かめること：** MacBook Pro M2 で音声1を流し、M1 の遅れを測る。Windows との差を書く。

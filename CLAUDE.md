# CLAUDE.md — LiveDub（仮称）

このファイルは Claude Code がこのリポジトリで作業するときのルールです。最初に必ず読んでください。

## このアプリは何か

PC から出ている英語の音声を、アプリ単位で直接拾い、faster-whisper で文字起こしし、ローカルの LLM（Ollama の `muse-glimmer-1.5:latest`）で日本語に訳し、AivisSpeech で読み上げるデスクトップアプリです。読み上げている間は元の音を自動で小さくします。目標は「話し終わりから 2〜4 秒で日本語の声が流れる」こと。字幕（英語と日本語）も画面に出します。

## 絶対に守ること

1. **外部に送信しない。** 通信は 127.0.0.1 のみ（Ollama、AivisSpeech、engine）。クラウドの API、テレメトリ、CDN のフォントや JS を入れない。モデルの初回ダウンロード（Hugging Face）だけは例外で、設定画面から本人が実行したときだけ行う。
2. **自分の読み上げを拾い直さない。** 音の取り込みは「アプリ単位の録音」（Windows のプロセスループバック）で行い、LiveDub 自身とその子プロセスの音は必ず除く。システム全体のループバック（全部の音）を初期値にしない。
3. **エンジンは差し替えられるようにする。** 文字起こし（ASR）・翻訳（LLM）・読み上げ（TTS）は `engine/livedub/engines/` の共通インターフェースの裏に置き、設定で切り替える。特定のエンジンの都合をパイプラインの中に書かない。
4. **数値パラメータを直書きしない。** 区切りの無音の長さ、最大の区切り長、読む速さ、音量を下げる割合、遅れの上限などは設定（`config/livedub.example.toml` → SQLite の settings 表）から読む。
5. **時刻を全部残す。** 1つの発話ごとに、音が入った時刻から読み上げが終わった時刻まで、各段階の時刻をミリ秒で記録する（`docs/pipeline.md` §8）。遅れの改善はこの記録で判断する。推測で「速くなったはず」と書かない。
6. **元の音量は必ず戻す。** 音量を下げたアプリは、停止・異常終了・アプリ終了のどれでも元の音量に戻す。戻す処理は Rust 側でも持つ（engine が落ちても戻るように）。
7. **録音を勝手に保存しない。** 取り込んだ音声のファイルを保存するのは検証モードを、読み上げた音声のファイルを保存するのは「読み上げの音声を保存する」を、本人がオンにしたときだけ（どちらも初期値はオフ）。文字起こしと訳のテキストは保存してよい（履歴画面で見返すため）。

## 言葉

- Shin さんへの返事、説明、コミットメッセージの本文は日本語。
- 画面の文言は日本語。コードの識別子は英語。
- ドキュメント（`docs/`）は日本語。決めたことが変わったら、コードと一緒に該当ドキュメントも直す。

## 最初に読む順番

1. `docs/requirements.md` — 何を作るか、作らないか、遅れの目標
2. `docs/architecture.md` — 構成、プロセス、フォルダ、API、DB
3. `docs/pipeline.md` — 取り込み・区切り・文字起こし・翻訳・読み上げ・音量調整の中身
4. `docs/engines.md` — 各エンジンの事実と「要確認」
5. `docs/ui-spec.md` — 画面
6. `docs/measurement.md` — 遅れと精度の測り方
7. `docs/roadmap.md` — 開発の順番と、各段階で確かめること
8. `docs/mac.md` — Mac で動かす手順
9. `config/livedub.example.toml` — 設定の初期値

## 技術スタック

- shell：Tauri 2（Rust）。**音の取り込み（WASAPI のプロセスループバック）とアプリの音量操作は Rust**（`wasapi` クレートと `windows` クレート）
- ui：Next.js（App Router、`output: 'export'`）＋ TypeScript strict
- engine：Python 3.12、**uv で管理**、FastAPI ＋ uvicorn。faster-whisper、silero-vad、httpx、sounddevice
- 外部のローカルサービス：Ollama（翻訳）、AivisSpeech Engine（読み上げ）。LiveDub を開いたとき、動いていなければアプリを起動し、入っていなければ公式のダウンロードページを案内する（インストールは本人がする）。LiveDub を閉じても、この2つは終わらせない。Ollama のクラウドモデル（この PC の外で動くもの）は使わない
- データ：SQLite（WAL）。セッションごとの字幕と時刻の記録
- 開発機：Windows 11、RTX 5090。音の入力がない環境でも `--source file` で WAV を流して全体が動くようにする

## よく使うコマンド

```powershell
# engine
cd engine
uv sync
uv run pytest
uv run livedub-engine check      # GPU、faster-whisper、Ollama、AivisSpeech の確認
uv run livedub-engine --port 0   # サーバーだけを起動
# ファイルを実時間で流して全体を動かす（--mute は音なし、--max-sec 60 は初めの60秒だけ）
uv run livedub-engine --source file --file ..\samples\lecture01.wav
uv run livedub-engine report     # 直近のセッションの遅れと内訳（M1）
uv run livedub-engine subtitles --format srt-ja   # 直近のセッションの字幕を書き出す（srt-en、srt-both、md も）
uv run livedub-engine retranslate --session 50   # 測定画面で点を付ける文を、いまの設定で訳し直す（M5）
uv run livedub-engine voice      # 保存した読み上げの音声を、1本の WAV にする（保存は --set voice.save=true か設定画面で）

# エンジン単体の速さ（docs/measurement.md M2。結果は data/bench/ に残る）
uv run livedub-engine bench asr --file ..\samples\lecture01.wav --chunks 3,5,8
uv run livedub-engine bench llm --sentences ..\tools\bench_sentences_en.txt --think low
uv run livedub-engine bench tts --sentences ..\tools\bench_sentences_ja.txt --speeds 1.0,1.25,1.5
uv run livedub-engine bench all --file ..\samples\lecture01.wav

# ui + desktop（npm install は apps/ui の分も入れる。画面の開発サーバーは 3410 番）
cd apps/desktop
npm install
npm run tauri dev
npm --prefix ../ui test          # 画面の、字幕の並べ方とグラフの計算のテスト
cd src-tauri
cargo test
cargo run --example capture_probe -- chrome.exe   # アプリ単位の録音の確認（--exclude で「以外の全部」）

# インストーラー（リポジトリの直下で。--pack-only は部品を集めて動くかを確かめるところまで）
uv run --no-project tools/build_installer.py
```

## 進め方

- `docs/roadmap.md` の段階0から順に進める。
- 各段階を始める前に、作るファイルと手順を短い計画にして Shin さんに見せ、了承を得てから実装する。
- 段階の終わりに、roadmap の「確かめること」をすべて満たしたかを報告する。満たせなかったものは理由と一緒に書く。
- 実際の音を流して測る確認（遅れ、精度、音量を下げたときの影響）は Claude Code からはできないことが多い。Shin さんに実行してもらう手順（コマンドと見る場所）を書いて渡す。結果は `docs/measurements.md` に残す。
- `docs/engines.md` の「要確認」が分かったら、その文書を直す。推測で決めた実装には `# 要確認:` のコメントを付ける。

## テスト

- engine の `pipeline/`（segmenter、sentence、pacing、lag）は純粋な関数にし、pytest で確かめる。
- エンジンには偽物（`FakeAsr`、`FakeLlm`、`FakeTts`。決まった時間だけ待って決まった結果を返す）を用意し、GPU・Ollama・AivisSpeech がなくてもパイプライン全体のテストが通るようにする。
- 遅れの制御（読む速さを上げる、要約訳に切り替える、文を飛ばす）は、偽物のエンジンで「話す速さ」と「処理の速さ」を変えたテストで確かめる。
- Windows 専用のコード（WASAPI、音量操作）は `cfg(windows)` / `sys.platform == "win32"` のときだけ使い、他の OS ではテストを飛ばす。

## やってはいけないこと

- クラウドの文字起こし・翻訳・読み上げ API を、たとえ予備としてでも組み込む。
- システム全体のループバックを、本人が設定で選んでいないのに使う。
- 音量を下げたまま終了する経路を残す。
- 録音した音声や字幕を git に入れる（`.gitignore` に入れる）。
- 遅れを良く見せるために、記録する時刻の取り方を変える。変えるなら理由を `docs/pipeline.md` に書く。

## Git

- 段階ごとにブランチを切り、小さくコミットする。
- コミットメッセージは「段階N: 何をしたか」の形で日本語。

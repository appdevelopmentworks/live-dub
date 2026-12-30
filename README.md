# LiveDub（仮称）— 英語の音声をその場で日本語の声にするアプリ

PC から出ている英語の音声（YouTube、オンライン講座、Zoom、手元の動画ファイルなど）をそのまま拾い、文字起こし → 日本語訳 → 読み上げを手元のPCだけで行う、同時通訳のようなデスクトップアプリです。日本語の声は、話し終わりから 2〜4 秒遅れで流れることを目標にします。

構成は全部自前です。

```
PC の音（アプリ単位で拾う） → faster-whisper（文字起こし） → muse-glimmer-1.5（Ollama・翻訳） → AivisSpeech（読み上げ）
                                     ↘ 字幕（英語・日本語）を画面に出す      ↘ 元の音量を自動で下げる
```

## このフォルダの中身

| ファイル | 内容 |
|---|---|
| `CLAUDE.md` | Claude Code 向けの作業ルール（最初に読まれる） |
| `docs/requirements.md` | 要求定義（何を作るか、作らないか、遅れの目標） |
| `docs/architecture.md` | 構成、フォルダ、プロセス、API、DB |
| `docs/pipeline.md` | 音の取り込み・区切り・文字起こし・翻訳・読み上げ・音量を下げる処理の中身と数値の初期値 |
| `docs/engines.md` | 使うエンジン（faster-whisper、Ollama、AivisSpeech、Windows のアプリ単位の録音）について調べた事実と、確かめられていないこと |
| `docs/ui-spec.md` | 画面（メイン画面、字幕の小窓、設定） |
| `docs/measurement.md` | 遅れと精度の測り方（ライブキャプションとの比べ方も） |
| `docs/roadmap.md` | 開発の順番（段階0〜6） |
| `config/livedub.example.toml` | 設定の初期値 |

## インストーラーを作る（Windows）

```powershell
cd C:\Dev\live-dub
uv run --no-project tools/build_installer.py
```

`apps/desktop/src-tauri/target/release/bundle/nsis/` にできる。くわしくは `docs/architecture.md` §3.1。

## 始め方

1. このフォルダの中身を `C:\Dev\live-dub` にそのまま置く。
2. `C:\Dev\live-dub` で `git init` する。
3. そこで Claude Code を起動し、最初に次のように頼む。

```
CLAUDE.md と docs/ を全部読んで、段階0（土台と各エンジンの疎通確認）の計画を立ててください。
作るファイルとコマンドを一覧にして、実装の前に見せてください。
```

## 動かす前に用意するもの（Windows）

- Windows 11（アプリ単位の録音は Windows 10 Build 20348 以降が必要）
- NVIDIA ドライバ（CUDA 12 に対応する版。cuBLAS は `uv sync` で入る。CUDA Toolkit と cuDNN は不要。RTX 5090 で動くことを段階0で確認済み）
- Ollama と翻訳モデル（初期値は `muse-glimmer-1.5:latest`。画面の「設定」で、Ollama に入っている別のモデルに変えられる）
- AivisSpeech
- Ollama と AivisSpeech は、LiveDub を開いたときに動いていなければ自動で起動する。入っていなければ、ダウンロードページを案内する
- 文字起こしのモデル（初期値は large-v3、約 3.1 GB）。なければ、画面の「設定」の「文字起こし」でダウンロードする
- uv、Node.js、Rust（Tauri 2 の前提ツール一式）

## Shin さんに決めてほしいこと（仮の初期値で書いてあります）

| # | 決めること | 仮の初期値 |
|---|---|---|
| 1 | アプリの名前 | LiveDub（仮称）、フォルダは `C:\Dev\live-dub` |
| 2 | 読み上げの声（AivisSpeech の話者とスタイル） | 初回起動時に一覧から選ぶ。選ぶまでは一覧の先頭 |
| 3 | 訳の文体 | です・ます調、短めの話し言葉 |
| 4 | 元の英語の音をどこまで下げるか | 読み上げ中だけ 30% に下げる（0% にもできる） |
| 5 | 遅れがたまったときの方針 | まず読む速さを上げ（最大 1.5 倍）、それでも追いつかなければ短い要約訳に切り替える。文を飛ばすのは最後の手段 |
| 6 | 字幕の小窓を常に手前に出すか | 出す（オフにもできる） |
| 7 | Mac 対応をいつやるか | 段階5の残りより先に行う（2026-12-30）。2月24日と3月2日の交流会で見せる。日程は `docs/roadmap.md` 段階6 |
| 8 | 文字起こしの英語以外への対応 | 当面は英語だけ。設定で言語を変えられる口だけ用意する |

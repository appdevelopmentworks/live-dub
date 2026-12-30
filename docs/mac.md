# Mac で動かす（段階6）

最終更新: 2026-12-30

MacBook Pro M2（24GB）で LiveDub を動かし、速さを測る手順。**いまできるのは、画面を開くことと、音声ファイルを流して測ることまで。** ほかのアプリの音の取り込みは、これから作る。

## 1. 先に確かめること

- 画面左上のリンゴマーク →「この Mac について」で、**macOS 15 以降**。文字起こしに使う mlx が、macOS 15 以降向けにしか配られていない。
- ディスクの空きが 30GB 以上（モデルとアプリ、組み立ての途中のファイル）。

## 2. 入れるもの

| もの | 入れ方 |
|---|---|
| Xcode のコマンドラインツール（git を含む） | ターミナルで `xcode-select --install` |
| uv | https://docs.astral.sh/uv/ の手順 |
| Node.js（LTS） | https://nodejs.org/ |
| Rust | https://rustup.rs/ の手順 |
| Ollama | https://ollama.com/download |
| AivisSpeech | https://aivis-project.com/speech/ 。入れたら一度開き、Windows と同じ声を入れる |

## 3. LiveDub を置く

```bash
git clone https://github.com/appdevelopmentworks/live-dub.git ~/Dev/live-dub
cd ~/Dev/live-dub
git switch mac
cd engine && uv sync && uv run pytest
cd ../apps/desktop && npm install
```

測るための音声（`samples/lecture01.wav.m4a`）は git に入れていない。AirDrop や USB メモリで、Mac の `~/Dev/live-dub/samples/` に写す。

翻訳のモデル（muse-glimmer-1.5 は 19GB で、24GB の Mac には大きすぎる見込み）：

```bash
ollama pull gemma4:12b           # 7.7GB
ollama pull translategemma:12b   # 8.1GB
```

## 4. 画面を開く

```bash
cd ~/Dev/live-dub/apps/desktop
npm run tauri dev
```

1. 「設定」→ 文字起こしのモデルで、**large-v3-turbo** をダウンロードして選ぶ（1.6GB）。
2. 「設定」→ 翻訳のモデルで、`gemma4:12b` を選ぶ。
3. 「疎通確認」を押し、全部が緑になるか見る。

## 5. 速さを測る

ほかの大きなアプリ（ブラウザのたくさんのタブなど）を閉じ、電源につないで行う。画面は閉じておく。

```bash
cd ~/Dev/live-dub/engine
# 3つを同時に動かしたときの速さと、メモリの使用量
uv run livedub-engine --set asr.model=large-v3-turbo --set llm.model=gemma4:12b bench all --file ../samples/lecture01.wav.m4a
# 通しの遅れ（初めの60秒。音も出す）
uv run livedub-engine --set asr.model=large-v3-turbo --set llm.model=gemma4:12b --source file --file ../samples/lecture01.wav.m4a --max-sec 60
uv run livedub-engine report
```

`llm.model` を `translategemma:12b` に変えて、もう一度行う。結果は `docs/measurements.md` に書く。

| 見るところ | Windows（RTX 5090） | Mac で見せられる目安 |
|---|---|---|
| 遅れの中央値 | 2.5〜3.9 秒 | 5 秒以内 |
| 文を飛ばした割合 | 0% | 0% |
| メモリの空き | — | 2GB 以上残る |

目安は、交流会で「同時通訳」と感じてもらえる所として仮に置いた値。測ったあとで見直す。

## 6. まだないもの

- ほかのアプリの音の取り込み（macOS の Core Audio プロセスタップで作る予定。ScreenCaptureKit より、アプリごとに元の音を消せる分だけ向いている）
- 元の音を小さくすること
- Mac 用のインストーラー

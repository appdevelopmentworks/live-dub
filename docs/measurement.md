# LiveDub（仮称）遅れと精度の測り方

最終更新: 2026-12-29

Shin さんの3つの疑問（リアルタイムの速さ、faster-whisper とライブキャプションの精度の差、AivisSpeech の読み上げの速さ）に、数字で答えるための手順です。結果は `docs/measurements.md`（実装時に作る）に、日付・設定・数字で残します。

## 0. 用意するもの

- **検証用の音声 5 本**（`samples/`、git に入れない）。人が付けた英語字幕のある講座や講演を、各 10〜30 分。
  1. はっきり話す1人の講座（主な用途）
  2. 早口の講座
  3. なまりのある話し手
  4. BGM のある解説動画
  5. 2人の対談
- 各音声の **正解の英語字幕**（人が付けたもの。自動字幕は正解にしない）。
- 音声は手元で再生できる形（WAV か MP4）にしておく。同じ音を何度も同じ条件で流すため。

## M1 区間ごとの遅れ（いちばん大事）

**ねらい：** 「話し終わりから何秒で日本語が流れるか」と「どこで時間を食っているか」。

1. 設定は初期値のまま。取り込み元を動画プレーヤーにし、音声1を最後まで流す。
2. 測定画面でそのセッションを開き、次を記録する（`uv run livedub-engine report` でも同じ数字を出せる）。
   - 遅れ（play_start − src_end）の中央値、9割の値、最大
   - 話し始めから声が出るまで（play_start − src_start）の中央値、9割の値、最大。体感のずれに近い
   - 区間ごとの平均（区切り待ち、文字起こし、保留、翻訳、合成、再生の待ち）
   - 最初の 5 分と最後の 5 分の遅れの中央値の差（積もっていないか）
   - 段階（ふつう・速める・縮める・飛ばす）にいた割合
3. 音声2（早口）でも同じことをする。

取り込み（段階2）ができるまでは、ファイルを直接流して測る。`--mute` は音を出さず、再生にかかる時間だけ進める。

```powershell
cd engine
uv run livedub-engine --source file --file ..\samples\lecture01.wav.m4a --mute --note "M1"
uv run livedub-engine --set asr.partial_enabled=false --source file --file ..\samples\lecture01.wav.m4a --mute --note "途中の字幕オフ"
uv run livedub-engine report --session 2
```

**合格の目安：** 音声1で中央値 3 秒以内、9割が 4 秒以内、最後の 5 分の増えが 2 秒以内。

## M2 エンジン単体の速さ

**ねらい：** 3つのエンジンそれぞれの素の速さ。パイプラインの外で測る。

```powershell
cd engine
uv run livedub-engine bench asr --file ..\samples\lecture01.wav --chunks 3,5,8   # 区切りの長さ別
uv run livedub-engine bench asr --file ..\samples\lecture01.wav --compute-type int8_float16
uv run livedub-engine bench asr --file ..\samples\lecture01.wav --model large-v3-turbo
uv run livedub-engine bench llm --sentences ..\tools\bench_sentences_en.txt --think low   # 50 文
uv run livedub-engine bench tts --sentences ..\tools\bench_sentences_ja.txt --speeds 1.0,1.25,1.5 --label cpu
uv run livedub-engine bench all --file ..\samples\lecture01.wav --label cpu       # 3つ同時
```

| エンジン | 測るもの |
|---|---|
| faster-whisper | 区切り 3 / 5 / 8 秒の文字起こし時間（中央値・最大）、VRAM。large-v3、large-v3-turbo、float16 と int8_float16 |
| muse-glimmer-1.5 | 最初のトークンまでの時間、1文の訳が終わるまでの時間、トークン／秒、途中で切れた数と訳が空の数 |
| AivisSpeech | 20〜40 字の1文の合成時間、できた音の長さ、合成時間 ÷ 音の長さ（1 未満なら話すより速く作れている）。CPU モードと GPU モード、速さ 1.0 / 1.25 / 1.5 |

同時に載せた状態（3つとも起動）でも測り、単体との差を見る（GPU の取り合い）。`bench all` が、単体と同時の両方の時間と VRAM の最大を出す。GPU を使う計測は、同時に2つ走らせない。

## M3 ダッキングが文字起こしに与える影響

1. 1kHz の音のファイルを流し、`duck_level` 1.0 と 0.3 で録った音の大きさ（RMS）を比べる（`engines.md` C4）。
2. 音声1の同じ 5 分を、ダッキングなし / ダッキングあり（戻しなし）/ ダッキングあり（戻しあり）で流し、M4 と同じ方法で WER を比べる。
3. 結果で `compensate` を true か false に決める。

## M4 文字起こしの精度（ライブキャプションとの比較）

**ねらい：** 公開の比較が見つからなかったので、同じ音で並べて測る。

1. 検証モードをオンにして音声1〜5を流し、LiveDub の文字起こし（segments の text、捨てた区切りは除く）を保存する。
2. 同じ音声を Windows のライブキャプション（Windows キー＋Ctrl＋L）で流し、`tools/livecaptions_dump.ps1` で字幕の文字を書き出す（先にライブキャプションの言語を英語にする）。
   - ライブキャプションの字幕の窓の文字は、Windows の UI Automation で読める（LiveCaptions-Translator という無料アプリが同じ方法で読んでいる）。0.5 秒ごとに読んだまま残し、`tools/wer.py` が1本につなぐ（字幕は出たあとで直されるので、最後の形を使う）。
   - LiveDub と同時に流してもよいが、GPU と CPU の取り合いで LiveDub の速さが変わるので、精度だけを見る回として分ける。
   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\livecaptions_dump.ps1 -Seconds 180 -Out measurements\raw\lecture01_lc.txt
   cd engine
   uv run python ..\tools\wer.py --prefix --ref ..\samples\lecture01.srt --hyp session:50 --hyp ..\measurements\raw\lecture01_lc.txt
   ```

3. `tools/wer.py` で、正解の字幕と比べた単語誤り率（WER）を出す。比べる前に、両方とも小文字にする、句読点を取る、数字の書き方をそろえる（`twenty five` と `25`）。
4. 記録する表：

| 音声 | large-v3 | large-v3-turbo | ライブキャプション | 備考 |
|---|---|---|---|---|
| 1 はっきり | | | | |
| 2 早口 | | | | |
| 3 なまり | | | | |
| 4 BGM | | | | |
| 5 対談 | | | | |

5. あわせて、無音や BGM だけの区間で勝手な文が出た数（捨てた数と、捨てきれず残った数）も数える。

**目安：** 音声1で WER 10% 以下。ライブキャプションより明らかに悪ければ、区切りの数値と initial_prompt の使い方を見直す。

## M5 訳の質

1. 測定画面で音声1のセッションを開き、「評価を始める」で 1〜5 を付ける。文は 30 個をばらばらに選ぶ（同じセッションなら、いつも同じ文）。
   - 5：そのまま通訳として使える／4：少し不自然だが意味は正しい／3：意味は分かるが抜けや誤りがある／2：意味が違う部分が多い／1：使えない
2. 同じ 30 文を、考える量や、通常の訳と要約訳で比べる。英語の文を保存してあるので、翻訳だけやり直せる：`uv run livedub-engine retranslate --session 12`（`--think low,medium` や `--mode full` も付けられる。モデル、文体、用語集は、いまの設定を使う）。実行してから測定画面を開き直すと、続きから付けられる。
   - どの設定の訳かは、付けている間は出さず、並びも混ぜる。言葉まで同じ訳は、1回だけ付ければ全部に入る。
   - 「直前の流れ」には、どの設定でも、動かしたときの訳を渡す。
3. よくある誤りを `docs/measurements.md` に書き、用語集やプロンプトの直しにつなげる。

**目安：** 平均 4 以上。

## M6 AivisSpeech の読み上げ速度と聞き取りやすさ

1. M2 の結果から、1.0 / 1.25 / 1.5 倍の音の長さと合成時間を表にする。
2. 測定画面の「聞いて確かめる」で、同じ 10 文を 3 つの速さで聞き、聞き取れたかを本人が ○△× で付ける。速いほうから聞く（本番ではどの文も初めて聞くので、速い回を、文を知らないうちに済ませる）。答えは声ごとに残る。
3. 測定画面の「1秒に読む字数」（1倍の速さに直した値）から `ja_chars_per_sec` を決め直す（`pipeline.md` §6.2）。
4. `base_speed` と `max_speed` を決める。

## 測ったあとにすること

- 数値を変えたら `config/livedub.example.toml` と `docs/pipeline.md` §11 の「変えた記録」を直す。
- 目標に届かない区間が分かったら、roadmap の段階5（詰める）で手を打つ順番を決める。

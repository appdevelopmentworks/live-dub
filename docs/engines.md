# LiveDub（仮称）使うエンジンの事実と要確認

最終更新: 2026-12-29（2026-12-29 に各公式ページ・リポジトリで確認）

ここに書いたことは、実装の前提です。「要確認」は段階0〜4で実際に測り、分かったら書き換えます。

## 1. 音の取り込み：Windows のアプリ単位の録音（プロセスループバック）

**分かっていること**

- `ActivateAudioInterfaceAsync` に `AUDIOCLIENT_ACTIVATION_PARAMS`（種類 `AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK`）と `AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS` を渡して使う。
- `PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE`：指定したプロセスとその子プロセスの音だけを拾う。
- `PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE`：指定したプロセスとその子プロセスの音を除いて、残りを全部拾う。
- 必要な OS は Windows 10 Build 20348 以降（Windows 11 は満たす）。
- 特定の出力機器に結びつかない（出力先ごとに取り込みを作らなくてよい）。
- 対象のプロセスが音を出していないときは無音が届く。
- Rust の `wasapi` クレート（0.29.0、2026-12-28）に、単一アプリの音を録る例 `record_application` がある。
- **C1（解決、2026-12-29）：** `AudioClient::new_application_loopback_client(pid, include_tree).join()`。`include_tree` が `true` で include、`false` で exclude。1kHz の音で確かめ、include では拾え、exclude では完全に無音になった（`examples/capture_probe.rs`）。COM の初期化は `windows_core::init_mta()`（`wasapi::initialize_mta` は 0.29.0 で非推奨）。
- **C3（解決、2026-12-29）：** Chrome と Edge は、親プロセスの指定（include）で拾える（音は AudioService という子プロセスが出している）。コピー防止（DRM）つきの動画で拾えるかは未確認（C7）。
- **C6（解決、2026-12-29）：** 「プロセスとその子孫」は、親子の番号がつながっていても途中で切れることがある。`livedub-desktop` → `uv` → `livedub-engine.exe`（uv が作る中継役）→ `python` の並びで、音を出すのは最後の python。中継役から上を指定すると、include では無音、exclude では読み上げの音が**入ってしまった**。python 自身を指定すれば、exclude で完全に無音になる。**除くときは、音を出しているプロセスそのものを指定する。**
- **C4（解決、2026-12-29）：** アプリの音量（`ISimpleAudioVolume`）を下げると、アプリ単位の録音も同じ割合で小さくなる。1kHz の音で音量を 1.0 → 0.3 にすると、録った音はちょうど 0.300 倍。録った音に現れるのは 29〜30ms 後（`examples/duck_probe.rs`、2回とも同じ）。
- **C5（解決、2026-12-29）：** Windows 全体の音量を半分にしても、録った音は変わらない（1.000 倍）。
- **C2（解決、2026-12-29）：** 形式は受け取るのではなく、こちらから指定する。48kHz・2ch・float32（`autoconvert: true`）が通り、10ms ごとに届く。対象が無音のときも無音のデータが同じ間隔で届く。モノラルの音は左右に約 3dB ずつ下がって入る。

**要確認**

| # | 何を | どう確かめるか | 段階 |
|---|---|---|---|
| C7 | Udemy など、コピー防止（DRM）つきの動画の音が拾えるか | Shin さんの Udemy の講座を流し、取り込み元に選ぶ。「取り込み元から音が出ていません」が出たら拾えていない | 2 |

出典：Microsoft Learn「PROCESS_LOOPBACK_MODE」「Application loopback audio capture」「Loopback Recording」「Session Volume Controls」、docs.rs の wasapi クレート。

## 2. 文字起こし：faster-whisper

**分かっていること**

- CTranslate2 で動く Whisper。GPU（CUDA）で float16 が使える。LinguaCast でも使っている。
- **A1（解決、2026-12-29）：** RTX 5090（ドライバ 610.88）で動く。faster-whisper 1.2.1 ＋ CTranslate2 4.9.5。
  - **cuDNN は不要**（CTranslate2 4.6.3 以降。faster-whisper の README は「必要」のまま）。Blackwell 向けのビルドは 4.9.1 から。
  - 要るのは cuBLAS 12 だけ。`nvidia-cublas-cu12` で入れる。12.9.3.13 には Windows 用がないので 12.9.2.10 に固定。CTranslate2 が見つけられるよう、絶対パスで先に読み込む（`cuda_libs.py`）。
  - PyAV 19 では音声ファイルを読めない（`metadata_errors` が無くなった）ので `av<19` に固定。
- **A2（解決、2026-12-29）：** large-v3・float16 で、5 秒の区切りが 0.18 秒、8 秒が 0.26 秒、VRAM は最大 3.7GB。ただし翻訳と重なると 5 秒の区切りが 0.87 秒になる（`docs/measurements.md`）。
- 無音1秒を渡すと「Thank you.」を返した。`docs/pipeline.md` §4.1 の「捨てる」処理は必ず要る。
- 流しながらの文字起こしの代表的なやり方は2つ。
  - **whisper_streaming（LocalAgreement）**：同じ文字が2回続けて出たら確定させる方式。faster-whisper を推奨の裏方にしている。長い話で約 3.3 秒の遅れと報告されている。作者は「2025 年には古くなりつつあり、SimulStreaming に置き換わる」と書いている。
  - **SimulStreaming（AlignAtt）**：Whisper の注意の向きで「どこまで聞いた音を書いたか」を見て止める方式。作者の言では whisper_streaming の約 5 倍速い。ただし裏方は PyTorch 版の Whisper で、faster-whisper ではない。large-v3 で 10GB 以上の VRAM を推奨。ライセンスは MIT。
- LiveDub は最初、**無音で区切って区切りごとに faster-whisper にかける方式**にする（`docs/pipeline.md` §3〜5）。理由：読み上げには確定した文が要るので、途中の文字を早く確定させる利点が小さい。講座は文の切れ目で短い無音が入ることが多い。仕組みが単純で、遅れの内訳を測りやすい。
- 段階5で、遅れが目標に届かない場合に SimulStreaming を ASR エンジンの1つとして足して比べる（ASR を差し替えられる作りにしておくのはこのため）。

**要確認**

| # | 何を | どう確かめるか | 段階 |
|---|---|---|---|
| A3 | large-v3-turbo、distil 系のモデルとの精度の差（速さは測った。turbo は 5 秒の区切りで 0.06 秒、翻訳と重なって 0.24 秒） | measurement の M4 | 2 |
| A4 | ライブキャプションとの精度の差（公開の比較は見つからなかった） | measurement の M4 | 2 |
| A5 | mlx-whisper の速さ（M2）と、聞き直しをしないことの精度への影響 | `docs/mac.md` §5、measurement の M4 | 6 |

### Mac：mlx-whisper

- mlx-whisper 0.4.3 ＋ mlx 0.33。**macOS 15 以降**向けにしか配られていない。torch も入れようとするが、使うのはモデルの形を変えるときだけなので入れない（`pyproject.toml` の `override-dependencies`）。
- 複数の候補を比べる探し方（beam）はない（`beam_size` を渡すとエラー）。
- モデルの名前をそのまま渡すと、手元にないとき**勝手にダウンロードする**。必ずフォルダーを渡す。
- `mlx_whisper.transcribe` で語の時刻を取ると、最後の語のあとの余りを文字起こしし直す（faster-whisper と同じ）。2 秒の音で文が 4 つ返った。その下の関数（`decode` と `add_word_timestamps`）を直接使う。
- 語の時刻の計算は、初めの1回だけ準備に数秒かかる。モデルを読み込むときに済ませる。
- テストは、その場で作る小さな乱数のモデルで本物の mlx を動かす。Windows でも `mlx` と `mlx-cpu` を入れれば動く（ふだんの Windows の環境には入れないので、飛ばされる）。

出典：GitHub ufal/whisper_streaming、ufal/SimulStreaming、論文「Turning Whisper into Real-Time Transcription System」（arXiv 2307.14743）。

## 3. 翻訳：Ollama の muse-glimmer-1.5

**分かっていること（Meta の発表を伝える記事による）**

- 30B のデンス（MoE ではない）モデル。ライセンスは Apache 2.0。画像・動画の入力もできる。文脈は最大 100 万トークン。
- Ollama では `ollama run muse-glimmer-1.5`。ライブラリのページでダウンロード 19GB。
- 考える量（reasoning effort）は low から xhigh まで選べる（Meta の説明）。
- RTX 5090 での速さは INT4 で約 272 トークン／秒、NVFP4 で約 259 トークン／秒（入力 128 トークン、1件ずつ）。**ただしこれは DFlash-2 という先読みの高速化を使った値**で、Ollama で同じ速さが出るかは分からない。
- 英語以外の成績は英語より下がる（Omnilingual GAIA で英語 84.0、英語以外 73.0）。日本語だけの成績、翻訳の成績は見つからなかった。

**Ollama 側の事実**

- `/api/chat` の `think` に `true` / `false` / 段階名（例：gpt-oss は low / medium / high）を渡せる。モデルが受け付ける値は `/api/show` の `thinking` の値で分かる。知らない段階名を送るとモデルの既定になる。
- **L1（解決、2026-12-29、Ollama 0.40.26）：** muse-glimmer-1.5 が受け付ける値は `low` / `medium` / `high` / `xhigh`、**既定は `xhigh`**。
  - `false` は一覧になく、送っても考えるのは止まらない（速さも考えた量も `low` とほぼ同じ）。考えるのを切る方法は見つかっていない。
  - 送らないと既定の `xhigh` になり、`num_predict 200` では考えるだけで使い切って訳が空になった。**必ず `low` を送る。**
  - `num_predict` には考えた分も数えられる。
- **L2（解決、2026-12-29）：** `low` で 50 文を訳し、1文の終わりまで中央値 0.92 秒、9割 1.22 秒、約 200 トークン／秒。訳の1文字目まで 0.88 秒なので、時間の大半は考えている時間。
- **L4（解決、2026-12-29）：** faster-whisper（large-v3・float16）と AivisSpeech も動かして最大 26.8GB（他のアプリの約 3GB を含む）。AivisSpeech を GPU モードにすると 28.2GB。
- 載せると VRAM が 19.3GB 増える（`num_ctx 8192`）。`/api/ps` の `size_vram` は 3.3GB と出て当てにならない。

**要確認**

| # | 何を | どう確かめるか | 段階 |
|---|---|---|---|
| L3 | 考えないモデルや、考える量を減らす別の方法と、`low` との速さと訳の質の差（`false` は効かない。L1） | measurement の M5 | 4 |

出典：SmartScope「Muse Glimmer 1.5」（Meta の 2026-12-18 の研究ブログを要約した記事）、Ollama ドキュメント「Thinking」。

## 4. 読み上げ：AivisSpeech Engine

**分かっていること（GitHub Aivis-Project/AivisSpeech-Engine）**

- 既定のポートは 10101。API の説明は `http://127.0.0.1:10101/docs`。
- VOICEVOX と同じ呼び方：`POST /audio_query?speaker=` で AudioQuery を作り、`POST /synthesis?speaker=` で WAV を作る。`GET /speakers` で話者とスタイルの id。**id は固定ではない**。
- `intonationScale` は VOICEVOX と意味が違い、選んだスタイルの感情の強さ（0.0〜2.0、既定 1.0）。
- `tempoDynamicsScale` は AivisSpeech だけの項目（話す速さの緩急、0.0〜2.0、既定 1.0）。
- `pitchScale` は 0.0 から変えると音質が落ちることがある。`pauseLength` と `pauseLengthScale` は受け付けるが無視される。
- `--use_gpu` で GPU モード（Windows は DirectML）。内蔵 GPU だけの PC は CPU のほうが速いことが多い。
- 1人が普通の PC で使う前提の作りで、大量の同時要求向けではない。
- エンジン自体には流しながら合成する機能はない（ストリーミングは Aivis Cloud API の機能）。
- **T1（解決、2026-12-29）：** `speedScale` は効く。1.5 倍でも聞き取れる（話者 morioki/ノーマルの 10 文を Shin さんが確認）。
- **T2（解決、2026-12-29）：** `prePhonemeLength` / `postPhonemeLength` は効く（既定 0.1）。ただし 0 にしても、頭に約 0.18 秒、終わりに約 0.21 秒の無音が元から入っている。
- **T3（解決、2026-12-29）：** 20〜40 字の1文の合成は、1.25 倍のとき CPU モード 0.51 秒、GPU モード 0.33 秒。
- 同じ文でも、合成するたびに長さが少し変わる（5 回で 3.75〜3.83 秒）。
- Shin さんの読み間違い比較（2026-12-20）では、AivisSpeech は誤読が少なかった。

**要確認**

| # | 何を | どう確かめるか | 段階 |
|---|---|---|---|
| T4 | 日本語の字数あたりの読み上げ時間（`ja_chars_per_sec` を決めるため）。解決（2026-12-30）：実際のセッションで 6.4〜6.7 字／秒、設定は 6.5。段階0の 5.95 字／秒は、前後の無音を切る前の値 | 50 文を 1.0 倍で作り、字数と秒数から求める | 4 |

## 5. 予備のエンジン

| 種類 | 名前 | つなぎ方 | 用途 |
|---|---|---|---|
| TTS | VOICEVOX ENGINE | VOICEVOX 互換（:50021）。AivisSpeech と同じコード | 声の好みで |
| LLM | LM Studio、Muse Inference | OpenAI 互換の `/v1/chat/completions` | Ollama より速い場合の比較用 |
| ASR | SimulStreaming | 段階5で必要なら | 遅れを詰めたいとき |
| ASR | mlx-whisper | `[asr] engine = "auto"` で Mac なら使う | Mac で GPU を使うため |

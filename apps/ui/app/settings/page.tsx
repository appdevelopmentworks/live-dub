"use client";

import { useCallback, useEffect, useState } from "react";
import {
  type EngineState, type Models, type Settings, type SettingsView, type Trial,
  fetchDevices, fetchModels, fetchSettings, pickFolder, previewVoice, reason, saveSettings, setHotkey, showSample, tryModel, watchEngine, watchSample,
} from "../../lib/engine";
import { AsrModelPicker } from "../asr-models";
import { GlossaryPanel } from "../glossary-panel";
import { CheckField, HotkeyField, NumberField } from "../setting-fields";
import { TopBar } from "../top-bar";
import { Slider, VoicePicker, percent, times } from "../voice-controls";

const SECTIONS = [
  ["llm", "翻訳モデル"], ["tts", "読み上げ"], ["asr", "文字起こし"], ["pacing", "遅れの制御"], ["overlay", "字幕の小窓"], ["duck", "元の音"],
  ["hotkeys", "ショートカット"], ["glossary", "用語集"], ["voice", "読み上げの音声"], ["export-dir", "書き出し先"], ["services", "起動"],
] as const;

export default function SettingsPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [models, setModels] = useState<Models | null>(null);
  const [trial, setTrial] = useState<Trial | null>(null);
  const [trying, setTrying] = useState(false);
  const [devices, setDevices] = useState<string[]>([]);
  const [reading, setReading] = useState(false);
  const [sample, setSample] = useState(false);
  const [failure, setFailure] = useState("");
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => watchEngine(setEngine), []);
  useEffect(() => {
    const stop = watchSample(setSample); // 小窓の側で閉じられることもある
    return () => {
      stop();
      void showSample(false);
    };
  }, []);
  const load = useCallback(async () => {
    if (port === null) return;
    setFailure("");
    try {
      setSettings(await fetchSettings(port));
      setDevices((await fetchDevices(port)).devices);
      setModels(await fetchModels(port));
    } catch (e) {
      setFailure(reason(e));
    }
  }, [port]);
  useEffect(() => void load(), [load]);

  const save = async (values: Partial<Settings>): Promise<boolean> => {
    if (port === null) return false;
    setFailure("");
    try {
      setSettings(await saveSettings(port, values));
      if ("llm.model" in values) setTrial(null);
      return true;
    } catch (e) {
      setFailure(reason(e));
      return false;
    }
  };
  const saveHotkey = async (keys: string): Promise<boolean> => {
    setFailure("");
    try {
      await setHotkey(keys); // 使えないキーなら、ここで断られる
    } catch (e) {
      setFailure(reason(e));
      return false;
    }
    if (await save({ "hotkeys.pause_speak": keys })) return true;
    if (settings) await setHotkey(settings["hotkeys.pause_speak"]).catch(() => {});
    return false;
  };
  const read = async (fastest: boolean) => {
    if (port === null) return;
    setReading(true);
    setFailure("");
    try {
      await previewVoice(port, fastest);
    } catch (e) {
      setFailure(reason(e));
    } finally {
      setReading(false);
    }
  };
  const attempt = async () => {
    if (port === null) return;
    setTrying(true);
    setTrial(null);
    setFailure("");
    try {
      setTrial(await tryModel(port));
    } catch (e) {
      setFailure(reason(e));
    } finally {
      setTrying(false);
    }
  };

  const folder = settings ? settings["export.dir"] || settings.downloads_dir : "";
  const changeFolder = async () => {
    try {
      const chosen = await pickFolder(folder);
      if (chosen !== null) await save({ "export.dir": chosen });
    } catch (e) {
      setFailure(reason(e));
    }
  };

  const number = (key: keyof SettingsView["ranges"]) => ({
    value: settings![key], range: settings!.ranges[key], onSave: (v: number) => save({ [key]: v }),
  });
  const current = settings?.["llm.model"] ?? "";
  const installed = models?.models.some((m) => m.name === current) ?? false;
  return (
    <><TopBar here="/settings" /><main className="settings">
      <h1>設定</h1>
      <nav className="index" aria-label="設定の目次">
        {SECTIONS.map(([id, name]) => <a key={id} href={`#${id}`}>{name}</a>)}
      </nav>
      <div className="body">
      {engine.status === "starting" && <p className="message" role="status">engine を起動しています…</p>}
      {engine.status === "stopped" && <p className="message fail" role="alert">{engine.message}</p>}
      {failure && <p className="message fail" role="alert">{failure}</p>}

      <section>
        <h2 id="llm">翻訳モデル</h2>
        <p className="detail">Ollama に入っているモデルから選びます。変えると、次に「開始」を押したときから使います。GPU のメモリに入りきらない大きさのモデルは、とても遅くなります。</p>
        {models?.models.length === 0 && (
          <p className="message">使えるモデルがまだありません。PowerShell で <code>ollama pull {current}</code> を実行すると入ります。終わったら「一覧を読み直す」を押してください。</p>
        )}
        <div className="row">
          <select aria-label="翻訳モデル" value={current} disabled={!models || trying}
            onChange={(e) => void save({ "llm.model": e.target.value })}>
            {current && !installed && <option value={current} disabled>{current}{models && "（入っていません）"}</option>}
            {models?.models.map((m) => <option key={m.name} value={m.name}>{m.name}（{m.size_gb} GB）</option>)}
          </select>
          <button type="button" className="primary" disabled={!installed || trying} onClick={() => void attempt()}>
            {trying ? "訳しています…" : "試しに訳す"}
          </button>
          <button type="button" disabled={port === null || trying} onClick={() => void load()}>一覧を読み直す</button>
        </div>
        {trying && <p className="message" role="status">モデルを読み込んで、3つの文を訳しています。はじめは1分以上かかることがあります</p>}
        {trial && (
          <ul className="trial" aria-label={`${trial.model} の訳`}>
            {trial.results.map((r) => (
              <li key={r.en}>
                <span className={r.error ? "status fail" : "status"}>{r.sec.toFixed(1)} 秒</span>
                <div>
                  <p lang="en" className="detail">{r.en}</p>
                  <p className={r.error ? "status fail" : ""}>{r.error || r.ja}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
        {settings && <>
          <div className="field">
            <label htmlFor="llm-style">文体</label>
            <span className="value">
              <select id="llm-style" value={settings["llm.style"]} onChange={(e) => void save({ "llm.style": e.target.value as Settings["llm.style"] })}>
                <option value="desu_masu">です・ます</option>
                <option value="da_dearu">だ・である</option>
              </select>
            </span>
            <p className="detail">訳の語尾です。次の「開始」から効きます。</p>
          </div>
          <NumberField label="文脈に入れる文の数" unit="文" step={1} {...number("llm.context_pairs")}>
            直前の文と訳を、参考として翻訳に渡す数です。増やすと「それ」などの訳が合いやすくなりますが、翻訳に時間がかかることがあります
          </NumberField>
        </>}
      </section>

      {settings && <>
        <section>
          <h2 id="tts">読み上げ</h2>
          <p className="detail">声と速さは、動いている間に変えても、次に合成する文から変わります。はじめて使う声は読み込みに時間がかかるので、最初の1文が3秒ほど遅れます。</p>
          <div className="field">
            <span>声</span>
            <span className="value"><VoicePicker port={port} disabled={reading} onFailure={setFailure} /></span>
          </div>
          <div className="tuning">
            <Slider label="基本の速さ" show={times} value={settings["tts.base_speed"]} range={settings.ranges["tts.base_speed"]}
              onCommit={(v) => save({ "tts.base_speed": v })} />
            <Slider label="最大の速さ" show={times} value={settings["tts.max_speed"]} range={settings.ranges["tts.max_speed"]}
              onCommit={(v) => save({ "tts.max_speed": v })} />
          </div>
          <p className="detail">遅れてくると、基本の速さから最大の速さまで自動で上げて追いつきます。最大を下げると聞き取りやすくなりますが、要約や省略が増えます（初期値 {settings.ranges["tts.base_speed"].initial} 倍、{settings.ranges["tts.max_speed"].initial} 倍）。</p>
          <div className="field">
            <label htmlFor="tts-device">音の出力先</label>
            <span className="value">
              <select id="tts-device" value={settings["tts.output_device"]} disabled={reading} onChange={(e) => void save({ "tts.output_device": e.target.value })}>
                <option value="">Windows の既定の出力</option>
                {settings["tts.output_device"] && !devices.includes(settings["tts.output_device"]) && (
                  <option value={settings["tts.output_device"]} disabled>{settings["tts.output_device"]}（見つかりません）</option>
                )}
                {[...new Set(devices)].map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </span>
            <p className="detail">次の「開始」から効きます。LiveDub を開いた後につないだ機器は、開き直すと出ます。</p>
          </div>
          <div className="row">
            <button type="button" className="primary" disabled={reading} onClick={() => void read(false)}>{reading ? "読んでいます…" : "試しに読む"}</button>
            <button type="button" disabled={reading} onClick={() => void read(true)}>最大の速さで読む</button>
          </div>
        </section>

        <section>
          <h2 id="asr">文字起こし</h2>
          <p className="detail">次の「開始」から効きます。</p>
          {port !== null && <AsrModelPicker port={port} current={settings["asr.model"]} onChoose={(name) => save({ "asr.model": name })} />}
          <NumberField label="区切りにする無音の長さ" unit="秒" step={0.05} scale={1000} {...number("vad.silence_end_ms")}>
            短くすると遅れは減りますが、文の途中で切れやすくなります
          </NumberField>
          <NumberField label="いちばん長い区切り" unit="秒" step={0.5} {...number("vad.max_segment_sec")}>
            間を空けずに話し続けるとき、この長さで切ります。短くすると遅れは減りますが、文の途中で切れやすくなります
          </NumberField>
          <CheckField label="話している途中の字幕を出す" checked={settings["asr.partial_enabled"]} onSave={(v) => save({ "asr.partial_enabled": v })} />
        </section>

        <section>
          <h2 id="pacing">遅れの制御</h2>
          <p className="detail">次の「開始」から効きます。</p>
          <NumberField label="要約に切り替える遅れ" unit="秒" step={0.5} {...number("pacing.summary_lag_sec")}>
            遅れがこれを超えそうになると、要点だけの短い訳にします。小さくすると追いつきやすくなりますが、細部が落ちます
          </NumberField>
          <CheckField label="追いつけないときは、古い文の読み上げを飛ばす" checked={settings["pacing.skip_enabled"]} onSave={(v) => save({ "pacing.skip_enabled": v })}>
            オフにすると全部の文を読みますが、遅れが増え続けることがあります。飛ばした文も字幕には残ります。
          </CheckField>
          {settings["pacing.skip_enabled"] && (
            <NumberField label="飛ばし始める遅れ" unit="秒" step={1} {...number("pacing.max_lag_sec")}>
              小さくすると遅れは短く収まりますが、読まれない文が増えます
            </NumberField>
          )}
        </section>

        <section>
          <h2 id="overlay">字幕の小窓</h2>
          <p className="detail">いま読んでいる文を、ほかのアプリの上に出します。つかんで動かし、端を引くと大きさが変わります。入りきらない長い文は、字を小さくして収めます。</p>
          <CheckField label="動いている間、字幕の小窓を出す" checked={settings["overlay.enabled"]} onSave={(v) => save({ "overlay.enabled": v })} />
          <CheckField label="いつもほかの窓の手前に出す" checked={settings["overlay.always_on_top"]} onSave={(v) => save({ "overlay.always_on_top": v })} />
          <CheckField label="英語も出す" checked={settings["overlay.show_en"]} onSave={(v) => save({ "overlay.show_en": v })} />
          <NumberField label="日本語の文字の大きさ" unit="px" step={2} {...number("overlay.font_ja_px")}>窓に入りきらない文は、これより小さく出ます。大きくするときは、窓も広げてください</NumberField>
          <NumberField label="英語の文字の大きさ" unit="px" step={1} {...number("overlay.font_en_px")}>「英語も出す」がオンのときに使います</NumberField>
          <div className="tuning">
            <Slider label="背景の濃さ" show={percent} value={settings["overlay.opacity"]} range={settings.ranges["overlay.opacity"]}
              onCommit={(v) => save({ "overlay.opacity": v })} />
          </div>
          <div className="row">
            <button type="button" aria-pressed={sample} onClick={() => void showSample(!sample)}>{sample ? "見本をしまう" : "見本を出す"}</button>
          </div>
        </section>

        <section>
          <h2 id="duck">元の音</h2>
          <NumberField label="戻すまでの時間" unit="秒" step={0.1} scale={1000} {...number("duck.release_ms")}>
            読み終わってから、下げた音を元に戻し始めるまでの時間です。短くすると英語が早く戻りますが、文と文の間で音量が上下しやすくなります。次の「開始」から効きます
          </NumberField>
        </section>

        <section>
          <h2 id="hotkeys">ショートカット</h2>
          <HotkeyField label="読み上げの一時停止と再開" value={settings["hotkeys.pause_speak"]} onSave={saveHotkey} />
        </section>
      </>}

      {port !== null && <GlossaryPanel port={port} />}

      <section>
        <h2 id="voice">読み上げの音声</h2>
        <label className="check">
          <input type="checkbox" checked={settings?.["voice.save"] ?? false} disabled={!settings}
            onChange={(e) => void save({ "voice.save": e.target.checked })} />
          <span>読み上げの音声を保存する</span>
        </label>
        <p className="detail">次に「開始」を押したときから、読み上げた文を1つずつ WAV で保存します。停止すると、読み上げた時刻どおりに並べて1本の WAV に書き出せます。</p>
      </section>

      <section>
        <h2 id="export-dir">書き出し先</h2>
        <p className="detail">1本の WAV、字幕、用語集の CSV を、このフォルダーに作ります。</p>
        <div className="row">
          <p className="path" aria-labelledby="export-dir">{folder}</p>
          <button type="button" disabled={!settings} onClick={() => void changeFolder()}>変更…</button>
          {settings?.["export.dir"] && (
            <button type="button" onClick={() => void save({ "export.dir": "" })}>ダウンロードフォルダーに戻す</button>
          )}
        </div>
      </section>

      <section>
        <h2 id="services">起動</h2>
        <label className="check">
          <input type="checkbox" checked={settings?.["services.auto_start"] ?? false} disabled={!settings}
            onChange={(e) => void save({ "services.auto_start": e.target.checked })} />
          <span>LiveDub を開いたとき、Ollama と AivisSpeech が動いていなければ起動する</span>
        </label>
      </section>
      </div>
    </main></>
  );
}

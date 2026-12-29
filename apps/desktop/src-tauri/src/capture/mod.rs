//! 音を取り込んで engine の `/ws/audio` へ送る（docs/architecture.md §4.1）。
//!
//! OS ごとの録音は `record` という同じ形の関数にする（いまは Windows だけ。Mac は段階6）。

mod resample;
#[cfg(windows)]
mod win_process;

use std::net::TcpStream;
use std::sync::mpsc;
use std::time::Duration;

use resample::Resampler;
use serde::Deserialize;
use tauri::State;
use tungstenite::{Message, WebSocket};

use crate::duck::{Duck, Track};
use crate::sidecar::Sidecar;

#[cfg(windows)]
pub use win_process::now_us;
#[cfg(windows)]
use win_process::record;

const CLOCK_TRIES: usize = 3;

#[derive(Clone, Copy, Debug)]
pub enum Target {
    /// このプロセスと、その子孫の音だけ
    Include(u32),
    /// このプロセスと、その子孫以外の全部
    Exclude(u32),
}

/// 録音が終わった理由
#[derive(Debug, PartialEq)]
pub enum End {
    Stopped,
    AppClosed,
}

#[cfg(not(windows))]
pub fn now_us() -> u64 {
    0
}

#[cfg(not(windows))]
fn record(_: Target, _: Duration, _: &mut dyn FnMut(Audio) -> bool) -> Result<End, String> {
    Err("この OS の録音にはまだ対応していません".into())
}

/// 48kHz・ステレオ・左右交互の音。time_us は、最初のサンプルを録った時刻（now_us と同じ時計）。
/// 録音を始められたことを知らせるため、最初に空の音を1つ渡す。
pub struct Audio<'a> {
    pub time_us: u64,
    pub stereo: &'a [f32],
}

/// 16kHz・モノラルの決まった長さに切りそろえる。
struct Framer {
    resampler: Resampler,
    samples: Vec<f32>,
    size: usize,
}

impl Framer {
    fn new(size: usize) -> Self {
        Self { resampler: Resampler::new(), samples: Vec::new(), size }
    }

    fn push(&mut self, audio: &Audio, mut send: impl FnMut(u64, &mut [f32])) {
        // 前の残りがあるので、先頭のサンプルはその分だけ前に録ったもの
        let mut time = audio.time_us.saturating_sub(self.samples.len() as u64 * 1_000_000 / 16_000);
        self.resampler.push(audio.stereo, &mut self.samples);
        let whole = self.samples.len() / self.size * self.size;
        for frame in self.samples[..whole].chunks_exact_mut(self.size) {
            send(time, frame);
            time += self.size as u64 * 1_000_000 / 16_000;
        }
        self.samples.drain(..whole);
    }
}

/// 録った時刻（engine の時計、マイクロ秒、u64）＋元の音を下げていた倍率（f32。音はもう戻してある）＋音（f32）。すべてリトルエンディアン。
fn encode(time_us: u64, gain: f32, samples: &[f32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(12 + samples.len() * 4);
    out.extend(time_us.to_le_bytes());
    out.extend(gain.to_le_bytes());
    samples.iter().for_each(|s| out.extend(s.to_le_bytes()));
    out
}

/// engine がつないだ直後に送ってくる設定
#[derive(Deserialize)]
struct Hello {
    frame_ms: usize,
    stall_after_sec: f64,
    engine_pid: u32,
}

#[derive(Deserialize)]
struct EngineClock {
    clock_us: u64,
}

pub type Socket = WebSocket<TcpStream>;

pub fn read_json<T: serde::de::DeserializeOwned>(ws: &mut Socket) -> Result<T, String> {
    let text = ws.read().and_then(Message::into_text).map_err(|e| format!("engine から返事がありません: {e}"))?;
    serde_json::from_str(&text).map_err(|e| format!("engine の返事を読めません: {e}"))
}

/// engine の WebSocket につなぐ。最初の返事は 5 秒まで待つ。
pub fn connect(port: u16, path: &str) -> Result<Socket, String> {
    let fail = |e: &dyn std::fmt::Display| format!("engine につながりません: {e}");
    let tcp = TcpStream::connect(("127.0.0.1", port)).map_err(|e| fail(&e))?;
    tcp.set_nodelay(true).map_err(|e| fail(&e))?;
    let limit = Some(Duration::from_secs(5));
    tcp.set_read_timeout(limit).and_then(|()| tcp.set_write_timeout(limit)).map_err(|e| fail(&e))?;
    let (ws, _) = tungstenite::client(format!("ws://127.0.0.1:{port}/ws/{path}"), tcp).map_err(|e| fail(&e))?;
    Ok(ws)
}

/// engine の時計 − こちらの時計（マイクロ秒）。往復がいちばん短かった回を使う。
fn clock_offset(ws: &mut Socket) -> Result<i64, String> {
    let mut best = (u64::MAX, 0);
    for _ in 0..CLOCK_TRIES {
        let sent = now_us();
        ws.send(Message::text(r#"{"type":"clock"}"#)).map_err(|e| format!("engine に音を送れません: {e}"))?;
        let engine: EngineClock = read_json(ws)?;
        let trip = now_us() - sent;
        if trip < best.0 {
            best = (trip, engine.clock_us as i64 - (sent + trip / 2) as i64);
        }
    }
    Ok(best.1)
}

/// 録音できる状態になったら ready に知らせ、engine が切るか、アプリが終わるまで送り続ける。
///
/// app が None なら「LiveDub 以外の全部」を録る。除くのは、読み上げの音を出している engine のプロセスそのもの。
/// LiveDub 本体を指定しても、間に入る uv の中継役の所で親子のつながりが切れ、engine の音が入ってしまう
/// （docs/engines.md C6）。
fn run(app: Option<u32>, port: u16, track: &Track, ready: &mpsc::Sender<Result<(), String>>) -> Result<(), String> {
    let mut ws = connect(port, "audio")?;
    let hello: Hello = read_json(&mut ws)?;
    let target = app.map_or(Target::Exclude(hello.engine_pid), Target::Include);
    let offset = clock_offset(&mut ws)?;
    let mut framer = Framer::new(16 * hello.frame_ms);
    let end = record(target, Duration::from_secs_f64(hello.stall_after_sec), &mut |audio| {
        if audio.stereo.is_empty() {
            let _ = ready.send(Ok(()));
        }
        let mut open = true;
        framer.push(&audio, |time, samples| {
            // engine が停止すると接続が切れ、送れなくなる。それが終わりの合図
            let gain = track.undo(time, samples);
            open = open && ws.send(Message::binary(encode(time.saturating_add_signed(offset), gain, samples))).is_ok();
        });
        open
    });
    let last = match &end {
        Ok(End::Stopped) => return Ok(()),
        Ok(End::AppClosed) => serde_json::json!({"type": "end", "message": "取り込み元のアプリが終わりました"}),
        Err(e) => serde_json::json!({"type": "error", "message": e}),
    };
    let _ = ws.send(Message::text(last.to_string()));
    let _ = ws.close(None);
    end.map(|_| ())
}

/// 取り込みを始める。engine のセッションを始めてから呼ぶ。止めるときは、engine のセッションを止める。
#[tauri::command(async)]
pub fn capture_start(
    sidecar: State<'_, Sidecar>, duck: State<'_, Duck>, mode: &str, pid: Option<u32>,
) -> Result<(), String> {
    let port = sidecar.port().ok_or("engine が動いていません")?;
    let app = match (mode, pid) {
        ("process_include", Some(pid)) => Some(pid),
        ("process_exclude", _) => None,
        _ => return Err("取り込み元が選ばれていません".into()),
    };
    if let Err(e) = duck.follow(port, app) {
        eprintln!("元の音を下げられません: {e}"); // 吹き替えはできるので、続ける
    }
    let track = duck.track.clone();
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        if let Err(e) = run(app, port, &track, &tx) {
            eprintln!("取り込みが止まりました: {e}");
            let _ = tx.send(Err(e));
        }
    });
    rx.recv().unwrap_or_else(|_| Err("取り込みを始められませんでした".into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frames_keep_their_time() {
        let mut framer = Framer::new(320);
        let mut got = Vec::new();
        // 10ms（480 フレーム）ずつ。1つ目の途中から録り始めたように、半端な 7ms を先に入れる
        framer.push(&Audio { time_us: 1_000_000, stereo: &[0.5; 336 * 2] }, |t, s| got.push((t, s.len())));
        for i in 0..5 {
            let audio = Audio { time_us: 1_007_000 + i * 10_000, stereo: &[0.5; 480 * 2] };
            framer.push(&audio, |t, s| got.push((t, s.len())));
        }
        assert_eq!(got, [(1_000_000, 320), (1_020_000, 320)]);
    }

    #[test]
    fn message_layout_matches_engine() {
        let m = encode(0x0102, 0.5, &[1.0, -1.0]);
        assert_eq!(m[..8], [2, 1, 0, 0, 0, 0, 0, 0]);
        assert_eq!(m[8..], [0, 0, 0, 0x3f, 0, 0, 0x80, 0x3f, 0, 0, 0x80, 0xbf]);
    }
}

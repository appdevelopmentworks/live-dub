//! 読み上げている間だけ元の音を小さくし、どう終わっても必ず元に戻す（docs/pipeline.md §7）。
//!
//! 音量を変えるのは1本のスレッドだけ。元の音量は、変える前にファイルへ控え、戻せたら消す。Windows は
//! アプリごとの音量を覚えているので、戻さないとアプリを開き直しても小さいままになる。

use std::collections::{BTreeMap, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

use serde::Deserialize;
use tauri::State;

use crate::capture::{self, Target, now_us};

/// 音量を少しずつ変える間隔
const TICK: Duration = Duration::from_millis(10);
/// 下げる相手や、戻しそびれた相手を探し直す間隔
const LOOK_AGAIN: Duration = Duration::from_secs(2);
/// 自分が入れた音量とこれより違えば、本人がミキサーで変えたとみなす
const SAME: f32 = 0.01;
/// 倍率の記録を残す長さ。録った音が届くのは、長くても1秒後
const TRACK_US: u64 = 2_000_000;

/// engine が /ws/control につないだ直後に送ってくる設定（[duck]）
#[derive(Clone, Debug, Deserialize)]
struct Settings {
    enabled: bool,
    level: f32,
    fade_ms: u64,
    release_ms: u64,
    compensate: bool,
    compensate_delay_ms: u64,
    engine_pid: u32,
}

// ---- 下げた倍率の記録

/// いつ何倍に下げていたか。録った音を、文字起こしの前に元の大きさへ戻すために使う。
#[derive(Default)]
pub struct Track(Mutex<VecDeque<(u64, f32)>>);

impl Track {
    fn push(&self, time_us: u64, gain: f32) {
        let mut steps = self.0.lock().unwrap();
        steps.push_back((time_us, gain));
        while steps.get(1).is_some_and(|(t, _)| t + TRACK_US < time_us) {
            steps.pop_front();
        }
    }

    /// 16kHz の音を元の大きさに戻し、先頭の倍率を返す。消していた（0 倍の）所は戻せない。
    pub fn undo(&self, time_us: u64, samples: &mut [f32]) -> f32 {
        let steps = self.0.lock().unwrap();
        let at = |t: u64| steps.iter().rev().find(|(from, _)| *from <= t).map_or(1.0, |(_, gain)| *gain);
        for (ms, part) in samples.chunks_mut(16).enumerate() {
            let gain = at(time_us + ms as u64 * 1000);
            if gain > 0.0 && gain < 1.0 {
                part.iter_mut().for_each(|s| *s /= gain);
            }
        }
        at(time_us)
    }
}

// ---- 元の音量の控え

/// 相手（出力先とアプリの場所）ごとの元の音量。空になったらファイルを消す。
struct Ledger {
    path: PathBuf,
    originals: BTreeMap<String, f32>,
}

impl Ledger {
    fn load(path: &Path) -> Self {
        let originals = std::fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
        Self { path: path.into(), originals }
    }

    fn remember(&mut self, id: &str, volume: f32) -> std::io::Result<()> {
        if self.originals.insert(id.into(), volume) == Some(volume) {
            return Ok(());
        }
        self.save()
    }

    fn forget(&mut self, id: &str) {
        if self.originals.remove(id).is_some()
            && let Err(e) = self.save()
        {
            eprintln!("元の音量の控えを直せません: {e}");
        }
    }

    /// 書いている途中で落ちても前の控えが残るよう、別の名前で書いてから置き換える。
    fn save(&self) -> std::io::Result<()> {
        if self.originals.is_empty() {
            return std::fs::remove_file(&self.path);
        }
        if let Some(dir) = self.path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let new = self.path.with_extension("tmp");
        std::fs::write(&new, serde_json::to_vec(&self.originals)?)?;
        std::fs::rename(new, &self.path)
    }
}

// ---- 音量ミキサー

trait Channel {
    /// (プロセス, Windows が音量を覚えておく単位)
    fn key(&self) -> (u32, &str);
    fn get(&self) -> Result<f32, String>;
    fn set(&self, volume: f32) -> Result<(), String>;
}

trait Mixer {
    type Channel: Channel;
    fn all(&mut self) -> Vec<Self::Channel>;
    /// 取り込んでいる音を出している分だけ
    fn of(&mut self, target: Target) -> Vec<Self::Channel>;
}

#[cfg(windows)]
mod win {
    use std::collections::HashMap;

    use super::{Channel, Mixer, Target};
    use crate::{mixer, sessions};

    impl Channel for mixer::Channel {
        fn key(&self) -> (u32, &str) {
            (self.pid, &self.id)
        }

        fn get(&self) -> Result<f32, String> {
            self.get().map_err(|e| e.to_string())
        }

        fn set(&self, volume: f32) -> Result<(), String> {
            self.set(volume).map_err(|e| e.to_string())
        }
    }

    /// プロセスの親子は調べるのに時間がかかるので、一度調べたら覚えておく
    #[derive(Default)]
    pub struct Windows {
        lines: HashMap<u32, Vec<u32>>,
    }

    impl Mixer for Windows {
        type Channel = mixer::Channel;

        fn all(&mut self) -> Vec<mixer::Channel> {
            mixer::channels().unwrap_or_else(|e| {
                eprintln!("音量ミキサーを読めません: {e}");
                Vec::new()
            })
        }

        fn of(&mut self, target: Target) -> Vec<mixer::Channel> {
            let mut found = self.all();
            let new: Vec<u32> = found.iter().map(|c| c.pid).filter(|pid| !self.lines.contains_key(pid)).collect();
            if !new.is_empty() {
                self.lines.extend(sessions::lines(&new));
            }
            let me = std::process::id();
            found.retain(|c| {
                let line = &self.lines[&c.pid];
                match target {
                    Target::Include(app) => line.contains(&app),
                    // 除くのは engine（読み上げの声）と、LiveDub 本体の子孫
                    Target::Exclude(engine) => !line.contains(&engine) && !line.contains(&me),
                }
            });
            found
        }
    }
}

// ---- 下げる・戻す

enum Msg {
    Begin { session: u64, target: Target, settings: Settings },
    Speaking { session: u64, on: bool },
    End { session: u64 },
    /// 画面のつまみ。セッションの設定より優先する
    User { enabled: bool, level: f32 },
    Quit,
}

struct Held<C> {
    channel: C,
    original: f32,
    /// 最後に入れた音量
    written: f32,
}

struct Session {
    id: u64,
    target: Target,
    settings: Settings,
}

struct Worker<M: Mixer> {
    mixer: M,
    ledger: Ledger,
    track: Arc<Track>,
    held: Vec<Held<M::Channel>>,
    session: Option<Session>,
    user: Option<(bool, f32)>,
    fade_us: u64,
    speaking: bool,
    /// 読み終わっても、この時刻までは下げたままにする（文と文の間で上下しないように）
    keep_until: u64,
    gain: f32,
    /// 変え始めた (時刻, 倍率) と、行き先
    from: (u64, f32),
    goal: f32,
}

impl<M: Mixer> Worker<M> {
    fn new(mixer: M, ledger: Ledger, track: Arc<Track>) -> Self {
        let (held, session, user) = (Vec::new(), None, None);
        Self {
            mixer, ledger, track, held, session, user,
            fade_us: 0, speaking: false, keep_until: 0, gain: 1.0, from: (0, 1.0), goal: 1.0,
        }
    }

    fn handle(&mut self, msg: Msg, now: u64) {
        let current = |id: u64| self.session.as_ref().is_some_and(|s| s.id == id);
        match msg {
            Msg::Begin { session, target, settings } => {
                self.fade_us = settings.fade_ms * 1000;
                self.speaking = false;
                self.keep_until = now;
                self.mixer.of(target); // 親子を先に調べておき、読み始めに遅れないようにする
                self.session = Some(Session { id: session, target, settings });
            }
            Msg::Speaking { session, on } if current(session) => {
                if on {
                    self.look(); // 下げている間に増えた音も下げる
                } else if self.speaking {
                    self.keep_until = now + self.session.as_ref().unwrap().settings.release_ms * 1000;
                }
                self.speaking = on;
            }
            Msg::End { session } if current(session) => {
                self.session = None;
                self.speaking = false;
                self.keep_until = now;
            }
            Msg::User { enabled, level } => self.user = Some((enabled, level.clamp(0.0, 1.0))),
            Msg::Speaking { .. } | Msg::End { .. } | Msg::Quit => {}
        }
    }

    /// 音量を時刻に合わせる。次に呼んでほしいまでの長さを返す（None なら、何か届くまで待ってよい）。
    fn tick(&mut self, now: u64) -> Option<Duration> {
        let low = self.speaking || now < self.keep_until;
        let level = self.session.as_ref().filter(|_| low).map_or(1.0, |s| {
            let (enabled, level) = self.user.unwrap_or((s.settings.enabled, s.settings.level));
            if enabled { level } else { 1.0 }
        });
        if level < 1.0 && self.held.is_empty() {
            self.look();
            if self.held.is_empty() {
                return Some(LOOK_AGAIN); // まだ音を出していない
            }
        }
        if level != self.goal {
            (self.from, self.goal) = ((now, self.gain), level);
        }
        if self.gain != self.goal {
            let (start, from) = self.from;
            let done = if self.fade_us == 0 { 1.0 } else { (now - start) as f32 / self.fade_us as f32 };
            self.gain = if done >= 1.0 { self.goal } else { from + (self.goal - from) * done };
            self.apply(now);
        }
        if self.gain != self.goal {
            return Some(TICK);
        }
        if self.goal == 1.0 {
            self.restore();
            if !self.ledger.originals.is_empty() {
                self.restore_leftover();
            }
            return (!self.ledger.originals.is_empty()).then_some(LOOK_AGAIN);
        }
        (!self.speaking).then(|| Duration::from_micros(self.keep_until.saturating_sub(now)))
    }

    /// 取り込んでいる音のうち、まだ持っていない分を加える。元の音量を控えられなければ、下げない。
    fn look(&mut self) {
        let Some(session) = &self.session else { return };
        for channel in self.mixer.of(session.target) {
            let (_, id) = channel.key();
            if let Some(known) = self.held.iter_mut().find(|h| h.channel.key() == channel.key()) {
                known.channel = channel; // 音を出し直すと、同じ名前の別のものになっていることがある
                continue;
            }
            let Ok(volume) = channel.get() else { continue };
            // 控えが残っていれば、いまの音量は前に下げたままのもの
            let original = self.ledger.originals.get(id).copied().unwrap_or(volume);
            if let Err(e) = self.ledger.remember(id, original) {
                self.ledger.originals.remove(id);
                eprintln!("元の音量を控えられないので、音量を下げません: {e}");
                continue;
            }
            let mut held = Held { channel, original, written: volume };
            if self.gain < 1.0 {
                held.write(self.gain, &mut self.ledger);
            }
            self.held.push(held);
        }
    }

    fn apply(&mut self, now: u64) {
        for held in &mut self.held {
            held.write(self.gain, &mut self.ledger);
        }
        if let Some(s) = self.session.as_ref().filter(|s| s.settings.compensate) {
            self.track.push(now + s.settings.compensate_delay_ms * 1000, self.gain);
        } else {
            self.track.push(now, 1.0);
        }
    }

    /// 全部を元の音量に戻す。戻せなかった分は控えに残し、あとで探し直す。
    fn restore(&mut self) {
        let mut failed = Vec::new();
        let held = std::mem::take(&mut self.held);
        for mut h in held.into_iter() {
            let id = h.channel.key().1.to_string();
            if h.write(1.0, &mut self.ledger) {
                if !failed.contains(&id) {
                    self.ledger.forget(&id);
                }
            } else {
                let _ = self.ledger.remember(&id, h.original);
                failed.push(id);
            }
        }
        self.gain = 1.0;
        self.goal = 1.0;
    }

    /// 前に落ちたときなどに下げたままになったものを戻す。まだ起動していないアプリの分は控えに残す。
    fn restore_leftover(&mut self) {
        for channel in self.mixer.all() {
            let (_, id) = channel.key();
            let Some(original) = self.ledger.originals.get(id).copied() else { continue };
            // 本人がもっと大きくしていたら、そのままにする
            if channel.get().is_ok_and(|v| v >= original - SAME) || channel.set(original).is_ok() {
                self.ledger.forget(id);
            }
        }
    }

    fn run(mut self, inbox: &Receiver<Msg>) {
        let mut wait = self.tick(now_us());
        loop {
            let msg = match wait {
                Some(limit) => inbox.recv_timeout(limit),
                None => inbox.recv().map_err(|_| RecvTimeoutError::Disconnected),
            };
            match msg {
                Ok(Msg::Quit) | Err(RecvTimeoutError::Disconnected) => return, // drop で戻す
                Ok(msg) => self.handle(msg, now_us()),
                Err(RecvTimeoutError::Timeout) => {}
            }
            wait = self.tick(now_us());
        }
    }
}

/// 終わるときも、途中で panic したときも戻す。
impl<M: Mixer> Drop for Worker<M> {
    fn drop(&mut self) {
        self.restore();
    }
}

impl<C: Channel> Held<C> {
    /// 元の音量の gain 倍にする。本人がミキサーで変えていたら、それを新しい元の音量とする。
    fn write(&mut self, gain: f32, ledger: &mut Ledger) -> bool {
        if let Ok(now) = self.channel.get()
            && (now - self.written).abs() > SAME
        {
            self.original = now;
            let _ = ledger.remember(self.channel.key().1, now);
        }
        let volume = self.original * gain;
        let ok = self.channel.set(volume).is_ok();
        if ok {
            self.written = volume;
        }
        ok
    }
}

// ---- アプリの他の部分との口

pub struct Duck {
    tx: Mutex<Sender<Msg>>,
    thread: Mutex<Option<JoinHandle<()>>>,
    sessions: AtomicU64,
    pub track: Arc<Track>,
}

impl Duck {
    /// 前に下げたまま落ちていれば、ここで戻し始める。
    pub fn start(path: PathBuf) -> Self {
        let (tx, rx) = mpsc::channel();
        let track = Arc::<Track>::default();
        let shared = track.clone();
        #[cfg(windows)]
        let thread = Some(std::thread::spawn(move || {
            if let Err(e) = windows_core::init_mta() {
                return eprintln!("音量を変える準備ができません: {e}");
            }
            Worker::new(win::Windows::default(), Ledger::load(&path), shared).run(&rx);
        }));
        #[cfg(not(windows))]
        let thread = {
            let _ = (path, rx, shared); // 段階6で作る
            None
        };
        Self { tx: Mutex::new(tx), thread: Mutex::new(thread), sessions: AtomicU64::new(0), track }
    }

    fn sender(&self) -> Sender<Msg> {
        self.tx.lock().unwrap().clone()
    }

    /// engine から読み上げの合図を受け取り始める。engine のセッションが終わるか、engine が落ちると切れ、元に戻る。
    pub fn follow(&self, port: u16, app: Option<u32>) -> Result<(), String> {
        let mut ws = capture::connect(port, "control")?;
        let settings: Settings = capture::read_json(&mut ws)?;
        ws.get_ref().set_read_timeout(None).map_err(|e| e.to_string())?; // 次の合図までいつまでも待つ
        let target = app.map_or(Target::Exclude(settings.engine_pid), Target::Include);
        let session = self.sessions.fetch_add(1, Ordering::Relaxed);
        let tx = self.sender();
        let _ = tx.send(Msg::Begin { session, target, settings });
        std::thread::spawn(move || {
            while let Ok(cue) = capture::read_json::<Cue>(&mut ws) {
                let _ = tx.send(Msg::Speaking { session, on: matches!(cue, Cue::TtsStart) });
            }
            let _ = tx.send(Msg::End { session });
        });
        Ok(())
    }

    /// 元の音量に戻してから返る。
    pub fn close(&self) {
        let _ = self.sender().send(Msg::Quit);
        let thread = self.thread.lock().unwrap().take(); // 待つ間、鍵を持ち続けない
        if let Some(thread) = thread {
            let _ = thread.join();
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum Cue {
    TtsStart,
    TtsEnd,
}

/// 画面の「元の音」のつまみ
#[tauri::command]
pub fn duck_set(duck: State<'_, Duck>, enabled: bool, level: f32) {
    let _ = duck.sender().send(Msg::User { enabled, level });
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;
    use std::rc::Rc;

    use super::*;

    /// 並んでいる (プロセス, 名前, 音量)
    type Table = Rc<RefCell<Vec<(u32, &'static str, f32)>>>;

    struct FakeChannel(u32, &'static str, Table);

    impl Channel for FakeChannel {
        fn key(&self) -> (u32, &str) {
            (self.0, self.1)
        }

        fn get(&self) -> Result<f32, String> {
            self.2.borrow().iter().find(|r| r.0 == self.0).map(|r| r.2).ok_or("ない".into())
        }

        fn set(&self, volume: f32) -> Result<(), String> {
            self.2.borrow_mut().iter_mut().find(|r| r.0 == self.0).map(|r| r.2 = volume).ok_or("ない".into())
        }
    }

    struct FakeMixer(Table);

    impl Mixer for FakeMixer {
        type Channel = FakeChannel;

        fn all(&mut self) -> Vec<FakeChannel> {
            self.0.borrow().iter().map(|r| FakeChannel(r.0, r.1, self.0.clone())).collect()
        }

        fn of(&mut self, target: Target) -> Vec<FakeChannel> {
            let Target::Include(app) = target else { return self.all() };
            self.all().into_iter().filter(|c| c.0 / 10 == app).collect() // 11、12… は 1 のアプリの子
        }
    }

    struct World {
        table: Table,
        path: PathBuf,
        now: u64,
        worker: Worker<FakeMixer>,
    }

    fn table(rows: &[(u32, &'static str, f32)]) -> Table {
        Rc::new(RefCell::new(rows.to_vec()))
    }

    fn worker(table: &Table, path: &Path) -> Worker<FakeMixer> {
        Worker::new(FakeMixer(table.clone()), Ledger::load(path), Arc::default())
    }

    fn temp(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!("livedub_duck_{}_{name}/duck_state.json", std::process::id()));
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
        path
    }

    impl World {
        fn new(name: &str, rows: &[(u32, &'static str, f32)]) -> Self {
            let (table, path) = (table(rows), temp(name));
            let worker = worker(&table, &path);
            let mut world = Self { table, path, now: 1_000_000, worker };
            let settings = Settings {
                enabled: true, level: 0.3, fade_ms: 150, release_ms: 600, compensate: true, compensate_delay_ms: 30, engine_pid: 9,
            };
            world.send(Msg::Begin { session: 0, target: Target::Include(1), settings });
            world
        }

        fn send(&mut self, msg: Msg) {
            self.worker.handle(msg, self.now);
            self.worker.tick(self.now);
        }

        fn speak(&mut self, on: bool) {
            self.send(Msg::Speaking { session: 0, on });
        }

        fn pass(&mut self, ms: u64) {
            for _ in 0..ms / 10 {
                self.now += 10_000;
                self.worker.tick(self.now);
            }
        }

        fn volumes(&self) -> Vec<f32> {
            self.table.borrow().iter().map(|r| (r.2 * 1000.0).round() / 1000.0).collect()
        }

        fn saved(&self) -> Option<BTreeMap<String, f32>> {
            std::fs::read(&self.path).ok().map(|b| serde_json::from_slice(&b).unwrap())
        }
    }

    #[test]
    fn lowers_while_speaking_and_brings_back_after_a_pause() {
        let mut w = World::new("basic", &[(11, "chrome", 0.8), (20, "other", 0.5)]);
        assert_eq!(w.volumes(), [0.8, 0.5]);
        w.speak(true);
        assert_eq!(w.saved().unwrap(), BTreeMap::from([("chrome".into(), 0.8)])); // 下げる前に控える
        w.pass(70);
        assert!(w.volumes()[0] < 0.6 && w.volumes()[0] > 0.24); // 少しずつ
        w.pass(100);
        assert_eq!(w.volumes(), [0.24, 0.5]); // 取り込んでいないアプリには触らない
        w.speak(false);
        w.pass(500);
        w.speak(true); // 次の文がすぐ来たら、上下させない
        assert_eq!(w.volumes()[0], 0.24);
        w.speak(false);
        w.pass(590);
        assert_eq!(w.volumes()[0], 0.24);
        w.pass(200);
        assert_eq!(w.volumes(), [0.8, 0.5]);
        assert_eq!(w.saved(), None);
    }

    #[test]
    fn comes_back_when_the_engine_or_the_app_goes_away() {
        let mut w = World::new("end", &[(11, "chrome", 1.0)]);
        w.speak(true);
        w.pass(200);
        w.send(Msg::End { session: 0 }); // engine が落ちても、止めても、接続が切れてこれが届く
        w.pass(170);
        assert_eq!((w.volumes(), w.saved()), (vec![1.0], None));

        let mut w = World::new("drop", &[(11, "chrome", 1.0)]);
        w.speak(true);
        w.pass(200);
        let (table, path) = (w.table.clone(), w.path.clone());
        drop(w); // LiveDub を終えたとき、または panic したとき
        assert_eq!(table.borrow()[0].2, 1.0);
        assert!(!path.exists());
    }

    #[test]
    fn a_killed_livedub_is_repaired_on_the_next_start_even_if_the_app_opens_later() {
        let mut w = World::new("killed", &[(11, "chrome", 0.8), (12, "vlc", 0.6)]);
        w.speak(true);
        w.pass(200);
        let path = w.path.clone();
        std::mem::forget(w); // 後始末なしで消える

        let table = table(&[(31, "chrome", 0.24)]); // chrome だけ開き直されている
        let mut next = worker(&table, &path);
        assert_eq!(next.tick(5_000_000), Some(LOOK_AGAIN));
        assert_eq!(table.borrow()[0].2, 0.8);
        table.borrow_mut().push((41, "vlc", 0.18));
        assert_eq!(next.tick(7_000_000), None);
        assert_eq!(table.borrow()[1].2, 0.6);
        assert!(!path.exists());
    }

    #[test]
    fn a_new_sound_that_starts_already_lowered_returns_to_the_true_volume() {
        // Windows は下げた音量を覚えるので、読み上げ中に開いた同じアプリの音は、初めから小さい
        let mut w = World::new("new", &[(11, "chrome", 0.8)]);
        w.speak(true);
        w.pass(200);
        w.table.borrow_mut().push((12, "chrome", 0.24));
        w.speak(true);
        assert_eq!(w.volumes(), [0.24, 0.24]);
        w.speak(false);
        w.pass(1000);
        assert_eq!(w.volumes(), [0.8, 0.8]);
    }

    #[test]
    fn a_volume_changed_by_hand_is_kept() {
        let mut w = World::new("hand", &[(11, "chrome", 0.8)]);
        w.speak(true);
        w.pass(200);
        w.table.borrow_mut()[0].2 = 0.5;
        w.speak(false);
        w.pass(1000);
        assert_eq!((w.volumes(), w.saved()), (vec![0.5], None));
    }

    #[test]
    fn the_knob_works_while_speaking() {
        let mut w = World::new("knob", &[(11, "chrome", 1.0)]);
        w.speak(true);
        w.pass(200);
        w.send(Msg::User { enabled: true, level: 0.6 });
        w.pass(200);
        assert_eq!(w.volumes(), [0.6]);
        w.send(Msg::User { enabled: false, level: 0.6 });
        w.pass(200);
        assert_eq!((w.volumes(), w.saved()), (vec![1.0], None));
    }

    #[test]
    fn nothing_is_lowered_when_the_original_cannot_be_saved() {
        let mut w = World::new("unwritable", &[(11, "chrome", 0.8)]);
        std::fs::write(w.path.parent().unwrap(), b"").unwrap(); // フォルダを作れない
        w.speak(true);
        w.pass(200);
        assert_eq!(w.volumes(), [0.8]);
        std::fs::remove_file(w.path.parent().unwrap()).unwrap();
    }

    #[test]
    fn recorded_sound_is_brought_back_to_its_original_size() {
        let track = Track::default();
        track.push(1_005_000, 0.5);
        let mut sound = [0.2f32; 320]; // 1.000 秒から 20ms
        sound[80..].fill(0.1); // 下げた後の音
        assert_eq!(track.undo(1_000_000, &mut sound), 1.0);
        assert!(sound.iter().all(|s| (s - 0.2).abs() < 1e-6));
        track.push(1_100_000, 0.0);
        let mut silent = [0.0f32; 16];
        assert_eq!(track.undo(1_200_000, &mut silent), 0.0); // 消した音は戻せない
        assert_eq!(silent, [0.0; 16]);
    }
}

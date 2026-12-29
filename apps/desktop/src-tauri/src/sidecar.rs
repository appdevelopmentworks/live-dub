//! engine（Python）を子プロセスとして起動し、ポートを画面に渡し、終了時に必ず止める。
//!
//! 開発時は `uv run` で起動するので、engine の本体は uv の子（LiveDub の孫）になる。uv だけを
//! 止めると Python が残るため、Windows のジョブオブジェクトに入れて全部まとめて止める。
//! ジョブは LiveDub が強制終了されたときも OS が閉じるので、engine は残らない。

use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

/// apps/ui/lib/engine.ts の EngineState と同じ形
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "status", rename_all = "lowercase")]
pub enum EngineState {
    Starting,
    Ready { port: u16 },
    Stopped { message: String },
}

pub struct Sidecar {
    state: Mutex<EngineState>,
    tree: Mutex<Option<ProcessTree>>,
}

impl Default for Sidecar {
    fn default() -> Self {
        Self { state: Mutex::new(EngineState::Starting), tree: Mutex::new(None) }
    }
}

impl Sidecar {
    pub fn port(&self) -> Option<u16> {
        match *self.state.lock().unwrap() {
            EngineState::Ready { port } => Some(port),
            _ => None,
        }
    }

    pub fn stop(&self) {
        // ProcessTree を捨てると、中のプロセスが全部終わる
        self.tree.lock().unwrap().take();
    }
}

#[tauri::command]
pub fn engine_state(sidecar: State<'_, Sidecar>) -> EngineState {
    sidecar.state.lock().unwrap().clone()
}

fn set_state(app: &AppHandle, state: EngineState) {
    *app.state::<Sidecar>().state.lock().unwrap() = state.clone();
    let _ = app.emit("engine-state", state);
}

/// engine が標準出力の1行目に出す `PORT=12345` を読む。
fn parse_port(line: &str) -> Option<u16> {
    line.trim().strip_prefix("PORT=")?.parse().ok().filter(|p| *p != 0)
}

fn engine_command() -> Command {
    // 開発時だけの起動方法。配布する形（組み込みの実行ファイル）は後の段階で足す
    let engine_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../engine");
    let mut cmd = Command::new("uv");
    cmd.args(["run", "livedub-engine", "--port", "0"])
        .current_dir(engine_dir)
        .env("PYTHONUTF8", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

pub fn start(app: &AppHandle) {
    let (mut child, tree) = match spawn(engine_command()) {
        Ok(started) => started,
        Err(message) => return set_state(app, EngineState::Stopped { message }),
    };
    let stdout = child.stdout.take().expect("標準出力はパイプにしてある");
    *app.state::<Sidecar>().tree.lock().unwrap() = Some(tree);

    let app = app.clone();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(port) = parse_port(&line) {
                set_state(&app, EngineState::Ready { port });
            }
        }
        // 標準出力が閉じた＝engine が終わった
        let code = child.wait().ok().and_then(|s| s.code());
        let code = code.map_or("不明".to_string(), |c| c.to_string());
        let message = format!("engine が止まりました（終了コード {code}）。LiveDub を起動し直してください");
        set_state(&app, EngineState::Stopped { message });
    });
}

fn spawn(mut cmd: Command) -> Result<(Child, ProcessTree), String> {
    let tree = ProcessTree::new()?;
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("engine を起動できません（uv が入っているか確かめてください）: {e}"))?;
    if let Err(e) = tree.add(&child) {
        // まとめて止められないまま動かすと残ってしまうので、ここでやめる
        let _ = child.kill();
        return Err(e);
    }
    Ok((child, tree))
}

/// 捨てると、入れたプロセスとその子孫が全部終わる。
#[cfg(windows)]
struct ProcessTree(win32job::Job);

#[cfg(windows)]
impl ProcessTree {
    fn new() -> Result<Self, String> {
        let mut limits = win32job::ExtendedLimitInfo::new();
        limits.limit_kill_on_job_close();
        win32job::Job::create_with_limit_info(&limits)
            .map(Self)
            .map_err(|e| format!("engine をまとめて止める準備ができません: {e}"))
    }

    /// 起動した直後に呼ぶ（uv が Python を起動する前に入れないと、Python が外れる）。
    fn add(&self, child: &Child) -> Result<(), String> {
        use std::os::windows::io::AsRawHandle;
        self.0
            .assign_process(child.as_raw_handle() as isize)
            .map_err(|e| format!("engine をまとめて止める準備ができません: {e}"))
    }
}

/// Windows 以外は段階6で作る。
#[cfg(not(windows))]
struct ProcessTree;

#[cfg(not(windows))]
impl ProcessTree {
    fn new() -> Result<Self, String> {
        Err("この OS にはまだ対応していません".to_string())
    }

    fn add(&self, _child: &Child) -> Result<(), String> {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn port_line() {
        assert_eq!(parse_port("PORT=54321\r\n"), Some(54321));
        for bad in ["", "PORT=", "PORT=0", "PORT=99999", "port=1", "INFO PORT=1"] {
            assert_eq!(parse_port(bad), None, "{bad}");
        }
    }

    #[test]
    fn state_json_matches_ui() {
        let json = |s| serde_json::to_value(s).unwrap();
        assert_eq!(json(EngineState::Starting), serde_json::json!({"status": "starting"}));
        assert_eq!(json(EngineState::Ready { port: 5 }), serde_json::json!({"status": "ready", "port": 5}));
        assert_eq!(
            json(EngineState::Stopped { message: "x".into() }),
            serde_json::json!({"status": "stopped", "message": "x"})
        );
    }

    /// 孫プロセスの標準出力が閉じる＝孫まで終わった、で確かめる。
    #[cfg(windows)]
    #[test]
    fn dropping_tree_kills_grandchildren() {
        use std::io::Read;
        use std::time::{Duration, Instant};

        let mut cmd = Command::new("cmd");
        cmd.args(["/c", "ping -n 30 127.0.0.1"]).stdout(Stdio::piped());
        let (mut child, tree) = spawn(cmd).unwrap();
        let mut out = child.stdout.take().unwrap();
        out.read_exact(&mut [0u8; 1]).unwrap(); // ping が動き出した
        let start = Instant::now();
        drop(tree);
        out.read_to_end(&mut Vec::new()).unwrap();
        child.wait().unwrap();
        assert!(start.elapsed() < Duration::from_secs(5));
    }
}

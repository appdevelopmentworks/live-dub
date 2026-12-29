//! 音を出しているアプリの一覧。

use serde::Serialize;

/// apps/ui/lib/capture.ts の AudioApp と同じ形
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct AudioApp {
    pub pid: u32,
    pub exe: String,
    pub title: String,
    /// いま音を出しているか（false なら、少し前まで出していた）
    pub active: bool,
}

#[tauri::command(async)]
pub fn audio_apps() -> Result<Vec<AudioApp>, String> {
    // COM の初期化をこの中だけにするため、専用のスレッドで行う
    std::thread::spawn(list).join().map_err(|_| "アプリの一覧を取れませんでした".to_string())?
}

#[cfg(not(windows))]
fn list() -> Result<Vec<AudioApp>, String> {
    Ok(Vec::new())
}

#[cfg(windows)]
use win::list;
#[cfg(windows)]
pub use win::lines;

#[cfg(windows)]
mod win {
    use std::collections::HashMap;

    use sysinfo::{Pid, ProcessesToUpdate, System};
    use wasapi::{DeviceEnumerator, Direction, SessionState};
    use windows::Win32::Foundation::{HWND, LPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GW_OWNER, GetWindow, GetWindowTextW, GetWindowThreadProcessId, IsWindowVisible,
    };

    use super::AudioApp;

    /// 他のアプリに埋め込まれるブラウザの部品。使っているアプリの名前で出す
    const EMBEDDED: &str = "msedgewebview2.exe";

    pub fn list() -> Result<Vec<AudioApp>, String> {
        windows_core::init_mta().map_err(|e| format!("アプリの一覧を取れません: {e}"))?;
        let sessions = sessions().map_err(|e| format!("アプリの一覧を取れません: {e}"))?;
        let mut sys = System::new();
        sys.refresh_processes(ProcessesToUpdate::All, true);
        let titles = window_titles();
        let me = std::process::id();

        let mut apps: Vec<AudioApp> = Vec::new();
        for (pid, active) in sessions {
            let line = ancestors(&sys, pid);
            // 自分の読み上げを拾わないよう、LiveDub とその子孫は出さない
            if line.is_empty() || line.iter().any(|(p, _)| *p == me) {
                continue;
            }
            let (root, exe) = main_process(&line).clone();
            match apps.iter_mut().find(|a| a.pid == root) {
                Some(app) => app.active |= active,
                None => {
                    let title = titles.get(&root).or_else(|| titles.get(&pid)).cloned().unwrap_or_default();
                    apps.push(AudioApp { pid: root, exe, title, active });
                }
            }
        }
        apps.sort_by_key(|a| (!a.active, a.exe.to_lowercase(), a.pid));
        Ok(apps)
    }

    /// ブラウザは子プロセスから音を出すので、同じ名前の一番上の親にまとめる。line は自分から親へ順に並んでいる。
    fn main_process(line: &[(u32, String)]) -> &(u32, String) {
        let host = line.iter().position(|(_, name)| name != EMBEDDED).unwrap_or(0);
        line[host..].iter().take_while(|(_, name)| *name == line[host].1).last().unwrap()
    }

    /// (プロセス, いま鳴っているか)。どの出力先に鳴らしていても拾えるので、全部の出力先を見る。
    fn sessions() -> Result<Vec<(u32, bool)>, wasapi::WasapiError> {
        let mut out = Vec::new();
        for device in &DeviceEnumerator::new()?.get_device_collection(Direction::Render)? {
            let Ok(list) = device.and_then(|d| d.get_iaudiosessionmanager()).and_then(|m| m.get_audiosessionenumerator())
            else {
                continue; // 使えない出力先は飛ばす
            };
            for session in &list {
                let Ok(session) = session else { continue };
                let (Ok(pid), Ok(state)) = (session.get_process_id(), session.get_state()) else { continue };
                if pid != 0 && state != SessionState::Expired {
                    out.push((pid, state == SessionState::Active));
                }
            }
        }
        Ok(out)
    }

    /// それぞれのプロセスの、自分から親へ順に並べた PID。
    pub fn lines(pids: &[u32]) -> Vec<(u32, Vec<u32>)> {
        let mut sys = System::new();
        sys.refresh_processes(ProcessesToUpdate::All, true);
        pids.iter().map(|pid| (*pid, ancestors(&sys, *pid).into_iter().map(|(p, _)| p).collect())).collect()
    }

    /// 自分から親へ順に並べた (PID, 名前)。
    fn ancestors(sys: &System, pid: u32) -> Vec<(u32, String)> {
        let mut out: Vec<(u32, String)> = Vec::new();
        let mut next = Some(Pid::from_u32(pid));
        while let Some(p) = next.and_then(|id| sys.process(id)) {
            let id = p.pid().as_u32();
            if out.iter().any(|(seen, _)| *seen == id) {
                break; // PID の使い回しで輪になることがある
            }
            out.push((id, p.name().to_string_lossy().into_owned()));
            next = p.parent();
        }
        out
    }

    /// プロセスごとの、いちばん手前の窓の題名（他の窓に付いた小さな窓は除く）。
    fn window_titles() -> HashMap<u32, String> {
        unsafe extern "system" fn each(window: HWND, param: LPARAM) -> windows_core::BOOL {
            let titles = unsafe { &mut *(param.0 as *mut HashMap<u32, String>) };
            let mut text = [0u16; 256];
            let n = unsafe { GetWindowTextW(window, &mut text) };
            let owned = unsafe { GetWindow(window, GW_OWNER) }.is_ok_and(|w| !w.is_invalid());
            if n > 0 && !owned && unsafe { IsWindowVisible(window) }.as_bool() {
                let mut pid = 0;
                unsafe { GetWindowThreadProcessId(window, Some(&mut pid)) };
                titles.entry(pid).or_insert_with(|| String::from_utf16_lossy(&text[..n as usize]));
            }
            true.into()
        }
        let mut titles = HashMap::new();
        let _ = unsafe { EnumWindows(Some(each), LPARAM(&raw mut titles as isize)) };
        titles
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn sound_from_child_processes_belongs_to_the_app() {
            let root = |names: &[&str]| {
                let line: Vec<_> = names.iter().enumerate().map(|(i, n)| (i as u32, n.to_string())).collect();
                main_process(&line).clone()
            };
            assert_eq!(root(&["chrome.exe", "chrome.exe", "explorer.exe"]), (1, "chrome.exe".into()));
            assert_eq!(root(&["vlc.exe", "explorer.exe"]), (0, "vlc.exe".into()));
            assert_eq!(root(&["msedgewebview2.exe", "msedgewebview2.exe", "Teams.exe"]), (2, "Teams.exe".into()));
            assert_eq!(root(&["msedgewebview2.exe"]), (0, "msedgewebview2.exe".into()));
        }
    }
}

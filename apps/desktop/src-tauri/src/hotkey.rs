//! ほかのアプリを使っているときも効く、読み上げの一時停止のショートカット。
//!
//! 押されたら engine に直接頼む。画面に頼むと、設定や履歴を開いている間は受け取る相手がいない。

use std::io::{Read, Write};
use std::net::TcpStream;
use std::sync::Mutex;
use std::time::Duration;

use tauri::plugin::TauriPlugin;
use tauri::{AppHandle, Manager, State, Wry};
use tauri_plugin_global_shortcut::{Builder, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::sidecar::Sidecar;

/// いま登録しているキー
#[derive(Default)]
pub struct Hotkey(Mutex<Option<Shortcut>>);

/// 「Ctrl+Alt+J」の形を読む。空なら使わない。
fn parse(keys: &str) -> Result<Option<Shortcut>, String> {
    if keys.trim().is_empty() {
        return Ok(None);
    }
    let shortcut: Shortcut = keys.parse().map_err(|_| format!("ショートカットに使えないキーです: {keys}"))?;
    if !shortcut.mods.intersects(Modifiers::CONTROL | Modifiers::ALT) {
        // どのアプリでも効くので、文字を打つだけで止まってしまう
        return Err("Ctrl か Alt と組み合わせてください".into());
    }
    Ok(Some(shortcut))
}

/// 一時停止と再開を切り替えてもらい、返事の番号を返す（409 なら動いていない）。
fn toggle(port: u16) -> std::io::Result<u16> {
    let limit = Some(Duration::from_secs(5));
    let mut tcp = TcpStream::connect(("127.0.0.1", port))?;
    tcp.set_read_timeout(limit)?;
    tcp.set_write_timeout(limit)?;
    write!(tcp, "POST /api/speak/toggle HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")?;
    let mut head = [0; 12]; // 「HTTP/1.1 200」
    tcp.read_exact(&mut head)?;
    let code = std::str::from_utf8(&head[9..]).ok().and_then(|c| c.parse().ok());
    code.ok_or_else(|| std::io::Error::other("engine の返事が読めません"))
}

pub fn plugin() -> TauriPlugin<Wry> {
    Builder::new()
        .with_handler(|app, _, event| {
            if event.state != ShortcutState::Pressed {
                return;
            }
            let Some(port) = app.state::<Sidecar>().port() else { return };
            // 窓を動かしているスレッドで呼ばれるので、返事は別のスレッドで待つ
            std::thread::spawn(move || {
                if let Err(e) = toggle(port) {
                    eprintln!("読み上げを切り替えられません: {e}");
                }
            });
        })
        .build()
}

/// ショートカットを登録し直す。新しいキーが使えなければ、前のキーのままにする。
#[tauri::command(async)]
pub fn hotkey_set(app: AppHandle, hotkey: State<'_, Hotkey>, keys: String) -> Result<(), String> {
    let new = parse(&keys)?;
    let mut now = hotkey.0.lock().unwrap();
    if *now == new {
        return Ok(());
    }
    if let Some(new) = new {
        app.global_shortcut().register(new).map_err(|e| {
            eprintln!("ショートカットを登録できません: {e}");
            format!("{keys} は使えません（ほかのアプリが使っているかもしれません）。別のキーにしてください")
        })?;
    }
    if let Some(old) = now.take()
        && let Err(e) = app.global_shortcut().unregister(old)
    {
        eprintln!("前のショートカットを外せません: {e}");
    }
    *now = new;
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::net::TcpListener;

    use tauri_plugin_global_shortcut::Code;

    use super::*;

    #[test]
    fn reads_the_keys_the_screen_sends() {
        let ctrl_alt = Modifiers::CONTROL | Modifiers::ALT;
        assert_eq!(parse("Ctrl+Alt+J"), Ok(Some(Shortcut::new(Some(ctrl_alt), Code::KeyJ))));
        assert_eq!(parse("Ctrl+Shift+1"), Ok(Some(Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Digit1))));
        assert_eq!(parse("Alt+F9"), Ok(Some(Shortcut::new(Some(Modifiers::ALT), Code::F9))));
        assert_eq!(parse(" "), Ok(None));
    }

    #[test]
    fn refuses_keys_that_would_get_in_the_way_of_typing() {
        for bad in ["J", "Shift+J", "Ctrl+", "Ctrl+Alt", "なにか"] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn asks_the_engine_to_toggle() {
        let server = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = server.local_addr().unwrap().port();
        let seen = std::thread::spawn(move || {
            let (mut s, _) = server.accept().unwrap();
            let mut got = Vec::new();
            while !got.ends_with(b"\r\n\r\n") {
                let mut b = [0u8; 1];
                s.read_exact(&mut b).unwrap();
                got.push(b[0]);
            }
            s.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\n\r\n").unwrap();
            String::from_utf8(got).unwrap()
        });
        assert_eq!(toggle(port).unwrap(), 409); // 動いていないとき
        let seen = seen.join().unwrap();
        assert!(seen.starts_with("POST /api/speak/toggle HTTP/1.1\r\n"));
        assert!(seen.contains(&format!("Host: 127.0.0.1:{port}\r\n")));
        assert!(!seen.to_lowercase().contains("origin")); // ほかのサイトとみなされて断られる
    }
}

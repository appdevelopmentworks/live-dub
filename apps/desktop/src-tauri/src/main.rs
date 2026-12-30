#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod capture;
mod duck;
mod folder;
mod hotkey;
#[cfg(windows)]
mod mixer;
mod overlay;
mod services;
mod sessions;
mod sidecar;

use std::path::Path;
use std::time::Duration;

use tauri::{AppHandle, Manager, RunEvent, WindowEvent};

const EXIT_LIMIT: Duration = Duration::from_secs(5);

fn main() {
    // 開発時だけの置き場所（engine の [app] data_dir と同じ）。配布する形は後の段階で足す
    let data = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../data");
    tauri::Builder::default()
        .plugin(hotkey::plugin())
        .manage(hotkey::Hotkey::default())
        .manage(sidecar::Sidecar::default())
        .manage(duck::Duck::start(data.join("duck_state.json")))
        .invoke_handler(tauri::generate_handler![
            sidecar::engine_state,
            folder::pick_folder,
            hotkey::hotkey_set,
            overlay::overlay_show,
            services::service_start,
            services::service_download,
            sessions::audio_apps,
            capture::capture_start,
            duck::duck_set
        ])
        .setup(move |app| {
            overlay::create(app.handle(), data.join("overlay.json"));
            sidecar::start(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("LiveDub を起動できませんでした")
        .run(|app, event| match event {
            RunEvent::WindowEvent { label, event: WindowEvent::CloseRequested { .. }, .. } if label == "main" => {
                overlay::close(app);
                // 窓は消えたのに本体と engine が残ることが一度あった（原因は不明、再現もしない）。
                // ふつうは 0.1 秒もかからずに終わるので、これだけ待っても残っていたら自分で終わる
                let app = app.clone();
                std::thread::spawn(move || {
                    std::thread::sleep(EXIT_LIMIT);
                    eprintln!("終わるのに時間がかかりすぎているので、強制的に終わります");
                    clean_up(&app);
                    std::process::exit(1);
                });
            }
            RunEvent::Exit => clean_up(app),
            _ => {}
        });
}

/// 元の音量に戻し、engine を止める。2回呼んでもよい。
fn clean_up(app: &AppHandle) {
    app.state::<duck::Duck>().close();
    app.state::<sidecar::Sidecar>().stop();
}

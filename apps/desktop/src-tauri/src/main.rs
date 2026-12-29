#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod capture;
mod duck;
#[cfg(windows)]
mod mixer;
mod sessions;
mod sidecar;

use std::path::Path;

use tauri::{Manager, RunEvent};

fn main() {
    // 開発時だけの置き場所（engine の [app] data_dir と同じ）。配布する形は後の段階で足す
    let state = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../data/duck_state.json");
    tauri::Builder::default()
        .manage(sidecar::Sidecar::default())
        .manage(duck::Duck::start(state))
        .invoke_handler(tauri::generate_handler![
            sidecar::engine_state,
            sessions::audio_apps,
            capture::capture_start,
            duck::duck_set
        ])
        .setup(|app| {
            sidecar::start(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("LiveDub を起動できませんでした")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<duck::Duck>().close(); // 元の音量に戻す
                app.state::<sidecar::Sidecar>().stop();
            }
        });
}

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod capture;
mod sessions;
mod sidecar;

use tauri::{Manager, RunEvent};

fn main() {
    tauri::Builder::default()
        .manage(sidecar::Sidecar::default())
        .invoke_handler(tauri::generate_handler![
            sidecar::engine_state,
            sessions::audio_apps,
            capture::capture_start
        ])
        .setup(|app| {
            sidecar::start(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("LiveDub を起動できませんでした")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<sidecar::Sidecar>().stop();
            }
        });
}

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod sidecar;

use tauri::{Manager, RunEvent};

fn main() {
    tauri::Builder::default()
        .manage(sidecar::Sidecar::default())
        .invoke_handler(tauri::generate_handler![sidecar::engine_state])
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

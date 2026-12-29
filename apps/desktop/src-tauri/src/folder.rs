//! フォルダーを選ぶ窓。

use tauri::WebviewWindow;

/// start を開いた状態で出す。やめたら None。
#[tauri::command]
pub async fn pick_folder(window: WebviewWindow, start: String) -> Option<String> {
    let dialog = rfd::AsyncFileDialog::new().set_title("書き出し先のフォルダー").set_directory(start).set_parent(&window);
    dialog.pick_folder().await.map(|f| f.path().to_string_lossy().into_owned())
}

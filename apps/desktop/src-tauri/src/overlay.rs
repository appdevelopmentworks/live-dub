//! 字幕の小窓。枠なし・半透明で、押してもフォーカスを奪わない（動画のキー操作を邪魔しない）。
//!
//! 窓は LiveDub を開いたときに隠して作っておき、出すかどうかは中の画面（app/overlay/page.tsx）が決める。

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, State, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

const LABEL: &str = "overlay";
/// 初めての大きさと、画面の下からの間（論理ピクセル）
const SIZE: (f64, f64) = (900.0, 170.0);
const MARGIN: f64 = 80.0;
/// これだけ見えていれば、つかんで動かせる（物理ピクセル）
const VISIBLE: i64 = 60;

/// 場所と大きさを覚えておくファイル
pub struct Overlay {
    path: PathBuf,
}

/// 画面の上の四角（物理ピクセル）
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
struct Place {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

impl Place {
    /// 重なっている部分の (幅, 高さ)
    fn overlap(&self, other: &Place) -> (i64, i64) {
        let side = |a: i32, a_len: u32, b: i32, b_len: u32| {
            (i64::from(a) + i64::from(a_len)).min(i64::from(b) + i64::from(b_len)) - i64::from(a.max(b))
        };
        (side(self.x, self.width, other.x, other.width), side(self.y, self.height, other.y, other.height))
    }
}

/// 前に置いた場所。画面を外したなどで見えない所なら、いちばん使う画面の下のほうに置く。
fn choose(saved: Option<Place>, monitors: &[Place], primary: Place, scale: f64) -> Place {
    let visible = |p: &Place| {
        monitors.iter().any(|m| {
            let (w, h) = p.overlap(m);
            w >= VISIBLE && h >= VISIBLE
        })
    };
    if let Some(place) = saved.filter(visible) {
        return place;
    }
    let width = ((SIZE.0 * scale) as u32).min(primary.width);
    let height = ((SIZE.1 * scale) as u32).min(primary.height);
    let margin = ((MARGIN * scale) as u32).min(primary.height - height);
    Place {
        x: primary.x + ((primary.width - width) / 2) as i32,
        y: primary.y + (primary.height - height - margin) as i32,
        width,
        height,
    }
}

fn load(path: &Path) -> Option<Place> {
    serde_json::from_slice(&std::fs::read(path).ok()?).ok()
}

fn save(path: &Path, place: Place) -> std::io::Result<()> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    std::fs::write(path, serde_json::to_vec(&place)?)
}

/// 隠したまま作る。作れなくても、ほかの機能は使える。
pub fn create(app: &AppHandle, path: PathBuf) {
    app.manage(Overlay { path: path.clone() });
    if let Err(e) = build(app, &path) {
        eprintln!("字幕の小窓を作れません: {e}");
    }
}

fn build(app: &AppHandle, path: &Path) -> tauri::Result<()> {
    let window = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App(LABEL.into()))
        .title("LiveDub の字幕")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .skip_taskbar(true)
        .focusable(false)
        .focused(false)
        .maximizable(false)
        .minimizable(false)
        .min_inner_size(320.0, 90.0)
        .visible(false)
        .build()?;
    let area = |m: &tauri::Monitor| Place { x: m.position().x, y: m.position().y, width: m.size().width, height: m.size().height };
    let monitors = window.available_monitors()?;
    if let Some(primary) = window.primary_monitor()?.or_else(|| monitors.first().cloned()) {
        let all: Vec<Place> = monitors.iter().map(area).collect();
        let place = choose(load(path), &all, area(&primary), primary.scale_factor());
        // 画面ごとに拡大率が違うことがあるので、先に移ってから大きさを決める
        window.set_position(PhysicalPosition::new(place.x, place.y))?;
        window.set_size(PhysicalSize::new(place.width, place.height))?;
    }
    let page = window.clone();
    window.on_window_event(move |event| {
        // Alt+F4 などで閉じられても窓は残し、「閉じる」ボタンと同じ扱いにする
        if let WindowEvent::CloseRequested { api, .. } = event {
            api.prevent_close();
            let _ = page.emit_to(LABEL, "overlay-close", ());
        }
    });
    Ok(())
}

fn remember(window: &WebviewWindow, path: &Path) {
    let place = || -> tauri::Result<Place> {
        let (at, size) = (window.outer_position()?, window.inner_size()?);
        Ok(Place { x: at.x, y: at.y, width: size.width, height: size.height })
    };
    match place() {
        Ok(place) => {
            if let Err(e) = save(path, place) {
                eprintln!("字幕の小窓の場所を覚えられません: {e}");
            }
        }
        Err(e) => eprintln!("字幕の小窓の場所が分かりません: {e}"),
    }
}

/// 小窓を出す、またはしまう。小窓の画面だけが呼ぶ。
#[tauri::command(async)]
pub fn overlay_show(window: WebviewWindow, overlay: State<'_, Overlay>, show: bool, on_top: bool) -> Result<(), String> {
    if window.label() != LABEL {
        return Err("字幕の小窓からだけ使えます".into());
    }
    let done = || -> tauri::Result<()> {
        window.set_always_on_top(on_top)?;
        if show {
            return window.show();
        }
        if window.is_visible()? {
            remember(&window, &overlay.path);
        }
        window.hide()
    };
    done().map_err(|e| format!("字幕の小窓を切り替えられません: {e}"))
}

/// LiveDub を閉じるとき。残っていると、本体が終わらない。
pub fn close(app: &AppHandle) {
    let Some(window) = app.get_webview_window(LABEL) else { return };
    if window.is_visible().unwrap_or(false) {
        remember(&window, &app.state::<Overlay>().path);
    }
    let _ = window.destroy();
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAIN: Place = Place { x: 0, y: 0, width: 3840, height: 2160 };
    const LEFT: Place = Place { x: -1920, y: 0, width: 1920, height: 1080 };

    #[test]
    fn starts_at_the_bottom_center_of_the_main_screen() {
        let p = choose(None, &[LEFT, MAIN], MAIN, 1.5);
        assert_eq!((p.width, p.height), (1350, 255)); // 900 x 170 の 1.5 倍
        assert_eq!(p.x + p.width as i32 / 2, 1920);
        assert!(p.y > 1500 && p.y + (p.height as i32) < 2160);
    }

    #[test]
    fn fits_a_small_screen() {
        let small = Place { x: 0, y: 0, width: 800, height: 600 };
        let p = choose(None, &[small], small, 1.0);
        assert!(p.x >= 0 && p.x + p.width as i32 <= 800 && p.y + p.height as i32 <= 600);
    }

    #[test]
    fn returns_to_where_it_was_left() {
        for place in [
            Place { x: -1800, y: 900, width: 700, height: 150 }, // 左の画面
            Place { x: 3500, y: 2000, width: 700, height: 150 }, // 端からはみ出していても、つかめる
        ] {
            assert_eq!(choose(Some(place), &[LEFT, MAIN], MAIN, 1.0), place);
        }
    }

    #[test]
    fn comes_back_when_its_screen_is_gone() {
        let default = choose(None, &[MAIN], MAIN, 1.0);
        for lost in [
            Place { x: -1800, y: 900, width: 700, height: 150 },
            Place { x: 3830, y: 100, width: 700, height: 150 }, // 10 ピクセルしか見えない
            Place { x: 100, y: 100, width: 0, height: 0 },
        ] {
            assert_eq!(choose(Some(lost), &[MAIN], MAIN, 1.0), default, "{lost:?}");
        }
    }

    #[test]
    fn the_place_is_kept_in_a_file() {
        let path = std::env::temp_dir().join(format!("livedub_overlay_{}/overlay.json", std::process::id()));
        assert_eq!(load(&path), None);
        save(&path, LEFT).unwrap();
        assert_eq!(load(&path), Some(LEFT));
        std::fs::write(&path, b"broken").unwrap();
        assert_eq!(load(&path), None);
        std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }
}

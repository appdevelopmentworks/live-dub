//! Ollama と AivisSpeech のアプリを探して起動する。入っていなければ、公式のダウンロードページを開く。
//!
//! engine の子として起動すると、engine を止めるときに一緒に終わってしまう（sidecar.rs のジョブ）。
//! どちらも他のアプリが使っているかもしれないので、エクスプローラー（Mac は open）に起動してもらい、LiveDub とは切り離す。

#[cfg(windows)]
use std::path::Path;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Service {
    Ollama,
    Aivis,
}

/// apps/ui/lib/engine.ts の Launch と同じ形
#[derive(Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Launch {
    Started,
    Missing,
}

/// 「インストールされているアプリ」の1件
#[cfg(windows)]
#[derive(Default)]
struct Installed {
    name: String,
    location: String,
    icon: String,
}

impl Service {
    fn name(self) -> &'static str {
        match self {
            Self::Ollama => "Ollama",
            Self::Aivis => "AivisSpeech",
        }
    }

    #[cfg(windows)]
    fn exe(self) -> &'static str {
        match self {
            Self::Ollama => "ollama app.exe",
            Self::Aivis => "AivisSpeech.exe",
        }
    }

    fn download_page(self) -> &'static str {
        match self {
            Self::Ollama => "https://ollama.com/download",
            Self::Aivis => "https://aivis-project.com/speech/",
        }
    }

    #[cfg(windows)]
    fn find(self) -> Option<PathBuf> {
        let local = std::env::var_os("LOCALAPPDATA").map(PathBuf::from);
        self.candidates(&installed(), local.as_deref()).into_iter().find(|p| p.is_file())
    }

    /// Mac のアプリは、決まった2か所のどちらかに入れる。
    #[cfg(not(windows))]
    fn find(self) -> Option<PathBuf> {
        let home = std::env::var_os("HOME").map(PathBuf::from);
        let folders = [Some(PathBuf::from("/Applications")), home.map(|h| h.join("Applications"))];
        folders.into_iter().flatten().map(|f| f.join(format!("{}.app", self.name()))).find(|p| p.is_dir())
    }

    /// 入っていそうな場所。入れるときに場所を変えられるので、Windows の記録を先に見る。
    #[cfg(windows)]
    fn candidates(self, installed: &[Installed], local: Option<&Path>) -> Vec<PathBuf> {
        let named = |i: &&Installed| {
            let rest = i.name.strip_prefix(self.name());
            rest.is_some_and(|r| r.is_empty() || r.starts_with(' ')) // 「Ollama Something」は exe の有無で落ちる
        };
        let mut dirs = Vec::new();
        for i in installed.iter().filter(named) {
            if !i.location.is_empty() {
                dirs.push(PathBuf::from(i.location.trim_matches('"')));
            }
            // 「C:\...\AivisSpeech.exe,0」の形
            let icon = i.icon.rsplit_once(',').map_or(i.icon.as_str(), |(path, _)| path);
            dirs.extend(Path::new(icon.trim_matches('"')).parent().map(Path::to_path_buf));
        }
        dirs.extend(local.map(|l| l.join("Programs").join(self.name())));
        dirs.into_iter().filter(|d| d.is_absolute()).map(|d| d.join(self.exe())).collect()
    }
}

#[tauri::command(async)]
pub fn service_start(service: Service) -> Result<Launch, String> {
    match service.find() {
        Some(app) => {
            open(app.as_os_str()).map_err(|e| format!("{} を起動できません: {e}", service.name()))?;
            Ok(Launch::Started)
        }
        None => Ok(Launch::Missing),
    }
}

/// 開けるのは、決まった公式のページだけ（画面から URL は受け取らない）。
#[tauri::command(async)]
pub fn service_download(service: Service) -> Result<(), String> {
    open(service.download_page().as_ref()).map_err(|e| format!("ダウンロードページを開けません: {e}"))
}

#[cfg(windows)]
fn open(target: &std::ffi::OsStr) -> std::io::Result<()> {
    std::process::Command::new("explorer.exe").arg(target).spawn().map(drop)
}

#[cfg(windows)]
fn installed() -> Vec<Installed> {
    use winreg::RegKey;
    use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE};

    const UNINSTALL: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall";
    let mut out = Vec::new();
    for hive in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
        let Ok(list) = RegKey::predef(hive).open_subkey(UNINSTALL) else { continue };
        for key in list.enum_keys().flatten().filter_map(|k| list.open_subkey(k).ok()) {
            let text = |name| key.get_value::<String, _>(name).unwrap_or_default();
            out.push(Installed { name: text("DisplayName"), location: text("InstallLocation"), icon: text("DisplayIcon") });
        }
    }
    out
}

#[cfg(not(windows))]
fn open(target: &std::ffi::OsStr) -> std::io::Result<()> {
    std::process::Command::new("open").arg(target).spawn().map(drop)
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;

    fn app(name: &str, location: &str, icon: &str) -> Installed {
        Installed { name: name.into(), location: location.into(), icon: icon.into() }
    }

    #[test]
    fn finds_where_the_apps_were_installed() {
        let list = [
            app("AivisSpeech 1.3.0", "", r"D:\Apps\AivisSpeech\AivisSpeech.exe,0"),
            app("Ollama version 0.40.26", r"D:\Ollama\", r"D:\Ollama\unins000.exe"),
            app("OllamaTools", r"D:\Other\", ""),
        ];
        let local = Path::new(r"C:\Users\x\AppData\Local");
        assert_eq!(Service::Aivis.candidates(&list, Some(local)), [
            PathBuf::from(r"D:\Apps\AivisSpeech\AivisSpeech.exe"),
            PathBuf::from(r"C:\Users\x\AppData\Local\Programs\AivisSpeech\AivisSpeech.exe"),
        ]);
        let ollama = Service::Ollama.candidates(&list, None);
        assert!(!ollama.is_empty() && ollama.iter().all(|p| p == Path::new(r"D:\Ollama\ollama app.exe")));
    }

    #[test]
    fn nothing_is_found_when_not_installed() {
        assert!(Service::Aivis.candidates(&[app("Other", r"C:\Other", "")], None).is_empty());
        assert!(Service::Aivis.candidates(&[app("AivisSpeech 1.3.0", "", "")], None).is_empty());
    }

    #[test]
    fn names_match_the_ui() {
        assert!(matches!(serde_json::from_str("\"aivis\""), Ok(Service::Aivis)));
        assert_eq!(serde_json::to_string(&Launch::Missing).unwrap(), "\"missing\"");
    }
}

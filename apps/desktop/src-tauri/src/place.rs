//! 開発時とインストール版で違う、ファイルの置き場所。
//!
//! | | engine | 記録（data） |
//! |---|---|---|
//! | 開発時（`tauri dev`） | リポジトリの `engine/` を `uv run` | リポジトリの `data/` |
//! | インストール版 | LiveDub.exe の隣の `python/` と `engine/` | `%LOCALAPPDATA%\local.livedub.desktop\data` |
//!
//! インストール版の記録をインストール先に置かないのは、更新やアンインストールで消さないため。

use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const REPO: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../..");
/// はじめて開いたときに「引き継がない」を選んだ印
const DECLINED: &str = "carry-over-declined";

#[derive(Clone)]
pub struct Place {
    pub data: PathBuf,
    /// インストール先。開発時は None
    app: Option<PathBuf>,
}

impl Place {
    pub fn find(identifier: &str) -> Result<Self, String> {
        if tauri::is_dev() {
            return Ok(Self { data: Path::new(REPO).join("data"), app: None });
        }
        let local = std::env::var_os("LOCALAPPDATA").ok_or("LOCALAPPDATA がありません")?;
        let exe = std::env::current_exe().map_err(|e| format!("LiveDub の場所が分かりません: {e}"))?;
        let app = exe.parent().ok_or("LiveDub の場所が分かりません")?.to_path_buf();
        Ok(Self { data: Path::new(&local).join(identifier).join("data"), app: Some(app) })
    }

    pub fn installed(&self) -> bool {
        self.app.is_some()
    }

    /// サーバーを動かすコマンド。標準出力の1行目に PORT= が出る
    pub fn engine(&self) -> Command {
        let mut cmd = self.command(&["--port", "0"]);
        cmd.stdout(Stdio::piped()).stderr(self.log().map_or_else(Stdio::inherit, Stdio::from));
        cmd
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut cmd = match &self.app {
            None => {
                let mut cmd = Command::new("uv");
                cmd.args(["run", "livedub-engine"]).current_dir(Path::new(REPO).join("engine"));
                cmd
            }
            Some(app) => {
                let mut cmd = Command::new(app.join("python").join("python.exe"));
                // -I：この PC に入っているほかの Python の設定や部品を混ぜない。-B：インストール先に書き込まない
                cmd.args(["-I", "-B", "-X", "utf8", "-m", "livedub.main", "--set"])
                    .arg(format!("app.data_dir={}", self.data.display()))
                    .current_dir(app);
                cmd
            }
        };
        cmd.args(args).env("PYTHONUTF8", "1").stdin(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        cmd
    }

    /// インストール版には黒い画面がないので、engine のログをファイルに残す。前回の分は engine.old.log
    fn log(&self) -> Option<File> {
        self.app.as_ref()?;
        fs::create_dir_all(&self.data).ok()?;
        let path = self.data.join("engine.log");
        let _ = fs::rename(&path, self.data.join("engine.old.log"));
        File::create(path).ok()
    }

    /// 引き継げる開発版の記録。インストール版をはじめて開いたときだけある
    fn old_records(&self) -> Option<PathBuf> {
        let old = Path::new(REPO).join("data");
        let asked = self.data.join("livedub.sqlite").exists() || self.data.join(DECLINED).exists();
        (self.installed() && !asked && old.join("livedub.sqlite").is_file()).then_some(old)
    }

    /// はじめて開いたとき、開発版の記録を引き継ぐかを聞く。engine を動かす前に呼ぶ
    pub fn offer_carry_over(&self) {
        let Some(old) = self.old_records() else { return };
        let old = fs::canonicalize(&old).map_or(old, |p| PathBuf::from(p.to_string_lossy().trim_start_matches(r"\\?\")));
        let mut text = format!(
            "前から使っている記録（履歴、設定、用語集）が見つかりました。引き継ぎますか？\n\n{}\n\nコピーするので、元の記録はそのまま残ります。",
            old.display()
        );
        while ask(&text) {
            let Err(reason) = self.carry_over(&old) else { return };
            text = format!("{reason}\n\nもう一度試しますか？「いいえ」を選ぶと、引き継がずに始めます。元の記録は残っています。");
        }
        let _ = fs::create_dir_all(&self.data).and_then(|()| fs::write(self.data.join(DECLINED), ""));
    }

    fn carry_over(&self, old: &Path) -> Result<(), String> {
        let mut cmd = self.command(&["carry-over", "--from"]);
        let out = cmd.arg(old).output().map_err(|e| format!("engine を起動できません: {e}"))?;
        if out.status.success() { Ok(()) } else { Err(String::from_utf8_lossy(&out.stderr).trim().to_string()) }
    }
}

fn ask(text: &str) -> bool {
    use rfd::{MessageButtons, MessageDialog, MessageDialogResult};
    let dialog = MessageDialog::new().set_title("LiveDub").set_description(text).set_buttons(MessageButtons::YesNo);
    dialog.show() == MessageDialogResult::Yes
}

#[cfg(test)]
mod tests {
    use super::*;

    fn installed(name: &str) -> Place {
        let root = std::env::temp_dir().join(format!("livedub-place-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        Place { data: root.join("data"), app: Some(root.join("app")) }
    }

    #[test]
    fn installed_engine_uses_only_its_own_python_and_data() {
        let place = installed("command");
        let cmd = place.engine();
        assert_eq!(cmd.get_program(), place.app.as_ref().unwrap().join("python").join("python.exe"));
        let args: Vec<_> = cmd.get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(args[0], "-I");
        assert!(args.contains(&format!("app.data_dir={}", place.data.display())));
        assert_eq!(args[args.len() - 2..], ["--port", "0"]);
        // もう一度動かすと、前のログが残る
        fs::write(place.data.join("engine.log"), "前回").unwrap();
        drop(cmd);
        drop(place.engine());
        assert_eq!(fs::read_to_string(place.data.join("engine.old.log")).unwrap(), "前回");
        fs::remove_dir_all(place.data.parent().unwrap()).unwrap();
    }

    #[test]
    fn carry_over_is_offered_only_the_first_time() {
        let place = installed("first");
        fs::create_dir_all(&place.data).unwrap();
        let here = Path::new(REPO).join("data").join("livedub.sqlite").is_file();
        assert_eq!(place.old_records().is_some(), here);
        for asked in ["livedub.sqlite", DECLINED] {
            fs::write(place.data.join(asked), "").unwrap();
            assert_eq!(place.old_records(), None, "{asked}");
            fs::remove_file(place.data.join(asked)).unwrap();
        }
        assert_eq!(Place { app: None, ..place.clone() }.old_records(), None); // 開発時は聞かない
        fs::remove_dir_all(place.data.parent().unwrap()).unwrap();
    }
}

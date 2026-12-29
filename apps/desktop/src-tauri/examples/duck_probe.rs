//! 音量を下げると、アプリ単位の録音も小さくなるかを測る（docs/engines.md C4、C5）。音は保存しない。
//!
//!     cargo run --example duck_probe -- 12345    # 1kHz の音を鳴らし続けているプロセスの PID
//!
//! 測っている間、そのアプリの音量と Windows 全体の音量を変え、最後に元に戻す。

#[cfg(not(windows))]
fn main() {
    eprintln!("Windows 専用です");
}

#[cfg(windows)]
#[path = "../src/mixer.rs"]
#[allow(dead_code)]
mod mixer;
#[cfg(windows)]
#[path = "../src/capture/win_process.rs"]
mod win_process;

// win_process.rs が使う形（capture/mod.rs と同じ）
#[allow(dead_code)]
#[derive(Clone, Copy)]
pub enum Target {
    Include(u32),
    Exclude(u32),
}
pub enum End {
    Stopped,
    AppClosed,
}
pub struct Audio<'a> {
    pub time_us: u64,
    pub stereo: &'a [f32],
}

#[cfg(windows)]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use std::sync::{Arc, Mutex, mpsc};
    use std::time::Duration;

    use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
    use windows::Win32::Media::Audio::{IMMDeviceEnumerator, MMDeviceEnumerator, eConsole, eRender};
    use windows::Win32::System::Com::{CLSCTX_ALL, CoCreateInstance};

    let pid: u32 = std::env::args().nth(1).ok_or("PID を指定してください")?.parse()?;
    windows_core::init_mta()?;
    let app = mixer::channels()?.into_iter().find(|c| c.pid == pid).ok_or("そのプロセスは音を出していません")?;
    let master: IAudioEndpointVolume = unsafe {
        let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        devices.GetDefaultAudioEndpoint(eRender, eConsole)?.Activate(CLSCTX_ALL, None)?
    };
    let (app0, master0) = (app.get()?, unsafe { master.GetMasterVolumeLevelScalar()? });
    println!("いまの音量：アプリ {app0:.2}、全体 {master0:.2}");

    // (時刻, 大きさ) を 2ms ごとに残す
    let levels = Arc::new(Mutex::new(Vec::<(u64, f64)>::new()));
    let (stop, stopped) = mpsc::channel::<()>();
    let out = levels.clone();
    let recording = std::thread::spawn(move || {
        win_process::record(Target::Include(pid), Duration::from_secs(5), &mut |audio| {
            let mut out = out.lock().unwrap();
            for (i, part) in audio.stereo.chunks_exact(192).enumerate() {
                let power = part.iter().map(|s| f64::from(*s).powi(2)).sum::<f64>() / part.len() as f64;
                out.push((audio.time_us + i as u64 * 2000, power.sqrt()));
            }
            stopped.try_recv().is_err()
        })
        .map(|_| ())
    });
    let wait = || std::thread::sleep(Duration::from_millis(1500));
    wait();
    let mut marks = vec![("はじめ", win_process::now_us() - 1_000_000)];
    let mut step = |name, set: &dyn Fn() -> windows_core::Result<()>| {
        marks.push((name, win_process::now_us()));
        let result = set();
        wait();
        result
    };
    let set_master = |v: f32| unsafe { master.SetMasterVolumeLevelScalar(v, std::ptr::null()) };
    let results = [
        step("アプリ 0.3 倍", &|| app.set(app0 * 0.3)),
        step("アプリを戻す", &|| app.set(app0)),
        step("全体を半分", &|| set_master(master0 * 0.5)),
        step("全体を戻す", &|| set_master(master0)),
    ];
    marks.push(("終わり", win_process::now_us()));
    let _ = stop.send(());
    recording.join().unwrap()?;
    results.into_iter().collect::<Result<Vec<_>, _>>()?;

    let levels = levels.lock().unwrap();
    let mean = |from: u64, to: u64| {
        let part: Vec<f64> = levels.iter().filter(|(t, _)| (from..to).contains(t)).map(|(_, v)| *v).collect();
        part.iter().sum::<f64>() / part.len().max(1) as f64
    };
    let base = mean(marks[0].1, marks[1].1);
    for pair in marks.windows(2) {
        let ((name, from), (_, to)) = (pair[0], pair[1]);
        let level = mean(from + 300_000, to);
        let before = mean(from - 300_000, from);
        // 変えてから、録った音が前後のまん中を越えるまで（音に付いた時刻で）
        let half = (before + level) / 2.0;
        let turned = levels.iter().find(|(t, v)| *t > from && (*v > half) == (level > before)).map(|(t, _)| (t - from) / 1000);
        let turned = if (level - before).abs() < base * 0.05 { "変わらない".into() } else { format!("{turned:?} ms で変わった") };
        println!("{name}：録った音 {level:.5}（はじめの {:.3} 倍）、{turned}", level / base);
    }
    println!("戻した後の音量：アプリ {:.2}、全体 {:.2}", app.get()?, unsafe { master.GetMasterVolumeLevelScalar()? });
    Ok(())
}

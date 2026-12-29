//! アプリ単位の録音が動くかを確かめる（docs/engines.md C1、C2）。音は保存せず、音量だけを出す。
//!
//!     cargo run --example capture_probe -- chrome.exe            # 選んだアプリの音だけ
//!     cargo run --example capture_probe -- chrome.exe --exclude  # 選んだアプリ以外の全部
//!     cargo run --example capture_probe -- 12345                 # PID で指定

#[cfg(not(windows))]
fn main() {
    eprintln!("Windows 専用です");
}

#[cfg(windows)]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    probe::run()
}

#[cfg(windows)]
mod probe {
    use std::collections::VecDeque;
    use std::error::Error;
    use std::time::{Duration, Instant};

    use sysinfo::{ProcessesToUpdate, System};
    use wasapi::{AudioClient, Direction, SampleType, StreamMode, WaveFormat};

    const SECONDS: u64 = 10;
    const RATE: usize = 48000;
    const CHANNELS: usize = 2;

    /// 同じ名前のプロセスのうち、親が同じ名前ではないもの（ブラウザは子プロセスから音を出すため）。
    fn main_processes(name: &str) -> Vec<u32> {
        let mut sys = System::new();
        sys.refresh_processes(ProcessesToUpdate::All, true);
        let same = |p: &sysinfo::Process| p.name().eq_ignore_ascii_case(name);
        let mut pids: Vec<u32> = sys
            .processes()
            .values()
            .filter(|p| same(p) && !p.parent().and_then(|id| sys.process(id)).is_some_and(same))
            .map(|p| p.pid().as_u32())
            .collect();
        pids.sort_unstable();
        pids
    }

    fn dbfs(sum_sq: f64, n: usize) -> f64 {
        if n == 0 || sum_sq == 0.0 { f64::NEG_INFINITY } else { 10.0 * (sum_sq / n as f64).log10() }
    }

    pub fn run() -> Result<(), Box<dyn Error>> {
        let args: Vec<String> = std::env::args().skip(1).collect();
        let exclude = args.iter().any(|a| a == "--exclude");
        let name = args.iter().find(|a| !a.starts_with("--")).ok_or("アプリ名を指定してください（例 chrome.exe）")?;
        let pids = name.parse().map_or_else(|_| main_processes(name), |pid| vec![pid]);
        let pid = *pids.first().ok_or(format!("{name} は動いていません"))?;
        if pids.len() > 1 {
            println!("{name} が複数動いています {pids:?}。{pid} を使います");
        }

        windows_core::init_mta()?;
        let format = WaveFormat::new(32, 32, SampleType::Float, RATE, CHANNELS, None);
        let mut client = AudioClient::new_application_loopback_client(pid, !exclude).join()?;
        let mode = StreamMode::EventsShared { autoconvert: true, buffer_duration_hns: 0 };
        client.initialize_client(&format, Direction::Capture, mode, None)?;
        let event = client.set_get_eventhandle()?;
        let capture = client.get_audiocaptureclient()?;
        println!(
            "{name}（PID {pid}）{}、形式 {RATE}Hz・{CHANNELS}ch・float32 を受け付けました。{SECONDS} 秒測ります",
            if exclude { "以外の全部" } else { "だけ" }
        );

        client.start_stream()?;
        let start = Instant::now();
        let mut bytes = VecDeque::new();
        let (mut frames, mut packets, mut timeouts) = (0usize, 0usize, 0usize);
        let (mut sum_sq, mut n, mut peak) = (0f64, 0usize, 0f32);
        let mut next = Duration::from_secs(1);
        while start.elapsed() < Duration::from_secs(SECONDS) {
            if event.wait_for_event(1000).is_err() {
                timeouts += 1;
            }
            while capture.get_next_packet_size()?.unwrap_or(0) > 0 {
                capture.read_from_device_to_deque(&mut bytes)?;
                packets += 1;
                for s in bytes.make_contiguous().chunks_exact(4) {
                    let v = f32::from_le_bytes(s.try_into()?);
                    sum_sq += f64::from(v) * f64::from(v);
                    peak = peak.max(v.abs());
                    n += 1;
                }
                frames += bytes.len() / (4 * CHANNELS);
                bytes.clear();
            }
            if start.elapsed() >= next {
                println!("{:>3}秒  音量 {:6.1} dBFS  最大 {peak:.3}", next.as_secs(), dbfs(sum_sq, n));
                (sum_sq, n, peak) = (0.0, 0, 0.0);
                next += Duration::from_secs(1);
            }
        }
        let secs = start.elapsed().as_secs_f64();
        client.stop_stream()?;
        println!(
            "届いた音 {:.0} フレーム/秒（{RATE} に近ければ正常）、1回あたり {:.1} ms、待ち切れ {timeouts} 回",
            frames as f64 / secs,
            if packets == 0 { 0.0 } else { frames as f64 / packets as f64 / RATE as f64 * 1000.0 }
        );
        Ok(())
    }
}

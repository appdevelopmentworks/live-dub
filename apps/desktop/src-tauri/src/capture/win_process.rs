//! Windows のアプリ単位の録音（プロセスループバック。docs/engines.md §1）。

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use wasapi::{AudioCaptureClient, AudioClient, Direction, Handle, SampleType, StreamMode, WaveFormat};
use windows::Win32::Foundation::{CloseHandle, HANDLE, WAIT_OBJECT_0};
use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
use windows::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject};

use super::{Audio, End, Target};

const RATE: usize = 48_000;
const CHANNELS: usize = 2;
const WAIT_MS: u32 = 200;
/// 録音時刻が今からこれ以上ずれていたら、信じない
const MAX_AGE_US: u64 = 1_000_000;

/// WASAPI が音に付ける時刻と同じ時計
pub fn now_us() -> u64 {
    let (mut count, mut freq) = (0i64, 0i64);
    unsafe {
        let _ = QueryPerformanceCounter(&mut count);
        let _ = QueryPerformanceFrequency(&mut freq);
    }
    (count as i128 * 1_000_000 / freq.max(1) as i128) as u64
}

/// 開いている間は PID が使い回されないので、終わったことを確実に見分けられる。
struct Process(HANDLE);

impl Process {
    fn open(pid: u32) -> Result<Self, String> {
        unsafe { OpenProcess(PROCESS_SYNCHRONIZE, false, pid) }
            .map(Self)
            .map_err(|_| "取り込み元のアプリが見つかりません。もう一度選んでください".into())
    }

    fn exited(&self) -> bool {
        unsafe { WaitForSingleObject(self.0, 0) == WAIT_OBJECT_0 }
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        let _ = unsafe { CloseHandle(self.0) };
    }
}

struct Stream {
    client: AudioClient,
    capture: AudioCaptureClient,
    event: Handle,
}

impl Stream {
    fn open(target: Target) -> Result<Self, wasapi::WasapiError> {
        let (pid, include) = match target {
            Target::Include(pid) => (pid, true),
            Target::Exclude(pid) => (pid, false),
        };
        let format = WaveFormat::new(32, 32, SampleType::Float, RATE, CHANNELS, None);
        let mut client = AudioClient::new_application_loopback_client(pid, include).join()?;
        let mode = StreamMode::EventsShared { autoconvert: true, buffer_duration_hns: 0 };
        client.initialize_client(&format, Direction::Capture, mode, None)?;
        let event = client.set_get_eventhandle()?;
        let capture = client.get_audiocaptureclient()?;
        client.start_stream()?;
        Ok(Self { client, capture, event })
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        let _ = self.client.stop_stream();
    }
}

/// on_audio が false を返すか、アプリが終わるまで録る。音がまったく届かなくなったら、録音を作り直す。
pub fn record(target: Target, stall_after: Duration, on_audio: &mut dyn FnMut(Audio) -> bool) -> Result<End, String> {
    windows_core::init_mta().map_err(|e| format!("音の取り込みを準備できません: {e}"))?;
    let app = match target {
        Target::Include(pid) => Some(Process::open(pid)?),
        Target::Exclude(_) => None,
    };
    let open = || Stream::open(target).map_err(|e| format!("アプリの音を取り込めません: {e}"));
    let mut stream = open()?;
    on_audio(Audio { time_us: now_us(), stereo: &[] });

    let (mut bytes, mut samples) = (VecDeque::new(), Vec::new());
    let mut last = Instant::now();
    loop {
        let _ = stream.event.wait_for_event(WAIT_MS); // 時間切れは、下の last で見る
        while let Ok(Some(1..)) = stream.capture.get_next_packet_size() {
            let Ok(info) = stream.capture.read_from_device_to_deque(&mut bytes) else { break };
            samples.extend(bytes.make_contiguous().chunks_exact(4).map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])));
            bytes.clear();
            let now = now_us();
            let mut time_us = info.timestamp / 10;
            if info.flags.timestamp_error || now.abs_diff(time_us) > MAX_AGE_US {
                time_us = now - (samples.len() / CHANNELS * 1_000_000 / RATE) as u64;
            }
            last = Instant::now();
            if !on_audio(Audio { time_us, stereo: &samples }) {
                return Ok(End::Stopped);
            }
            samples.clear();
        }
        if app.as_ref().is_some_and(Process::exited) {
            return Ok(End::AppClosed);
        }
        if last.elapsed() > stall_after {
            stream = open()?;
            last = Instant::now();
        }
    }
}

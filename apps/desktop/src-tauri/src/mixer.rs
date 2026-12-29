//! Windows の音量ミキサー。アプリごとの音量を読み、変える（ISimpleAudioVolume）。

use windows::Win32::Media::Audio::{
    AudioSessionStateExpired, DEVICE_STATE_ACTIVE, IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator,
    ISimpleAudioVolume, MMDeviceEnumerator, eRender,
};
use windows::Win32::System::Com::{CLSCTX_ALL, CoCreateInstance, CoTaskMemFree};
use windows_core::Interface;

/// ミキサーに並ぶ1本。アプリが同じでも、出力先ごとに別になる。
pub struct Channel {
    pub pid: u32,
    /// Windows が音量を覚えておく単位（出力先とアプリの場所）。アプリを起動し直しても変わらない
    pub id: String,
    volume: ISimpleAudioVolume,
}

impl Channel {
    pub fn get(&self) -> windows_core::Result<f32> {
        unsafe { self.volume.GetMasterVolume() }
    }

    pub fn set(&self, volume: f32) -> windows_core::Result<()> {
        unsafe { self.volume.SetMasterVolume(volume.clamp(0.0, 1.0), std::ptr::null()) }
    }
}

/// すべての出力先の、いま並んでいる分。呼ぶスレッドで COM を初期化しておくこと。
pub fn channels() -> windows_core::Result<Vec<Channel>> {
    let mut out = Vec::new();
    unsafe {
        let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let devices = devices.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)?;
        for i in 0..devices.GetCount()? {
            // 使えない出力先は飛ばす
            let Ok(manager) = devices.Item(i).and_then(|d| d.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None)) else {
                continue;
            };
            let Ok(list) = manager.GetSessionEnumerator() else { continue };
            for j in 0..list.GetCount().unwrap_or(0) {
                if let Ok(Some(channel)) = list.GetSession(j).and_then(|s| channel(&s.cast()?)) {
                    out.push(channel);
                }
            }
        }
    }
    Ok(out)
}

/// Windows の効果音（pid 0）と、もう終わったものは None。
unsafe fn channel(session: &IAudioSessionControl2) -> windows_core::Result<Option<Channel>> {
    unsafe {
        let pid = session.GetProcessId()?;
        if pid == 0 || session.GetState()? == AudioSessionStateExpired {
            return Ok(None);
        }
        let name = session.GetSessionIdentifier()?;
        let id = String::from_utf16_lossy(name.as_wide());
        CoTaskMemFree(Some(name.0 as *const _));
        Ok(Some(Channel { pid, id, volume: session.cast()? }))
    }
}

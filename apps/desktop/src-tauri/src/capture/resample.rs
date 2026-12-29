//! 48kHz・ステレオを 16kHz・モノラルにする。比がちょうど 3 なので、低域だけ通してから3つに1つを取る。

const RATIO: usize = 3;
const TAPS: usize = 95; // 奇数。遅れは (TAPS-1)/2 サンプル＝約 1ms で、時刻の計算では無視する
const CUTOFF: f64 = 7200.0 / 48000.0; // 8kHz より上は折り返して雑音になるので、手前で落とす

pub struct Resampler {
    taps: [f32; TAPS],
    /// 直近の TAPS サンプル（輪にして使う）
    ring: [f32; TAPS],
    pos: usize,
    phase: usize,
}

impl Resampler {
    pub fn new() -> Self {
        let mid = (TAPS / 2) as f64;
        let mut taps = [0f32; TAPS];
        let mut sum = 0.0;
        for (i, t) in taps.iter_mut().enumerate() {
            let x = i as f64 - mid;
            let pi = std::f64::consts::PI;
            let sinc = if x == 0.0 { 2.0 * CUTOFF } else { (2.0 * pi * CUTOFF * x).sin() / (pi * x) };
            let hann = 0.5 - 0.5 * (2.0 * pi * (i as f64 + 1.0) / (TAPS as f64 + 1.0)).cos();
            *t = (sinc * hann) as f32;
            sum += sinc * hann;
        }
        taps.iter_mut().for_each(|t| *t /= sum as f32);
        Self { taps, ring: [0.0; TAPS], pos: 0, phase: 0 }
    }

    /// 左右交互のサンプルを足し、できた分を out の後ろに付ける。
    pub fn push(&mut self, stereo: &[f32], out: &mut Vec<f32>) {
        for lr in stereo.chunks_exact(2) {
            self.ring[self.pos] = (lr[0] + lr[1]) / 2.0;
            self.pos = (self.pos + 1) % TAPS;
            self.phase += 1;
            if self.phase == RATIO {
                self.phase = 0;
                let (new, old) = self.ring.split_at(self.pos);
                out.push(old.iter().chain(new).zip(&self.taps).map(|(x, t)| x * t).sum());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn level(freq: f64) -> f64 {
        let stereo: Vec<f32> = (0..48000)
            .flat_map(|i| [(2.0 * std::f64::consts::PI * freq * i as f64 / 48000.0).sin() as f32; 2])
            .collect();
        let (mut r, mut out) = (Resampler::new(), Vec::new());
        for part in stereo.chunks(962) {
            r.push(part, &mut out); // 半端な大きさで渡しても同じになる
        }
        assert_eq!(out.len(), 16000);
        let body = &out[100..];
        20.0 * (body.iter().map(|x| f64::from(*x).powi(2)).sum::<f64>() / body.len() as f64 * 2.0).sqrt().log10()
    }

    #[test]
    fn keeps_voice_and_removes_what_would_alias() {
        for f in [100.0, 1000.0, 4000.0, 6000.0] {
            assert!(level(f).abs() < 0.5, "{f}Hz {}dB", level(f));
        }
        for f in [9000.0, 12000.0, 15000.0, 20000.0] {
            assert!(level(f) < -40.0, "{f}Hz {}dB", level(f));
        }
    }
}

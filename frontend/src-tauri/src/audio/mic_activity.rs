//! Microphone activity: when the person at the microphone spoke (docs/research/meeting-detection.md §5).
//!
//! The pipeline keeps the RMS of each 20 ms frame of the microphone and system windows before the mix,
//! in the time of the mixed recording. At stop, `intervals` turns them into speech runs, and the saver
//! writes them as `mic_activity.json` beside the audio. The Python sidecar labels transcript segments
//! that fall in these runs as "Me".

use std::path::Path;

pub const FRAME_MS: u32 = 20;
pub const FILE_NAME: &str = "mic_activity.json";

const FLOOR_DB: f32 = -50.0;
const MAX_FLOOR_DB: f32 = -20.0;
const MERGE_GAP_FRAMES: usize = (300 / FRAME_MS) as usize;
const MIN_RUN_FRAMES: usize = (200 / FRAME_MS) as usize;

/// (microphone, system) RMS per frame.
pub struct MicActivity {
    frame_len: usize,
    levels: Vec<(f32, f32)>,
}

impl MicActivity {
    pub fn new(sample_rate: u32) -> Self {
        Self { frame_len: (sample_rate * FRAME_MS / 1000) as usize, levels: Vec::new() }
    }

    /// One mixer window of each track (same length: the ring buffer pads with silence).
    pub fn push_window(&mut self, mic: &[f32], sys: &[f32]) {
        for (m, s) in mic.chunks(self.frame_len).zip(sys.chunks(self.frame_len)) {
            self.levels.push((rms(m), rms(s)));
        }
    }

    pub fn intervals(&self) -> Vec<(f64, f64)> {
        intervals(&self.levels)
    }

    /// Writes `mic_activity.json` to the recording folder; nothing when no audio arrived.
    pub fn write(&self, folder: &Path) -> std::io::Result<()> {
        if self.levels.is_empty() {
            return Ok(());
        }
        let intervals: Vec<[f64; 2]> = self.intervals().into_iter()
            .map(|(a, b)| [(a * 100.0).round() / 100.0, (b * 100.0).round() / 100.0])
            .collect();
        let json = serde_json::json!({ "version": 1, "frame_ms": FRAME_MS, "intervals": intervals });
        std::fs::write(folder.join(FILE_NAME), json.to_string())
    }
}

fn rms(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return 0.0;
    }
    (samples.iter().map(|s| s * s).sum::<f32>() / samples.len() as f32).sqrt()
}

fn amplitude(db: f32) -> f32 {
    10f32.powf(db / 20.0)
}

/// Speech runs (s) of the microphone: above the floor (-50 dBFS, or 3 times the quietest tenth up to
/// -20 dBFS) and more than twice the system level; gaps under 300 ms merge, runs under 200 ms drop.
///
/// shortcut: "twice the system level" stands in for twice the system audio that leaks into the
/// microphone; estimate the leak ratio from the tracks if users with loudspeakers get no "Me" lines.
pub fn intervals(levels: &[(f32, f32)]) -> Vec<(f64, f64)> {
    if levels.is_empty() {
        return Vec::new();
    }
    let mut mic: Vec<f32> = levels.iter().map(|l| l.0).collect();
    let tenth = mic.len() / 10;
    let quiet = *mic.select_nth_unstable_by(tenth, |a, b| a.total_cmp(b)).1;
    let floor = (3.0 * quiet).clamp(amplitude(FLOOR_DB), amplitude(MAX_FLOOR_DB));

    let mut runs: Vec<(usize, usize)> = Vec::new(); // [start, end) frames
    for (i, &(m, s)) in levels.iter().enumerate() {
        if m > floor && m > 2.0 * s {
            match runs.last_mut() {
                Some(last) if i - last.1 < MERGE_GAP_FRAMES => last.1 = i + 1,
                _ => runs.push((i, i + 1)),
            }
        }
    }
    let frame_s = FRAME_MS as f64 / 1000.0;
    runs.into_iter()
        .filter(|(a, b)| b - a >= MIN_RUN_FRAMES)
        .map(|(a, b)| (a as f64 * frame_s, b as f64 * frame_s))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const LOUD: f32 = 0.1; // -20 dBFS
    const QUIET: f32 = 0.001; // -60 dBFS

    /// Frames from (count, mic, system) parts.
    fn frames(parts: &[(usize, f32, f32)]) -> Vec<(f32, f32)> {
        parts.iter().flat_map(|&(n, m, s)| std::iter::repeat((m, s)).take(n)).collect()
    }

    fn rounded(v: Vec<(f64, f64)>) -> Vec<(f64, f64)> {
        v.into_iter().map(|(a, b)| ((a * 100.0).round() / 100.0, (b * 100.0).round() / 100.0)).collect()
    }

    #[test]
    fn speech_on_the_microphone_is_an_interval() {
        let levels = frames(&[(50, QUIET, 0.0), (25, LOUD, 0.0), (50, QUIET, 0.0)]);
        assert_eq!(rounded(intervals(&levels)), vec![(1.0, 1.5)]);
    }

    #[test]
    fn short_gaps_merge_and_short_runs_drop() {
        let levels = frames(&[
            (50, QUIET, 0.0),
            (20, LOUD, 0.0), (14, QUIET, 0.0), (20, LOUD, 0.0), // 280 ms gap: one run
            (50, QUIET, 0.0),
            (9, LOUD, 0.0), // 180 ms: dropped
            (50, QUIET, 0.0),
        ]);
        assert_eq!(rounded(intervals(&levels)), vec![(1.0, 2.08)]);
    }

    #[test]
    fn system_audio_that_leaks_into_the_microphone_is_not_own_voice() {
        // Others speak (loud system audio, a quieter copy on the microphone), then the user speaks.
        let levels = frames(&[(50, QUIET, 0.0), (50, 0.05, LOUD), (50, LOUD, 0.01), (50, QUIET, 0.0)]);
        assert_eq!(rounded(intervals(&levels)), vec![(2.0, 3.0)]);
    }

    #[test]
    fn the_floor_follows_a_noisy_microphone() {
        // Room noise at -40 dBFS everywhere: the floor is 3 x the quietest tenth, so noise is no speech.
        let noise = 0.01;
        let levels = frames(&[(100, noise, 0.0), (25, LOUD, 0.0), (100, noise, 0.0)]);
        assert_eq!(rounded(intervals(&levels)), vec![(2.0, 2.5)]);
        assert!(intervals(&frames(&[(100, noise, 0.0)])).is_empty());
    }

    #[test]
    fn windows_become_20_ms_frames_and_the_file_is_written() {
        let mut activity = MicActivity::new(48_000);
        let window = 48_000 * 600 / 1000; // the mixer window of the pipeline
        activity.push_window(&vec![QUIET; window], &vec![0.0; window]);
        activity.push_window(&vec![LOUD; window], &vec![0.0; window]);
        activity.push_window(&vec![QUIET; window], &vec![0.0; window]);
        assert_eq!(activity.levels.len(), 90);
        assert_eq!(rounded(activity.intervals()), vec![(0.6, 1.2)]);

        let dir = tempfile::tempdir().unwrap();
        activity.write(dir.path()).unwrap();
        let json: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(dir.path().join(FILE_NAME)).unwrap()).unwrap();
        assert_eq!(json["intervals"], serde_json::json!([[0.6, 1.2]]));

        let empty = tempfile::tempdir().unwrap();
        MicActivity::new(48_000).write(empty.path()).unwrap();
        assert!(!empty.path().join(FILE_NAME).exists());
    }
}

//! Capture planning and the frame ring that carries JPEGs from the Rust shell
//! to the daemon over the WebSocket.
//!
//! The DXGI/`PrintWindow` calls themselves sit behind `cfg(windows)` in the
//! Tauri shell; what lives here is the part that decides *how* a frame is
//! produced and enforces the ring's memory budget.

use std::collections::VecDeque;

use serde::{Deserialize, Serialize};

use crate::geometry::{fit_long_edge, Rect};

/// Longest allowed edge for a frame sent to a vision model.
pub const MAX_LONG_EDGE: u32 = 1568;
/// JPEG quality floor/ceiling used by the adaptive planner.
pub const MIN_QUALITY: u8 = 45;
pub const MAX_QUALITY: u8 = 80;

/// What to capture.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "target", rename_all = "snake_case")]
pub enum CaptureTarget {
    /// The monitor under a point (normalised 0..1 coordinates, multi-monitor safe).
    Monitor { x: f32, y: f32 },
    /// A specific top-level window by handle.
    Window { hwnd: u64 },
    /// A rectangle in physical pixels, e.g. the spotlight region.
    Region(Rect),
}

/// Everything needed for one capture.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaptureSpec {
    pub target: CaptureTarget,
    pub long_edge: u32,
    pub quality: u8,
}

impl Default for CaptureSpec {
    fn default() -> Self {
        Self {
            target: CaptureTarget::Monitor { x: 0.5, y: 0.5 },
            long_edge: MAX_LONG_EDGE,
            quality: MAX_QUALITY,
        }
    }
}

impl CaptureSpec {
    /// Resolve the output dimensions for a monitor of `width` × `height`.
    pub fn output_size(&self, width: u32, height: u32) -> (u32, u32) {
        fit_long_edge(width, height, self.long_edge)
    }
}

/// JPEG quality adaptation: text-heavy screens benefit from more quality,
/// full-desktop frames get squeezed to keep the payload under budget.
pub fn adaptive_quality(width: u32, height: u32, has_text_regions: bool) -> u8 {
    let pixels = width as u64 * height as u64;
    let base = if pixels > 2_500_000 {
        MIN_QUALITY
    } else if pixels > 1_200_000 {
        65
    } else {
        MAX_QUALITY
    };
    if has_text_regions {
        (base + 10).min(MAX_QUALITY)
    } else {
        base
    }
}

/// A bounded ring of JPEG frames. The newest frame always survives; older ones
/// are evicted until the byte budget is respected.
#[derive(Debug, Default)]
pub struct FrameRing {
    frames: VecDeque<Frame>,
    budget_bytes: usize,
    bytes: usize,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Frame {
    pub seq: u64,
    pub width: u32,
    pub height: u32,
    pub jpeg: Vec<u8>,
    pub captured_at_ms: u64,
}

impl FrameRing {
    pub fn new(budget_bytes: usize) -> Self {
        Self {
            frames: VecDeque::new(),
            budget_bytes,
            bytes: 0,
        }
    }

    pub fn len(&self) -> usize {
        self.frames.len()
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    pub fn bytes(&self) -> usize {
        self.bytes
    }

    /// Push a frame, evicting the oldest until the budget fits.
    ///
    /// A frame larger than the whole budget is dropped rather than punching a
    /// hole through the ring.
    pub fn push(&mut self, frame: Frame) -> bool {
        // An empty payload is not a frame; a giant one cannot fit the budget.
        if frame.jpeg.is_empty() || frame.jpeg.len() > self.budget_bytes {
            return false;
        }
        self.bytes += frame.jpeg.len();
        self.frames.push_back(frame);
        while self.bytes > self.budget_bytes {
            if let Some(old) = self.frames.pop_front() {
                self.bytes -= old.jpeg.len();
            } else {
                break;
            }
        }
        true
    }

    /// The newest frame (used by the vision path).
    pub fn latest(&self) -> Option<&Frame> {
        self.frames.back()
    }

    /// The frame captured closest to `at_ms` — how the spotlight re-anchors to
    /// the screenshot the model actually saw.
    pub fn nearest(&self, at_ms: u64) -> Option<&Frame> {
        self.frames
            .iter()
            .min_by_key(|f| f.captured_at_ms.abs_diff(at_ms))
    }
}

/// 64-bit difference hash over a grayscale buffer.
///
/// The image is reduced to a 9×8 grid of block means; each bit records whether
/// the left block is brighter than its right neighbour. Identical screens hash
/// identically, small cursor moves do not move the hash, and meaningful layout
/// changes flip a handful of bits — which is exactly what the change gate wants.
pub fn dhash64(gray: &[u8], width: usize, height: usize) -> u64 {
    const COLS: usize = 9;
    const ROWS: usize = 8;
    if width < COLS || height < ROWS || gray.len() < width * height {
        return 0;
    }
    let mut means = [[0f64; COLS]; ROWS];
    for (row, means_row) in means.iter_mut().enumerate() {
        let y0 = row * height / ROWS;
        let y1 = ((row + 1) * height / ROWS).max(y0 + 1);
        for (col, cell) in means_row.iter_mut().enumerate() {
            let x0 = col * width / COLS;
            let x1 = ((col + 1) * width / COLS).max(x0 + 1);
            let mut sum = 0u64;
            let mut count = 0u64;
            for y in y0..y1 {
                for x in x0..x1 {
                    sum += gray[y * width + x] as u64;
                    count += 1;
                }
            }
            *cell = sum as f64 / count.max(1) as f64;
        }
    }
    let mut hash = 0u64;
    for row in means.iter() {
        for col in 0..COLS - 1 {
            hash <<= 1;
            if row[col] > row[col + 1] {
                hash |= 1;
            }
        }
    }
    hash
}

/// Hamming distance between two perceptual hashes.
pub fn hamming(a: u64, b: u64) -> u32 {
    (a ^ b).count_ones()
}

/// What the uploader should do with a freshly hashed frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GateDecision {
    /// Upload this frame; `distance` is the Hamming distance from the last one.
    Upload { distance: u32 },
    /// Keep it local.
    Skip { distance: u32 },
}

/// The zero-waste screen observer: only meaningful change, or an explicit
/// request, produces an upload.
#[derive(Debug, Clone)]
pub struct ChangeGate {
    threshold: u32,
    min_interval_ms: u64,
    last_hash: Option<u64>,
    last_upload_ms: u64,
}

impl ChangeGate {
    pub fn new(threshold: u32, min_interval_ms: u64) -> Self {
        Self {
            threshold,
            min_interval_ms,
            last_hash: None,
            last_upload_ms: 0,
        }
    }

    pub fn last_hash(&self) -> Option<u64> {
        self.last_hash
    }

    /// Decide for `hash` observed at `now_ms`.
    ///
    /// - The first frame always uploads.
    /// - `forced` (user asked, a step needs eyes, an error watch fired) uploads
    ///   immediately regardless of distance or interval.
    /// - Otherwise a frame uploads when it differs by more than `threshold`
    ///   **and** the minimum interval has elapsed.
    pub fn observe(&mut self, hash: u64, now_ms: u64, forced: bool) -> GateDecision {
        let distance = match self.last_hash {
            None => 64,
            Some(prev) => hamming(prev, hash),
        };

        let should_upload = if self.last_hash.is_none() || forced {
            true
        } else {
            distance > self.threshold
                && now_ms.saturating_sub(self.last_upload_ms) >= self.min_interval_ms
        };

        if should_upload {
            self.last_hash = Some(hash);
            self.last_upload_ms = now_ms;
            GateDecision::Upload { distance }
        } else {
            GateDecision::Skip { distance }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(seq: u64, len: usize, at: u64) -> Frame {
        Frame {
            seq,
            width: 100,
            height: 50,
            jpeg: vec![0u8; len],
            captured_at_ms: at,
        }
    }

    #[test]
    fn spec_downscales_4k_to_model_size() {
        let spec = CaptureSpec::default();
        assert_eq!(spec.output_size(3840, 2160), (1568, 882));
        assert_eq!(spec.output_size(1280, 720), (1280, 720));
    }

    #[test]
    fn adaptive_quality_prefers_text() {
        let big = adaptive_quality(3840, 2160, false);
        let big_text = adaptive_quality(3840, 2160, true);
        assert_eq!(big, MIN_QUALITY);
        assert!(big_text > big);
        assert!(adaptive_quality(800, 600, true) <= MAX_QUALITY);
    }

    #[test]
    fn ring_evicts_oldest_to_stay_in_budget() {
        let mut ring = FrameRing::new(1000);
        assert!(ring.push(frame(1, 400, 10)));
        assert!(ring.push(frame(2, 400, 20)));
        assert_eq!(ring.len(), 2);
        assert!(ring.push(frame(3, 400, 30)));
        assert_eq!(ring.len(), 2);
        assert_eq!(ring.latest().unwrap().seq, 3);
        assert!(ring.bytes() <= 1000);
    }

    #[test]
    fn oversized_frame_is_dropped_not_stored() {
        let mut ring = FrameRing::new(100);
        assert!(!ring.push(frame(1, 101, 0)));
        assert!(ring.is_empty());
        assert_eq!(ring.bytes(), 0);
    }

    #[test]
    fn nearest_finds_the_frame_the_model_saw() {
        let mut ring = FrameRing::new(10_000);
        ring.push(frame(1, 100, 1_000));
        ring.push(frame(2, 100, 1_100));
        ring.push(frame(3, 100, 3_000));
        assert_eq!(ring.nearest(1_090).unwrap().seq, 2);
        assert_eq!(ring.nearest(2_600).unwrap().seq, 3);
    }

    /// Descending left-to-right ramp: dHash records "left brighter than
    /// right", so this image hashes to 64 ones.
    fn gradient(w: usize, _h: usize, shift: u8) -> Vec<u8> {
        (0..w * _h)
            .map(|i| 255u8 - (((i % w) as u32 * 255 / w as u32) as u8).saturating_sub(shift))
            .collect()
    }

    /// A clearly different layout: vertical brightness bands instead of a
    /// horizontal ramp, so the dHash must move many bits.
    fn vertical_gradient(w: usize, h: usize) -> Vec<u8> {
        (0..w * h)
            .map(|i| ((i / w) as u32 * 255 / h as u32) as u8)
            .collect()
    }

    #[test]
    fn identical_screens_hash_identically() {
        let img = gradient(90, 80, 0);
        let a = dhash64(&img, 90, 80);
        let b = dhash64(&img, 90, 80);
        assert_eq!(a, b);
        assert_eq!(hamming(a, b), 0);
    }

    #[test]
    fn inverted_screen_flips_the_hash() {
        let img: Vec<u8> = gradient(90, 80, 0).into_iter().map(|v| 255 - v).collect();
        let a = dhash64(&gradient(90, 80, 0), 90, 80);
        let b = dhash64(&img, 90, 80);
        assert_ne!(a, b);
        assert!(hamming(a, b) > 8, "inversion should move many bits");
    }

    #[test]
    fn tiny_images_are_safe() {
        assert_eq!(dhash64(&[1, 2, 3], 3, 1), 0);
        assert_eq!(dhash64(&[], 0, 0), 0);
    }

    #[test]
    fn gate_uploads_first_then_skips_identical() {
        let mut gate = ChangeGate::new(6, 1_000);
        let h = dhash64(&gradient(90, 80, 0), 90, 80);
        assert_eq!(gate.observe(h, 0, false), GateDecision::Upload { distance: 64 });
        assert_eq!(gate.observe(h, 2_000, false), GateDecision::Skip { distance: 0 });
    }

    #[test]
    fn gate_uploads_meaningful_change_after_interval() {
        let mut gate = ChangeGate::new(6, 1_000);
        let a = dhash64(&gradient(90, 80, 0), 90, 80);
        let b = dhash64(&vertical_gradient(90, 80), 90, 80);
        gate.observe(a, 0, false);
        // Distance is large, but the interval has not elapsed.
        match gate.observe(b, 500, false) {
            GateDecision::Skip { distance } => assert!(distance > 6),
            other => panic!("expected skip, got {other:?}"),
        }
        match gate.observe(b, 1_500, false) {
            GateDecision::Upload { .. } => {}
            other => panic!("expected upload, got {other:?}"),
        }
    }

    #[test]
    fn forced_uploads_bypass_distance_and_interval() {
        let mut gate = ChangeGate::new(64, 10_000);
        let h = dhash64(&gradient(90, 80, 0), 90, 80);
        gate.observe(h, 0, false);
        assert!(matches!(gate.observe(h, 5, true), GateDecision::Upload { .. }));
        assert_eq!(gate.last_hash(), Some(h));
    }

    #[test]
    fn zero_budget_ring_drops_everything_and_gate_handles_wraparound() {
        let mut ring = FrameRing::new(0);
        assert!(!ring.push(frame(1, 0, 0)));
        assert!(ring.is_empty());
        let mut gate = ChangeGate::new(6, 1_000);
        let h = dhash64(&gradient(90, 80, 0), 90, 80);
        gate.observe(h, u64::MAX, false);
        assert!(matches!(gate.observe(h, 0, false), GateDecision::Skip { .. }));
    }

    #[test]
    fn invalid_buffers_hash_to_zero_and_quality_is_clamped() {
        assert_eq!(dhash64(&[0u8; 10], 9, 8), 0);
        assert_eq!(dhash64(&[0u8; 100], 10, 5), 0);
        assert!(adaptive_quality(0, 0, false) <= MAX_QUALITY);
        assert!(adaptive_quality(8_000, 8_000, true) >= MIN_QUALITY);
    }

    #[test]
    fn capture_target_round_trips() {
        let spec = CaptureSpec {
            target: CaptureTarget::Region(Rect::new(1.0, 2.0, 3.0, 4.0)),
            long_edge: 1024,
            quality: 60,
        };
        let json = serde_json::to_string(&spec).unwrap();
        let back: CaptureSpec = serde_json::from_str(&json).unwrap();
        assert_eq!(back, spec);
    }
}


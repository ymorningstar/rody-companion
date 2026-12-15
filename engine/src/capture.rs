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
        if frame.jpeg.len() > self.budget_bytes {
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

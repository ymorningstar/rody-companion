//! Synthetic-input tagging and the physical human-presence detector.
//!
//! Rody paints every injected event with [`RODY_SYNTHETIC_TAG`] in
//! `dwExtraInfo`. Anything the low-level hooks see *without* that tag is a
//! human, and a human moving the mouse or typing while Rody acts means Rody
//! must stop — immediately and without asking first.
//!
//! The detector itself is pure: the shell hands it raw hook events (already
//! carrying `dwExtraInfo`) and it answers with `Some(YieldTrigger)` the first
//! time a human signal crosses a threshold. It then stays quiet until the human
//! has been idle for [`QUIET_MS`], so one long mouse gesture yields once.

/// Marker written into `MSLLHOOKSTRUCT.dwExtraInfo` / `KEYBDINPUT.dwExtraInfo`
/// for every event Rody synthesises. The ASCII reads `RODY_SYN`.
pub const RODY_SYNTHETIC_TAG: u64 = 0x524F44_595F5359;

/// Consecutive physical mouse travel (px) that counts as "the user took over".
pub const YIELD_DISPLACEMENT_PX: f64 = 24.0;

/// Human quiet time before the detector re-arms (ms).
pub const QUIET_MS: u64 = 750;

/// Keys that on their own say nothing about intent (modifier held down while
/// reading) and must not trigger a yield.
const MODIFIER_VKS: [u16; 8] = [0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2];

/// What the hook observed.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum RawEventKind {
    MouseMove { x: f64, y: f64 },
    MouseDown { x: f64, y: f64 },
    MouseUp { x: f64, y: f64 },
    Wheel,
    KeyDown { vk: u16 },
    KeyUp { vk: u16 },
}

/// One raw event from `WH_MOUSE_LL` / `WH_KEYBOARD_LL`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RawInputEvent {
    pub kind: RawEventKind,
    pub extra_info: u64,
    pub at_ms: u64,
}

impl RawInputEvent {
    pub fn is_synthetic(&self) -> bool {
        self.extra_info == RODY_SYNTHETIC_TAG
    }
}

/// Why a run must pause.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum YieldReason {
    /// The physical mouse moved far enough.
    MouseMovement,
    /// A physical (untagged) key went down.
    KeyStroke,
}

/// What the executor is told to do.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct YieldTrigger {
    pub reason: YieldReason,
    pub displacement_px: f64,
    pub at_ms: u64,
}

/// Stateful detector. Feed it every hook event while automation runs.
#[derive(Debug, Clone)]
pub struct HumanPresenceDetector {
    last_point: Option<(f64, f64)>,
    travelled: f64,
    last_human_ms: u64,
    /// Set once a trigger fired; cleared after [`QUIET_MS`] without humans.
    latched: bool,
    enabled: bool,
}

impl Default for HumanPresenceDetector {
    fn default() -> Self {
        Self::new()
    }
}

impl HumanPresenceDetector {
    pub fn new() -> Self {
        Self {
            last_point: None,
            travelled: 0.0,
            last_human_ms: 0,
            latched: false,
            // Presence starts dormant: moving the mouse while Rody is idle must
            // never emit a yield. The shell enables it only for an active run.
            enabled: false,
        }
    }

    /// Automation start/stop. Disabling clears all state so a later run starts
    /// clean.
    pub fn set_enabled(&mut self, enabled: bool) {
        self.enabled = enabled;
        self.reset();
    }

    pub fn reset(&mut self) {
        self.last_point = None;
        self.travelled = 0.0;
        self.latched = false;
    }

    pub fn is_latched(&self) -> bool {
        self.latched
    }

    /// Observe one event. Returns a trigger exactly once per human gesture.
    pub fn observe(&mut self, ev: RawInputEvent) -> Option<YieldTrigger> {
        if !self.enabled {
            return None;
        }

        // Re-arm after the human has been quiet long enough.
        if self.latched && ev.at_ms.saturating_sub(self.last_human_ms) >= QUIET_MS {
            self.latched = false;
            self.travelled = 0.0;
            self.last_point = None;
        }

        if ev.is_synthetic() {
            // Rody's own events never count as presence, and they must not
            // break the chain of a human drag that Rody is interleaved with.
            return None;
        }

        // Untagged key press: instant yield, except for bare modifiers.
        if let RawEventKind::KeyDown { vk } = ev.kind {
            if MODIFIER_VKS.contains(&vk) {
                self.last_human_ms = ev.at_ms;
                return None;
            }
            self.last_human_ms = ev.at_ms;
            if self.latched {
                return None;
            }
            self.latched = true;
            return Some(YieldTrigger {
                reason: YieldReason::KeyStroke,
                displacement_px: self.travelled,
                at_ms: ev.at_ms,
            });
        }

        // Untagged mouse: accumulate displacement.
        let point = match ev.kind {
            RawEventKind::MouseMove { x, y }
            | RawEventKind::MouseDown { x, y }
            | RawEventKind::MouseUp { x, y } => Some((x, y)),
            _ => None,
        };
        if let Some((x, y)) = point {
            self.last_human_ms = ev.at_ms;
            if let Some((px, py)) = self.last_point {
                let (dx, dy) = (x - px, y - py);
                self.travelled += (dx * dx + dy * dy).sqrt();
            }
            self.last_point = Some((x, y));

            if !self.latched && self.travelled >= YIELD_DISPLACEMENT_PX {
                self.latched = true;
                let trigger = YieldTrigger {
                    reason: YieldReason::MouseMovement,
                    displacement_px: self.travelled,
                    at_ms: ev.at_ms,
                };
                self.travelled = 0.0;
                return Some(trigger);
            }
        }
        None
    }
}

/// Tag an `INPUT` structure's `dwExtraInfo`. Kept as a function so the shell
/// cannot forget the constant at a call site.
pub fn tag_extra_info() -> u64 {
    RODY_SYNTHETIC_TAG
}

#[cfg(test)]
mod tests {
    fn enabled() -> HumanPresenceDetector {
        let mut detector = HumanPresenceDetector::default();
        detector.set_enabled(true);
        detector
    }

    #[test]
    fn presence_detector_starts_disabled() {
        let mut d = HumanPresenceDetector::new();
        assert!(d.observe(human_key(0x41, 0)).is_none());
        assert!(d.observe(human_mouse(0.0, 0.0, 1)).is_none());
        d.set_enabled(true);
        assert!(d.observe(human_key(0x41, 2)).is_some());
    }

    use super::*;

    fn human_mouse(x: f64, y: f64, at: u64) -> RawInputEvent {
        RawInputEvent {
            kind: RawEventKind::MouseMove { x, y },
            extra_info: 0,
            at_ms: at,
        }
    }

    fn synth_mouse(x: f64, y: f64, at: u64) -> RawInputEvent {
        RawInputEvent {
            kind: RawEventKind::MouseMove { x, y },
            extra_info: RODY_SYNTHETIC_TAG,
            at_ms: at,
        }
    }

    fn human_key(vk: u16, at: u64) -> RawInputEvent {
        RawInputEvent {
            kind: RawEventKind::KeyDown { vk },
            extra_info: 0,
            at_ms: at,
        }
    }

    #[test]
    fn tag_is_nonzero_and_stable() {
        assert_eq!(RODY_SYNTHETIC_TAG, 0x524F44_595F5359);
        assert_eq!(tag_extra_info(), RODY_SYNTHETIC_TAG);
        assert_ne!(RODY_SYNTHETIC_TAG, 0);
    }

    #[test]
    fn synthetic_events_never_yield() {
        let mut d = enabled();
        let mut x = 0.0;
        for i in 0..100 {
            x += 10.0;
            assert!(d.observe(synth_mouse(x, 0.0, i)).is_none());
        }
        assert!(!d.is_latched());
    }

    #[test]
    fn small_human_jitter_does_not_yield() {
        let mut d = enabled();
        d.observe(human_mouse(100.0, 100.0, 0));
        assert!(d.observe(human_mouse(105.0, 100.0, 50)).is_none());
        assert!(d.observe(human_mouse(108.0, 101.0, 80)).is_none());
        assert!(!d.is_latched());
    }

    #[test]
    fn real_mouse_travel_yields_once() {
        let mut d = enabled();
        d.observe(human_mouse(100.0, 100.0, 0));
        let trigger = d
            .observe(human_mouse(130.0, 100.0, 40))
            .expect("30 px of travel crosses the 24 px threshold");
        assert_eq!(trigger.reason, YieldReason::MouseMovement);
        assert!(trigger.displacement_px >= YIELD_DISPLACEMENT_PX);
        // Continuing the same gesture must not fire again.
        assert!(d.observe(human_mouse(200.0, 100.0, 60)).is_none());
        assert!(d.is_latched());
    }

    #[test]
    fn untagged_keyboard_yields_instantly() {
        let mut d = enabled();
        let t = d.observe(human_key(0x41, 5)).expect("plain A key");
        assert_eq!(t.reason, YieldReason::KeyStroke);
        assert_eq!(t.at_ms, 5);
    }

    #[test]
    fn modifier_alone_does_not_yield() {
        for vk in [0x10u16, 0x11, 0x12, 0x5B, 0xA0, 0xA1, 0xA2] {
            let mut d = enabled();
            assert!(d.observe(human_key(vk, 1)).is_none(), "vk {vk:#x}");
            assert!(!d.is_latched());
        }
        // But the letter pressed *with* the modifier does.
        let mut d = enabled();
        assert!(d.observe(human_key(0x11, 1)).is_none());
        assert!(d.observe(human_key(0x43, 2)).is_some());
    }

    #[test]
    fn rearms_after_human_quiet_period() {
        let mut d = enabled();
        assert!(d.observe(human_key(0x41, 0)).is_some());
        assert!(
            d.observe(human_key(0x43, QUIET_MS + 10)).is_some(),
            "human returned after a quiet gap"
        );
    }

    #[test]
    fn human_activity_refreshes_the_quiet_window() {
        let mut d = enabled();
        assert!(d.observe(human_key(0x41, 0)).is_some());
        // Still typing during the pause: no second yield, and the quiet clock
        // restarts from the latest human event.
        assert!(d.observe(human_key(0x42, QUIET_MS - 1)).is_none());
        assert!(d.observe(human_key(0x43, QUIET_MS + 100)).is_none());
        assert!(d.observe(human_key(0x44, 2 * QUIET_MS + 200)).is_some());
    }

    #[test]
    fn disabled_detector_ignores_everything() {
        let mut d = enabled();
        d.set_enabled(false);
        assert!(d.observe(human_key(0x41, 0)).is_none());
        assert!(d.observe(human_mouse(0.0, 0.0, 1)).is_none());
        assert!(d.observe(human_mouse(500.0, 500.0, 2)).is_none());
        d.set_enabled(true);
        assert!(d.observe(human_key(0x41, 3)).is_some());
    }

    #[test]
    fn synthetic_interleaving_does_not_break_human_travel() {
        let mut d = enabled();
        d.observe(human_mouse(100.0, 100.0, 0));
        d.observe(synth_mouse(600.0, 600.0, 10));
        // Human drag continues from 100 → 130; the synthetic jump to (600,600)
        // must not be counted as travel.
        let t = d.observe(human_mouse(130.0, 100.0, 20)).unwrap();
        assert!((t.displacement_px - 30.0).abs() < 1e-9);
        assert!(d.observe(synth_mouse(900.0, 900.0, 30)).is_none());
    }
}

//! Layout-safe text injection planning for Win32 `SendInput`.
//!
//! Everything runs through `KEYEVENTF_UNICODE`, so Arabic and English type into
//! any active layout without depending on the current kbd state. Newlines and
//! tabs are sent as virtual keys because many Win32 controls ignore a Unicode
//! `\n`.

use serde::{Deserialize, Serialize};

/// `KEYEVENTF_UNICODE`
pub const KEYEVENTF_UNICODE: u32 = 0x0004;
/// `KEYEVENTF_KEYUP`
pub const KEYEVENTF_KEYUP: u32 = 0x0002;

/// Maximum UTF-16 code units per `SendInput` batch. Small enough that `Esc`
/// lands between batches during an abort.
pub const CHUNK_UNITS: usize = 64;

/// One `KEYBDINPUT`-shaped event, OS-independent.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct KeyEvent {
    pub vk: u16,
    pub scan: u16,
    pub flags: u32,
}

/// A complete typing plan.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TypingPlan {
    /// Batches of events; each batch is one `SendInput` call.
    pub batches: Vec<Vec<KeyEvent>>,
    /// UTF-16 code units that will be injected (virtual keys count as 1).
    pub units: usize,
    /// Estimated wall-clock duration at the requested speed.
    pub estimated_ms: u64,
}

impl TypingPlan {
    pub fn is_empty(&self) -> bool {
        self.batches.iter().all(|b| b.is_empty())
    }
}

/// Plan the injection of `text` at `chars_per_second`.
///
/// Invariants (tested):
/// - Concatenating the printable events reproduces `text` exactly.
/// - A surrogate pair is never split across batches.
/// - No batch exceeds [`CHUNK_UNITS`] UTF-16 units.
pub fn plan_typing(text: &str, chars_per_second: u32) -> TypingPlan {
    let cps = chars_per_second.max(1) as u64;
    let mut batches: Vec<Vec<KeyEvent>> = Vec::new();
    let mut current: Vec<KeyEvent> = Vec::new();
    let mut current_units: usize = 0;
    let mut total_units: usize = 0;

    let mut buf = [0u16; 2];
    for ch in text.chars() {
        // Newline/tab: virtual keys.
        let events: Vec<KeyEvent> = match ch {
            '\n' => {
                let vk = 0x0D;
                vec![
                    KeyEvent { vk, scan: 0, flags: 0 },
                    KeyEvent { vk, scan: 0, flags: KEYEVENTF_KEYUP },
                ]
            }
            '\t' => {
                let vk = 0x09;
                vec![
                    KeyEvent { vk, scan: 0, flags: 0 },
                    KeyEvent { vk, scan: 0, flags: KEYEVENTF_KEYUP },
                ]
            }
            '\r' => continue,
            _ => {
                let encoded = ch.encode_utf16(&mut buf);
                let events: Vec<KeyEvent> = encoded
                    .iter()
                    .map(|&unit| KeyEvent {
                        vk: 0,
                        scan: unit,
                        flags: KEYEVENTF_UNICODE,
                    })
                    .collect();
                // A surrogate pair is 2 units and must land in one batch, so
                // the whole encoded char is measured before appending.
                let units = events.len();
                if current_units + units > CHUNK_UNITS && !current.is_empty() {
                    batches.push(std::mem::take(&mut current));
                    current_units = 0;
                }
                current.extend(events);
                current_units += units;
                total_units += units;
                continue;
            }
        };

        if current_units + 1 > CHUNK_UNITS && !current.is_empty() {
            batches.push(std::mem::take(&mut current));
            current_units = 0;
        }
        current.extend(events);
        current_units += 1;
        total_units += 1;
    }

    if !current.is_empty() {
        batches.push(current);
    }

    let estimated_ms = ((total_units as f64 / cps as f64) * 1000.0).round() as u64
        + batches.len().saturating_sub(1) as u64 * 2;

    TypingPlan {
        batches,
        units: total_units,
        estimated_ms,
    }
}

/// Reconstruct the injected text from a plan — used by tests and by the HUD's
/// confirmation card to show exactly what will be typed.
pub fn reconstruct(plan: &TypingPlan) -> String {
    let mut out: Vec<u16> = Vec::new();
    for batch in &plan.batches {
        for ev in batch {
            if ev.flags & KEYEVENTF_KEYUP != 0 {
                continue;
            }
            if ev.flags & KEYEVENTF_UNICODE != 0 {
                out.push(ev.scan);
            } else if ev.vk == 0x0D {
                out.push(b'\n' as u16);
            } else if ev.vk == 0x09 {
                out.push(b'\t' as u16);
            }
        }
    }
    String::from_utf16_lossy(&out)
}

/// True when the text contains anything a layout-aware VK writer could mangle:
/// non-ASCII, control characters, or a mixture of scripts.
pub fn needs_unicode(text: &str) -> bool {
    text.chars().any(|c| !c.is_ascii() || c.is_control())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn batch_units(batch: &[KeyEvent]) -> usize {
        batch.iter().filter(|e| e.flags & KEYEVENTF_KEYUP == 0).count()
    }

    #[test]
    fn empty_text_plans_nothing() {
        let plan = plan_typing("", 40);
        assert!(plan.is_empty());
        assert_eq!(plan.units, 0);
        assert_eq!(reconstruct(&plan), "");
    }

    #[test]
    fn latin_round_trips_exactly() {
        let text = "Hello, Rody! 42 / 100%";
        let plan = plan_typing(text, 40);
        assert_eq!(reconstruct(&plan), text);
        assert_eq!(plan.units, text.chars().count());
    }

    #[test]
    fn arabic_round_trips_with_diacritics_and_digits() {
        let text = "يا رودي، افتحلي جوجل واكتب: البحث عن \"أسعار الذهب\" ١٤٤٧";
        let plan = plan_typing(text, 40);
        assert_eq!(reconstruct(&plan), text);
        assert!(needs_unicode(text));
    }

    #[test]
    fn surrogate_pairs_never_split_across_batches() {
        // 63 ASCII chars then an emoji: the pair must not straddle the 64-unit cap.
        let text = format!("{}🚀tail", "x".repeat(63));
        let plan = plan_typing(&text, 40);
        assert_eq!(reconstruct(&plan), text);
        for batch in &plan.batches {
            let units = batch_units(batch);
            assert!(units <= CHUNK_UNITS);
            // Count unpaired surrogates with a manual walk.
            let mut highs = 0;
            for ev in batch.iter().filter(|e| e.flags & KEYEVENTF_UNICODE != 0) {
                let u = ev.scan;
                if (0xD800..0xDC00).contains(&u) {
                    highs += 1;
                } else if (0xDC00..0xE000).contains(&u) {
                    highs -= 1;
                }
                // A low surrogate without its high is the failure mode.
                assert!(!(highs < 0));
            }
            assert_eq!(highs, 0, "no unpaired high surrogate in a batch");
        }
    }

    #[test]
    fn long_text_is_chunked_within_limit() {
        let text = "a".repeat(200);
        let plan = plan_typing(&text, 40);
        assert_eq!(plan.batches.len(), 4); // 64, 64, 64, 8
        assert_eq!(plan.units, 200);
        for b in &plan.batches {
            assert!(batch_units(b) <= CHUNK_UNITS);
        }
        assert_eq!(reconstruct(&plan), text);
    }

    #[test]
    fn newline_becomes_enter_keys() {
        let plan = plan_typing("line1\nline2", 40);
        assert_eq!(reconstruct(&plan), "line1\nline2");
        let enters = plan
            .batches
            .iter()
            .flatten()
            .filter(|e| e.vk == 0x0D && e.flags & KEYEVENTF_KEYUP == 0)
            .count();
        assert_eq!(enters, 1);
    }

    #[test]
    fn estimate_respects_speed() {
        let plan = plan_typing(&"a".repeat(40), 40);
        assert_eq!(plan.estimated_ms, 1000); // one batch, 40 units @ 40 cps
        let slow = plan_typing(&"a".repeat(40), 10);
        assert_eq!(slow.estimated_ms, 4000);
    }

    #[test]
    fn ascii_detection() {
        assert!(!needs_unicode("plain ascii 123"));
        assert!(needs_unicode("مرحبا"));
        assert!(needs_unicode("line\nbreak"));
        assert!(needs_unicode("emoji 🚀"));
    }
}

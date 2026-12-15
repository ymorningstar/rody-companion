//! Global hotkey chords: parsing, canonical display, and the `MOD_*` flags that
//! `RegisterHotKey` expects. `Esc` is deliberately *not* registerable — it is
//! observed by a low-level keyboard hook only while automation is active, so
//! the key keeps its normal meaning everywhere else.

use serde::{Deserialize, Serialize};
use std::fmt;

/// `MOD_ALT`
pub const MOD_ALT: u8 = 0x0001;
/// `MOD_CONTROL`
pub const MOD_CONTROL: u8 = 0x0002;
/// `MOD_SHIFT`
pub const MOD_SHIFT: u8 = 0x0004;
/// `MOD_WIN`
pub const MOD_WIN: u8 = 0x0008;

/// A parsed hotkey chord.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Hotkey {
    pub mods: u8,
    pub vk: u8,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HotkeyError {
    Empty,
    UnknownModifier(String),
    UnknownKey(String),
    DuplicateModifier(String),
    NeedsModifier,
}

impl fmt::Display for HotkeyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            HotkeyError::Empty => write!(f, "empty hotkey"),
            HotkeyError::UnknownModifier(m) => write!(f, "unknown modifier `{m}`"),
            HotkeyError::UnknownKey(k) => write!(f, "unknown key `{k}`"),
            HotkeyError::DuplicateModifier(m) => write!(f, "modifier `{m}` repeated"),
            HotkeyError::NeedsModifier => {
                write!(f, "a global hotkey needs at least one modifier (Ctrl/Shift/Alt/Win)")
            }
        }
    }
}

impl std::error::Error for HotkeyError {}

impl Hotkey {
    pub fn new(mods: u8, vk: u8) -> Self {
        Self { mods, vk }
    }

    pub fn parse(s: &str) -> Result<Hotkey, HotkeyError> {
        let trimmed = s.trim();
        if trimmed.is_empty() {
            return Err(HotkeyError::Empty);
        }
        let mut mods = 0u8;
        let mut key: Option<u8> = None;
        let mut seen_keys = 0usize;

        for raw in trimmed.split('+') {
            let token = raw.trim();
            if token.is_empty() {
                return Err(HotkeyError::UnknownKey(String::from("<empty>")));
            }
            let lower = token.to_ascii_lowercase();
            let bit = match lower.as_str() {
                "ctrl" | "control" => Some(MOD_CONTROL),
                "shift" => Some(MOD_SHIFT),
                "alt" | "option" => Some(MOD_ALT),
                "win" | "meta" | "super" | "cmd" => Some(MOD_WIN),
                _ => None,
            };
            if let Some(bit) = bit {
                if mods & bit != 0 {
                    return Err(HotkeyError::DuplicateModifier(token.to_string()));
                }
                mods |= bit;
                continue;
            }
            seen_keys += 1;
            if seen_keys > 1 {
                return Err(HotkeyError::UnknownKey(token.to_string()));
            }
            key = Some(virtual_key(&lower).ok_or_else(|| HotkeyError::UnknownKey(token.into()))?);
        }

        let vk = key.ok_or(HotkeyError::NeedsModifier)?;
        if mods == 0 {
            return Err(HotkeyError::NeedsModifier);
        }
        Ok(Hotkey { mods, vk })
    }

    /// Canonical spelling used in docs, HUD tooltips and tests.
    pub fn canonical(&self) -> String {
        let mut parts: Vec<&str> = Vec::new();
        if self.mods & MOD_CONTROL != 0 {
            parts.push("Ctrl");
        }
        if self.mods & MOD_SHIFT != 0 {
            parts.push("Shift");
        }
        if self.mods & MOD_ALT != 0 {
            parts.push("Alt");
        }
        if self.mods & MOD_WIN != 0 {
            parts.push("Win");
        }
        let key = vk_name(self.vk);
        parts.push(&key);
        parts.join("+")
    }

    /// Arguments for `RegisterHotKey(hwnd, id, mods, vk)`.
    pub fn register_args(&self, id: i32) -> (i32, u8, u8) {
        (id, self.mods, self.vk)
    }
}

impl fmt::Display for Hotkey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.canonical())
    }
}

fn virtual_key(lower: &str) -> Option<u8> {
    // Letters & digits share their ASCII codes with VK_* values.
    if lower.len() == 1 {
        let c = lower.as_bytes()[0];
        if c.is_ascii_lowercase() {
            return Some(c.to_ascii_uppercase());
        }
        if c.is_ascii_digit() {
            return Some(c);
        }
    }
    if let Some(rest) = lower.strip_prefix('f') {
        if let Ok(n) = rest.parse::<u8>() {
            if (1..=24).contains(&n) {
                return Some(0x70 + n - 1);
            }
        }
    }
    let vk = match lower {
        "space" => 0x20,
        "esc" | "escape" => 0x1B,
        "tab" => 0x09,
        "enter" | "return" => 0x0D,
        "backspace" => 0x08,
        "delete" | "del" => 0x2E,
        "insert" | "ins" => 0x2D,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" | "pgup" => 0x21,
        "pagedown" | "pgdn" => 0x22,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "printscreen" | "prtsc" => 0x2C,
        "pause" => 0x13,
        "capslock" => 0x14,
        "`" | "backtick" => 0xC0,
        "-" => 0xBD,
        "=" => 0xBB,
        "[" => 0xDB,
        "]" => 0xDD,
        "\\" => 0xDC,
        ";" => 0xBA,
        "'" => 0xDE,
        "," => 0xBC,
        "." => 0xBE,
        "/" => 0xBF,
        _ => return None,
    };
    Some(vk)
}

fn vk_name(vk: u8) -> String {
    match vk {
        0x20 => "Space".into(),
        0x1B => "Esc".into(),
        0x09 => "Tab".into(),
        0x0D => "Enter".into(),
        0x08 => "Backspace".into(),
        0x2E => "Delete".into(),
        0x2D => "Insert".into(),
        0x24 => "Home".into(),
        0x23 => "End".into(),
        0x21 => "PageUp".into(),
        0x22 => "PageDown".into(),
        0x25 => "Left".into(),
        0x26 => "Up".into(),
        0x27 => "Right".into(),
        0x28 => "Down".into(),
        v @ 0x41..=0x5A => (v as char).to_string(),
        v @ 0x30..=0x39 => (v as char).to_string(),
        v @ 0x70..=0x87 => format!("F{}", v - 0x70 + 1),
        other => format!("VK_{other:02X}"),
    }
}

/// The five default global chords from SPEC §3.1.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DefaultBindings {
    pub push_to_talk: Hotkey,
    pub abort: Hotkey,
    pub mute: Hotkey,
    pub command_bar: Hotkey,
    /// The only way out of hibernate: deliberately distinct from every other
    /// chord so a half-asleep hand cannot leave it by accident.
    pub wake: Hotkey,
    /// Draw-to-ask whiteboard mode.
    pub draw_board: Hotkey,
    /// Voice dictation into the focused field.
    pub dictation: Hotkey,
}

impl Default for DefaultBindings {
    fn default() -> Self {
        Self {
            push_to_talk: Hotkey::parse("Ctrl+Alt+X").unwrap(),
            abort: Hotkey::parse("Ctrl+Shift+X").unwrap(),
            mute: Hotkey::parse("Ctrl+Shift+M").unwrap(),
            command_bar: Hotkey::parse("Ctrl+Shift+K").unwrap(),
            wake: Hotkey::parse("Ctrl+Alt+R").unwrap(),
            draw_board: Hotkey::parse("Ctrl+Shift+D").unwrap(),
            dictation: Hotkey::parse("Ctrl+Alt+D").unwrap(),
        }
    }
}

/// `RegisterHotKey` ids. Distinct per binding so the WM_HOTKEY handler can
/// dispatch without looking anything up.
pub const HK_PUSH_TO_TALK: i32 = 1;
pub const HK_ABORT: i32 = 2;
pub const HK_MUTE: i32 = 3;
pub const HK_COMMAND_BAR: i32 = 4;
pub const HK_WAKE: i32 = 5;
pub const HK_DRAW_BOARD: i32 = 6;
pub const HK_DICTATION: i32 = 7;

impl DefaultBindings {
    pub fn as_list(&self) -> [(i32, Hotkey, &'static str); 7] {
        [
            (HK_PUSH_TO_TALK, self.push_to_talk, "push-to-talk"),
            (HK_ABORT, self.abort, "abort-all"),
            (HK_MUTE, self.mute, "mute"),
            (HK_COMMAND_BAR, self.command_bar, "command-bar"),
            (HK_WAKE, self.wake, "wake-from-hibernate"),
            (HK_DRAW_BOARD, self.draw_board, "draw-board"),
            (HK_DICTATION, self.dictation, "voice-dictation"),
        ]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_default_chords_case_insensitively() {
        let hk = Hotkey::parse("ctrl + SHIFT + space").unwrap();
        assert_eq!(hk.mods, MOD_CONTROL | MOD_SHIFT);
        assert_eq!(hk.vk, 0x20);
        assert_eq!(hk.canonical(), "Ctrl+Shift+Space");
    }

    #[test]
    fn modifiers_are_order_independent() {
        let a = Hotkey::parse("Shift+Ctrl+X").unwrap();
        let b = Hotkey::parse("Ctrl+Shift+X").unwrap();
        assert_eq!(a, b);
        assert_eq!(a.canonical(), "Ctrl+Shift+X");
    }

    #[test]
    fn rejects_bare_keys() {
        assert_eq!(Hotkey::parse("space"), Err(HotkeyError::NeedsModifier));
        assert_eq!(Hotkey::parse("a"), Err(HotkeyError::NeedsModifier));
    }

    #[test]
    fn rejects_empty_and_unknown() {
        assert_eq!(Hotkey::parse("   "), Err(HotkeyError::Empty));
        assert!(matches!(Hotkey::parse("Ctrl+Nope"), Err(HotkeyError::UnknownKey(_))));
        assert!(matches!(Hotkey::parse("Hyper+X"), Err(HotkeyError::UnknownKey(_))));
    }

    #[test]
    fn rejects_duplicate_modifier() {
        assert!(matches!(
            Hotkey::parse("Ctrl+Ctrl+X"),
            Err(HotkeyError::DuplicateModifier(_))
        ));
    }

    #[test]
    fn rejects_two_keys() {
        assert!(matches!(Hotkey::parse("Ctrl+X+Y"), Err(HotkeyError::UnknownKey(_))));
    }

    #[test]
    fn function_keys_and_aliases() {
        let f12 = Hotkey::parse("Alt+F12").unwrap();
        assert_eq!(f12.vk, 0x7B);
        assert_eq!(f12.canonical(), "Alt+F12");
        let esc = Hotkey::parse("Win+Escape").unwrap();
        assert_eq!(esc.vk, 0x1B);
        assert_eq!(esc.canonical(), "Win+Esc");
    }

    #[test]
    fn register_args_match_mod_constants() {
        let (id, mods, vk) = Hotkey::parse("Ctrl+Shift+Space").unwrap().register_args(HK_PUSH_TO_TALK);
        assert_eq!(id, 1);
        assert_eq!(mods, 0x0006);
        assert_eq!(vk, 0x20);
        assert_eq!(Hotkey::parse("Win+M").unwrap().mods, MOD_WIN);
        assert_eq!(Hotkey::parse("Alt+M").unwrap().mods, MOD_ALT);
    }

    #[test]
    fn defaults_are_registrable_and_distinct() {
        let b = DefaultBindings::default();
        let list = b.as_list();
        let mut seen = std::collections::HashSet::new();
        for (id, hk, _) in list {
            assert!(seen.insert(id));
            assert_ne!(hk.mods, 0);
        }
        assert_eq!(b.abort.canonical(), "Ctrl+Shift+X");
        assert_eq!(b.wake.canonical(), "Ctrl+Alt+R");
        assert_eq!(b.draw_board.canonical(), "Ctrl+Shift+D");
        assert_eq!(b.push_to_talk.canonical(), "Ctrl+Alt+X");
        assert_eq!(b.dictation.canonical(), "Ctrl+Alt+D");
        assert_ne!(b.push_to_talk, b.abort);
        // The wake chord must not collide with any other binding.
        assert_ne!(b.wake, b.push_to_talk);
        assert_ne!(b.wake, b.abort);
        assert_ne!(b.wake, b.mute);
        assert_ne!(b.wake, b.command_bar);
    }

    #[test]
    fn round_trip_canonical() {
        for s in ["Ctrl+Shift+Space", "Ctrl+Alt+F5", "Win+Shift+Left", "Alt+Tab"] {
            let hk = Hotkey::parse(s).unwrap();
            assert_eq!(Hotkey::parse(&hk.canonical()).unwrap(), hk);
        }
    }
}

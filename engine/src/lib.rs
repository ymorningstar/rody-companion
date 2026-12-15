//! `rody-engine` — everything OS-adjacent in Rody that can be reasoned about
//! without touching the operating system.
//!
//! The Tauri shell (Engine A) keeps only the thin Win32 bindings; the decisions
//! they make — which orb state is legal next, which pixels accept clicks, how a
//! hotkey chord maps to a virtual key, how Arabic text is chunked for
//! `SendInput`, whether a focused window must be blindfolded — live here so they
//! are covered by fast, deterministic tests.

pub mod capture;
pub mod geometry;
pub mod hotkeys;
pub mod orb;
pub mod privacy;
pub mod synthetic;
pub mod protocol;
pub mod typing;

pub use geometry::{Point, Rect};
pub use orb::{OrbMachine, OrbState, TransitionError};

/// Wire protocol version. Bumped only on breaking envelope changes.
pub const PROTOCOL_VERSION: u8 = 1;

/// Default localhost port for the Engine A ↔ Engine B bus.
pub const DEFAULT_BUS_PORT: u16 = 7431;

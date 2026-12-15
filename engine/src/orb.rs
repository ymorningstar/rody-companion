//! Rody's living reactor orb — a closed six-state machine.
//!
//! The HUD may render *only* the state this machine approves. Illegal
//! transitions are rejected (and surfaced as a diagnostic), so a buggy or
//! compromised renderer cannot paint an invented state such as "acting" while
//! nothing is running.

use serde::{Deserialize, Serialize};
use std::fmt;

/// The six orb states.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OrbState {
    /// At rest. Breathing cyan arc. Idle > 90 s, muted, or blindfolded.
    Dormant,
    /// Push-to-talk held or wake-word hit. Live FFT waveform ring.
    Listening,
    /// Request sent, waiting for the first token. Orbital telemetry rings.
    Thinking,
    /// TTS audio playing. Harmonic voice-pulse aura.
    Speaking,
    /// An automation step is executing. Amber reticle + step pill.
    Acting,
    /// The proactive engine fired a suggestion. Comet ripple for 8 s.
    Nudge,
}

impl OrbState {
    pub const ALL: [OrbState; 6] = [
        OrbState::Dormant,
        OrbState::Listening,
        OrbState::Thinking,
        OrbState::Speaking,
        OrbState::Acting,
        OrbState::Nudge,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            OrbState::Dormant => "dormant",
            OrbState::Listening => "listening",
            OrbState::Thinking => "thinking",
            OrbState::Speaking => "speaking",
            OrbState::Acting => "acting",
            OrbState::Nudge => "nudge",
        }
    }

    /// The transition graph from SPEC §2.2, plus self-loops.
    pub fn can_transition(self, next: OrbState) -> bool {
        use OrbState::*;
        if self == next {
            return true;
        }
        match self {
            // The proactive engine may sprout from rest, but nothing may jump
            // from rest straight into acting: automation begins with listening.
            Dormant => matches!(next, Listening | Nudge),
            Listening => matches!(next, Thinking),
            Thinking => matches!(next, Speaking | Acting | Dormant),
            Speaking => matches!(next, Listening | Dormant),
            Acting => matches!(next, Speaking | Listening | Dormant),
            Nudge => matches!(next, Listening | Dormant),
        }
    }

    /// States that represent live activity (idle timers are suspended).
    pub fn is_active(self) -> bool {
        !matches!(self, OrbState::Dormant)
    }
}

impl fmt::Display for OrbState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Why a transition was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TransitionError {
    pub from: OrbState,
    pub to: OrbState,
}

impl fmt::Display for TransitionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "illegal orb transition {} -> {}", self.from, self.to)
    }
}

impl std::error::Error for TransitionError {}

/// Idle decay thresholds.
pub const IDLE_TO_DORMANT_MS: u64 = 90_000;
/// A proactive nudge decays back to dormant after this long.
pub const NUDGE_DECAY_MS: u64 = 8_000;

/// The state machine, with timestamps so decay is testable without sleeping.
#[derive(Debug, Clone)]
pub struct OrbMachine {
    state: OrbState,
    entered_at_ms: u64,
    last_activity_ms: u64,
}

impl Default for OrbMachine {
    fn default() -> Self {
        Self::new(0)
    }
}

impl OrbMachine {
    pub fn new(now_ms: u64) -> Self {
        Self {
            state: OrbState::Dormant,
            entered_at_ms: now_ms,
            last_activity_ms: now_ms,
        }
    }

    pub fn state(&self) -> OrbState {
        self.state
    }

    pub fn entered_at_ms(&self) -> u64 {
        self.entered_at_ms
    }

    /// Note user activity without changing state (keeps idle timer alive).
    pub fn touch(&mut self, now_ms: u64) {
        self.last_activity_ms = now_ms;
    }

    pub fn transition(&mut self, next: OrbState, now_ms: u64) -> Result<(), TransitionError> {
        if !self.state.can_transition(next) {
            return Err(TransitionError {
                from: self.state,
                to: next,
            });
        }
        if next != self.state {
            self.state = next;
            self.entered_at_ms = now_ms;
        }
        if next != OrbState::Dormant {
            self.last_activity_ms = now_ms;
        }
        Ok(())
    }

    /// Convenience: `dormant` regardless of current state is only legal from
    /// states that allow it; callers that must force sleep use [`Self::force_dormant`].
    pub fn try_sleep(&mut self, now_ms: u64) -> bool {
        if self.state.can_transition(OrbState::Dormant) {
            let _ = self.transition(OrbState::Dormant, now_ms);
            true
        } else {
            false
        }
    }

    /// Used by the privacy blindfold and mute hotkey: an immediate, safe stop.
    /// This is the one intentionally unconstrained edge — safety over protocol.
    pub fn force_dormant(&mut self, now_ms: u64) {
        self.state = OrbState::Dormant;
        self.entered_at_ms = now_ms;
        self.last_activity_ms = now_ms;
    }

    /// Advance timers. Returns the (possibly new) state.
    ///
    /// - `nudge` decays to `dormant` after 8 s.
    /// - `dormant` is left alone.
    /// - active states return to `dormant` after 90 s without activity.
    pub fn tick(&mut self, now_ms: u64) -> OrbState {
        match self.state {
            OrbState::Nudge => {
                if now_ms.saturating_sub(self.entered_at_ms) >= NUDGE_DECAY_MS {
                    self.force_dormant(self.entered_at_ms + NUDGE_DECAY_MS);
                }
            }
            OrbState::Dormant => {}
            _ => {
                if now_ms.saturating_sub(self.last_activity_ms) >= IDLE_TO_DORMANT_MS {
                    self.state = OrbState::Dormant;
                    self.entered_at_ms = now_ms;
                    self.last_activity_ms = now_ms;
                }
            }
        }
        self.state
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_state_round_trips_through_serde() {
        for s in OrbState::ALL {
            let json = serde_json::to_string(&s).unwrap();
            let back: OrbState = serde_json::from_str(&json).unwrap();
            assert_eq!(s, back);
        }
    }

    #[test]
    fn happy_path_listen_think_speak() {
        let mut m = OrbMachine::new(0);
        assert_eq!(m.state(), OrbState::Dormant);
        m.transition(OrbState::Listening, 10).unwrap();
        m.transition(OrbState::Thinking, 20).unwrap();
        m.transition(OrbState::Speaking, 30).unwrap();
        m.transition(OrbState::Listening, 40).unwrap();
    }

    #[test]
    fn dormant_cannot_jump_straight_to_acting() {
        let mut m = OrbMachine::new(0);
        let err = m.transition(OrbState::Acting, 1).unwrap_err();
        assert_eq!(err.from, OrbState::Dormant);
        assert_eq!(err.to, OrbState::Acting);
        assert_eq!(m.state(), OrbState::Dormant, "state unchanged on error");
    }

    #[test]
    fn thinking_may_act_or_speak_but_not_listen() {
        let mut m = OrbMachine::new(0);
        m.transition(OrbState::Listening, 1).unwrap();
        m.transition(OrbState::Thinking, 2).unwrap();
        assert!(!m.state().can_transition(OrbState::Listening));
        assert!(m.state().can_transition(OrbState::Acting));
        assert!(m.state().can_transition(OrbState::Speaking));
        assert!(m.state().can_transition(OrbState::Dormant));
    }

    #[test]
    fn nudge_only_goes_to_listening_or_dormant() {
        let n = OrbState::Nudge;
        assert!(n.can_transition(OrbState::Listening));
        assert!(n.can_transition(OrbState::Dormant));
        assert!(!n.can_transition(OrbState::Thinking));
        assert!(!n.can_transition(OrbState::Acting));
    }

    #[test]
    fn self_transitions_are_allowed_and_do_not_reset_timer() {
        let mut m = OrbMachine::new(100);
        m.transition(OrbState::Listening, 200).unwrap();
        m.transition(OrbState::Listening, 300).unwrap();
        assert_eq!(m.entered_at_ms(), 200);
    }

    #[test]
    fn idle_decays_to_dormant_after_90s() {
        let mut m = OrbMachine::new(0);
        m.transition(OrbState::Listening, 0).unwrap();
        assert_eq!(m.tick(IDLE_TO_DORMANT_MS - 1), OrbState::Listening);
        assert_eq!(m.tick(IDLE_TO_DORMANT_MS), OrbState::Dormant);
    }

    #[test]
    fn activity_keeps_it_awake() {
        let mut m = OrbMachine::new(0);
        m.transition(OrbState::Listening, 0).unwrap();
        m.touch(60_000);
        assert_eq!(m.tick(100_000), OrbState::Listening);
    }

    #[test]
    fn nudge_decays_after_8s() {
        let mut m = OrbMachine::new(0);
        // legal entry into nudge is via listening -> thinking? no: nudge is a
        // sibling state reached by force from dormant in the UI service.
        m.force_dormant(0);
        m.state = OrbState::Nudge;
        m.entered_at_ms = 1_000;
        assert_eq!(m.tick(8_999), OrbState::Nudge);
        assert_eq!(m.tick(9_000), OrbState::Dormant);
    }

    #[test]
    fn blindfold_forces_dormant_from_any_state() {
        for s in OrbState::ALL {
            let mut m = OrbMachine::new(0);
            m.state = s;
            m.force_dormant(5);
            assert_eq!(m.state(), OrbState::Dormant);
            assert_eq!(m.entered_at_ms(), 5);
        }
    }

    #[test]
    fn speaking_can_be_interrupted_by_listening() {
        let mut m = OrbMachine::new(0);
        m.transition(OrbState::Listening, 1).unwrap();
        m.transition(OrbState::Thinking, 2).unwrap();
        m.transition(OrbState::Speaking, 3).unwrap();
        m.transition(OrbState::Listening, 4).unwrap();
        assert_eq!(m.state(), OrbState::Listening);
    }

    #[test]
    fn full_graph_is_reachable_from_dormant() {
        use std::collections::HashSet;
        let mut seen: HashSet<OrbState> = HashSet::from([OrbState::Dormant]);
        let mut frontier = vec![OrbState::Dormant];
        while let Some(s) = frontier.pop() {
            for next in OrbState::ALL {
                if s.can_transition(next) && seen.insert(next) {
                    frontier.push(next);
                }
            }
        }
        assert_eq!(seen.len(), 6, "every state reachable via legal edges");
    }

    #[test]
    fn nudge_can_sprout_from_rest() {
        let mut m = OrbMachine::new(0);
        m.transition(OrbState::Nudge, 10).unwrap();
        assert_eq!(m.state(), OrbState::Nudge);
        m.transition(OrbState::Listening, 20).unwrap();
    }
}

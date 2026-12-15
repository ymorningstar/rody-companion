//! The Engine A ↔ Engine B wire protocol.
//!
//! Both sides are tested against `examples/protocol_fixtures.json`; a change
//! that breaks one side fails the other's test suite.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::geometry::{Point, Rect};
use crate::orb::OrbState;

/// Envelope version. Peers refuse differing versions at `hello`.
pub const PROTOCOL_VERSION: u8 = 1;

/// Common envelope. `type` and `payload` are flattened from [`Message`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Envelope {
    pub v: u8,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    pub ts: u64,
    #[serde(flatten)]
    pub msg: Message,
}

impl Envelope {
    pub fn new(ts: u64, msg: Message) -> Self {
        Self {
            v: PROTOCOL_VERSION,
            id: None,
            ts,
            msg,
        }
    }

    pub fn with_id(ts: u64, id: impl Into<String>, msg: Message) -> Self {
        Self {
            v: PROTOCOL_VERSION,
            id: Some(id.into()),
            ts,
            msg,
        }
    }
}

/// Every message Rody's bus carries.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", content = "payload")]
pub enum Message {
    /// Shell → daemon: authenticate and announce the protocol version.
    #[serde(rename = "hello")]
    Hello(Hello),
    /// Daemon → shell: token accepted, session established.
    #[serde(rename = "hello.ack")]
    HelloAck(HelloAck),
    /// Orb state change. The shell renders only these.
    #[serde(rename = "event.orb")]
    Orb(OrbEvent),
    /// STT transcript (partial or final).
    #[serde(rename = "event.transcript")]
    Transcript(TranscriptEvent),
    /// TTS lifecycle.
    #[serde(rename = "event.speech")]
    Speech(SpeechEvent),
    /// One computer-use step, emitted before and after execution.
    #[serde(rename = "event.step")]
    Step(StepEvent),
    /// Set-of-Mark marks for the spotlight overlay.
    #[serde(rename = "event.spotlight")]
    Spotlight(SpotlightEvent),
    /// A proactive suggestion.
    #[serde(rename = "event.proactive")]
    Proactive(ProactiveEvent),
    /// The screen observer's verdict on a gated frame.
    #[serde(rename = "event.observation")]
    Observation(ObservationEvent),
    /// A human took over; automation is frozen pending resume/steer/abort.
    #[serde(rename = "event.yield")]
    Yield(YieldEvent),
    /// Hibernate / full-pause / active transitions.
    #[serde(rename = "event.power")]
    Power(PowerEvent),
    /// Multi-persona council progress and turn-taking.
    #[serde(rename = "event.council")]
    Council(CouncilEvent),
    /// Background sandbox script lifecycle and captured output.
    #[serde(rename = "event.script")]
    Script(ScriptEvent),
    /// A distilled reusable skill was saved or updated.
    #[serde(rename = "event.skill")]
    Skill(SkillEvent),
    /// Memory write/forget/incognito activity.
    #[serde(rename = "event.memory")]
    Memory(MemoryEvent),
    /// Live screen whiteboard primitives.
    #[serde(rename = "event.annotate")]
    Annotate(AnnotateEvent),
    /// Engine B asks Engine A to run a tagged Win32 action.
    #[serde(rename = "event.shell_exec")]
    ShellExec(ShellExecEvent),
    /// Shell → daemon: invoke a method.
    #[serde(rename = "request")]
    Request(Request),
    /// Daemon → shell: method result (paired by `id`).
    #[serde(rename = "result")]
    Result(ResultBody),
    /// Either direction: failure.
    #[serde(rename = "error")]
    Error(ErrorBody),
    /// Keepalive.
    #[serde(rename = "ping")]
    Ping(PingBody),
}

impl Message {
    pub fn type_name(&self) -> &'static str {
        match self {
            Message::Hello(_) => "hello",
            Message::HelloAck(_) => "hello.ack",
            Message::Orb(_) => "event.orb",
            Message::Transcript(_) => "event.transcript",
            Message::Speech(_) => "event.speech",
            Message::Step(_) => "event.step",
            Message::Spotlight(_) => "event.spotlight",
            Message::Proactive(_) => "event.proactive",
            Message::Observation(_) => "event.observation",
            Message::Yield(_) => "event.yield",
            Message::Power(_) => "event.power",
            Message::Council(_) => "event.council",
            Message::Script(_) => "event.script",
            Message::Skill(_) => "event.skill",
            Message::Memory(_) => "event.memory",
            Message::Annotate(_) => "event.annotate",
            Message::ShellExec(_) => "event.shell_exec",
            Message::Request(_) => "request",
            Message::Result(_) => "result",
            Message::Error(_) => "error",
            Message::Ping(_) => "ping",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Hello {
    pub token: String,
    pub protocol: u8,
    #[serde(default)]
    pub client: String,
    #[serde(default)]
    pub version: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HelloAck {
    pub ok: bool,
    pub protocol: u8,
    #[serde(default)]
    pub session: String,
    #[serde(default)]
    pub roles: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OrbEvent {
    pub state: OrbState,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TranscriptEvent {
    pub text: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub r#final: bool,
    #[serde(default)]
    pub confidence: f64,
}

/// Which TTS implementation produced the audio.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TtsTier {
    Cloning,
    Streaming,
    Online,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SpeechPhase {
    Start,
    Chunk,
    End,
    Interrupted,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SpeechEvent {
    pub phase: SpeechPhase,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tier: Option<TtsTier>,
    #[serde(default)]
    pub chunk_index: u32,
    /// Which persona is speaking (council turns, persona-directed replies).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub persona: Option<String>,
}

/// The 3-tier risk gate.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Risk {
    Green,
    Yellow,
    Red,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StepStatus {
    Pending,
    Running,
    Done,
    Skipped,
    Failed,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StepEvent {
    pub run_id: String,
    pub index: u32,
    pub total: u32,
    pub action: String,
    #[serde(default)]
    pub rationale: String,
    pub risk: Risk,
    pub status: StepStatus,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mark: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Mark {
    pub id: u32,
    pub rect: Rect,
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub role: String,
}

/// Spotlight geometry computed against the frame the model actually saw.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SpotlightEvent {
    pub marks: Vec<Mark>,
    #[serde(default)]
    pub ttl_ms: u32,
    #[serde(default)]
    pub frame_seq: u64,
    /// Physical-pixel origin of the captured monitor (multi-monitor offset).
    #[serde(default)]
    pub origin: Option<(f64, f64)>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProactiveEvent {
    pub nudge_id: String,
    pub title: String,
    #[serde(default)]
    pub body: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub confidence: f64,
}

/// Result of gating one screen frame.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ObservationEvent {
    /// One-line description of what changed (empty when nothing did).
    pub summary: String,
    #[serde(default)]
    pub changed: bool,
    #[serde(default)]
    pub distance: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error_signature: Option<String>,
    /// Whether a frame was actually captured and sent to a model.
    #[serde(default)]
    pub captured: bool,
}

/// The physical human took the wheel.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct YieldEvent {
    pub run_id: String,
    /// `mouse_movement` | `key_stroke`.
    pub reason: String,
    #[serde(default)]
    pub displacement_px: f64,
    pub at_ms: u64,
}

/// Hibernate / full-pause / active.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PowerState {
    Active,
    Hibernate,
    FullPause,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PowerEvent {
    pub state: PowerState,
    /// `voice` | `hotkey` | `orb` | `tray` | `bridge`.
    #[serde(default)]
    pub by: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CouncilPhase {
    Start,
    Turn,
    Interrupted,
    End,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CouncilEvent {
    pub council_id: String,
    pub topic: String,
    pub personas: Vec<String>,
    pub phase: CouncilPhase,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub speaker: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ScriptStatus {
    Queued,
    Running,
    Done,
    Failed,
    Killed,
    Timeout,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScriptEvent {
    pub run_id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub lang: String,
    pub status: ScriptStatus,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(default)]
    pub lines: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkillEvent {
    pub slug: String,
    pub name: String,
    /// `saved` | `draft` | `imported` | `exported`.
    pub status: String,
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub steps: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MemoryEvent {
    /// `added` | `forgotten` | `incognito_on` | `incognito_off` | `extracted`.
    pub op: String,
    #[serde(default)]
    pub count: u32,
    #[serde(default)]
    pub text: String,
}

/// One whiteboard primitive. `shape` selects which fields matter:
/// `arrow`/`underline` use from+to, `circle` uses center+r, `box` uses rect,
/// `freehand` uses points, `callout` uses pos+text (and optional step_num).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ShellExecEvent {
    pub command: String,
    #[serde(default)]
    pub args: Value,
}

fn is_zero(value: &u32) -> bool {
    *value == 0
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Annotation {
    pub shape: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub color: Option<String>,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub animate_draw_ms: u32,
    /// None = sticky until dismissed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ttl_ms: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub from: Option<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub to: Option<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub center: Option<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub r: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rect: Option<Rect>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub points: Vec<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pos: Option<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub step_num: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AnnotateEvent {
    #[serde(default)]
    pub annotations: Vec<Annotation>,
    /// Wipe the board before drawing this batch.
    #[serde(default)]
    pub clear: bool,
    /// Keep the board until an explicit clear/dismiss.
    #[serde(default)]
    pub sticky: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Request {
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ResultBody {
    pub ok: bool,
    #[serde(default)]
    pub payload: Value,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ErrorBody {
    pub code: i32,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PingBody {
    #[serde(default)]
    pub uptime_ms: u64,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixtures() -> Vec<Value> {
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../examples/protocol_fixtures.json");
        let raw = std::fs::read_to_string(path).expect("fixtures exist");
        let arr: Vec<Value> = serde_json::from_str(&raw).expect("fixtures are JSON");
        arr
    }

    #[test]
    fn every_fixture_parses_and_round_trips() {
        let fixtures = fixtures();
        assert!(fixtures.len() >= 10, "the shared corpus should be broad");
        let mut seen = std::collections::HashSet::new();
        for fixture in fixtures {
            let name = fixture["name"].as_str().unwrap().to_string();
            let envelope_value = fixture["envelope"].clone();
            let envelope: Envelope = serde_json::from_value(envelope_value.clone())
                .unwrap_or_else(|e| panic!("fixture {name} failed: {e}"));
            assert_eq!(envelope.v, PROTOCOL_VERSION, "{name}");
            let back = serde_json::to_value(&envelope).unwrap();
            assert_eq!(back, envelope_value, "round-trip changed {name}");
            seen.insert(envelope.msg.type_name());
        }
        // The corpus covers every message kind.
        assert_eq!(seen.len(), 21, "all 21 message types covered: {seen:?}");
    }

    #[test]
    fn orb_event_rejects_unknown_state() {
        let raw = r#"{"v":1,"ts":1,"type":"event.orb","payload":{"state":"dancing"}}"#;
        assert!(serde_json::from_str::<Envelope>(raw).is_err());
    }

    #[test]
    fn step_event_optional_fields_default() {
        let raw = r#"{"v":1,"ts":2,"type":"event.step","payload":{"run_id":"r","index":1,"total":2,"action":"click","risk":"yellow","status":"running"}}"#;
        let env: Envelope = serde_json::from_str(raw).unwrap();
        match env.msg {
            Message::Step(step) => {
                assert_eq!(step.risk, Risk::Yellow);
                assert_eq!(step.status, StepStatus::Running);
                assert!(step.mark.is_none());
                assert_eq!(step.rationale, "");
            }
            other => panic!("wrong type {:?}", other.type_name()),
        }
    }

    #[test]
    fn request_result_pairing_uses_id() {
        let req = Envelope::with_id(
            5,
            "42",
            Message::Request(Request {
                method: "orb.set".into(),
                params: serde_json::json!({"state": "idle"}),
            }),
        );
        let s = serde_json::to_string(&req).unwrap();
        let back: Envelope = serde_json::from_str(&s).unwrap();
        assert_eq!(back.id.as_deref(), Some("42"));
    }

    #[test]
    fn speech_tier_names_are_stable() {
        assert_eq!(serde_json::to_string(&TtsTier::Cloning).unwrap(), "\"cloning\"");
        assert_eq!(serde_json::to_string(&TtsTier::Online).unwrap(), "\"online\"");
        assert_eq!(serde_json::to_string(&SpeechPhase::Interrupted).unwrap(), "\"interrupted\"");
    }
}

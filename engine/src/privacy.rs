//! Privacy blindfold classification.
//!
//! Engine B stops capturing the moment a sensitive window is focused, but the
//! *decision* lives here so both the Rust shell (before a frame leaves the
//! process) and the Python daemon (before a frame reaches a model) classify
//! identically from the same rule set.

use serde::{Deserialize, Serialize};

/// Why capture is masked. `None` means the window is safe.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", content = "detail", rename_all = "snake_case")]
pub enum Sensitivity {
    /// Nothing sensitive.
    Clear,
    /// A financial site or app (banking, payments, crypto exchange).
    Finance(String),
    /// A password manager or secure vault UI.
    Credentials(String),
    /// Private browsing surface.
    PrivateBrowsing(String),
    /// A window title/URL that matches a user-configured pattern.
    CustomPattern(String),
    /// Editor showing a secrets file.
    SecretsFile(String),
}

impl Sensitivity {
    pub fn is_sensitive(&self) -> bool {
        !matches!(self, Sensitivity::Clear)
    }

    /// Stable string used by the shared cross-language case corpus.
    pub fn kind(&self) -> &'static str {
        match self {
            Sensitivity::Clear => "clear",
            Sensitivity::Finance(_) => "finance",
            Sensitivity::Credentials(_) => "credentials",
            Sensitivity::PrivateBrowsing(_) => "private_browsing",
            Sensitivity::CustomPattern(_) => "custom_pattern",
            Sensitivity::SecretsFile(_) => "secrets_file",
        }
    }

    pub fn reason(&self) -> Option<&str> {
        match self {
            Sensitivity::Clear => None,
            Sensitivity::Finance(s)
            | Sensitivity::Credentials(s)
            | Sensitivity::PrivateBrowsing(s)
            | Sensitivity::CustomPattern(s)
            | Sensitivity::SecretsFile(s) => Some(s),
        }
    }
}

/// Default keyword sets. Deliberately written without a leading/trailing space
/// so the matcher can decide about word boundaries once.
pub const FINANCE: &[&str] = &[
    "bank", "banking", "chase", "hsbc", "barclays", "cib", "banque misr", "qnb",
    "paypal", "stripe dashboard", "wise.com", "binance", "coinbase", "kraken",
    "western union", "instapay", "fawry", "mada", "visa secure", "3dsecure",
    "onlinebanking", "net banking",
];

pub const CREDENTIALS: &[&str] = &[
    "1password", "bitwarden", "keepass", "lastpass", "dashlane", "nordpass",
    "windows security", "credential manager", "passkeys", "authenticator",
];

pub const PRIVATE_BROWSING: &[&str] = &[
    "incognito", "inprivate", "private browsing", "private window", " Tor Browser",
];

pub const SECRETS_FILE: &[&str] = &[
    ".env", "secrets.json", "credentials.json", "id_rsa", "id_ed25519",
    ".pem", ".pfx", "auth.json", ".npmrc", ".netrc", "settings.local.json",
];

pub const PROCESS_NAMES: &[&str] = &[
    "1password.exe", "bitwarden.exe", "keepassxc.exe", "lastpass.exe",
    "dashlane.exe", "keeper.exe", "authy.exe", "nordpass.exe",
];

/// Normalise for matching: lowercase, collapse whitespace.
pub fn normalise(s: &str) -> String {
    let lowered = s.to_lowercase();
    let mut out = String::with_capacity(lowered.len());
    let mut last_space = false;
    for ch in lowered.chars() {
        if ch.is_whitespace() {
            if !last_space {
                out.push(' ');
            }
            last_space = true;
        } else {
            out.push(ch);
            last_space = false;
        }
    }
    out.trim().to_string()
}

/// Does `needle` end a word inside `haystack`?
///
/// The right side must fall on a boundary, which catches "Bank of America" and
/// domain-shaped titles such as "mybank.com/login" or "chase.app". The left
/// side may be inside a run of letters (that is what makes "mybank" a hit), but
/// matching must not begin-and-continue, so "bankruptcy" and "embankment" stay
/// clear — they are the realistic false positives of a naive substring scan.
fn keyword_hit(haystack: &str, needle: &str) -> bool {
    let needle = needle.trim().to_lowercase();
    if needle.is_empty() {
        return false;
    }
    let mut start = 0;
    while let Some(pos) = haystack[start..].find(&needle) {
        let at = start + pos;
        let end = at + needle.len();
        if !haystack.is_char_boundary(end) {
            start = end + 1;
            continue;
        }
        let after = haystack[end..].chars().next();
        let right_boundary = match after {
            None => true,
            Some(c) => !c.is_alphanumeric(),
        };
        if right_boundary {
            return true;
        }
        start = end;
    }
    false
}

/// Classify a focused window.
///
/// - `title` — the window title as reported by `GetWindowText`.
/// - `process` — the executable basename, e.g. `chrome.exe`.
/// - `extra_patterns` — user-configured substrings (comma list from `.env`).
pub fn classify(title: &str, process: &str, extra_patterns: &[String]) -> Sensitivity {
    let t = normalise(title);
    let p = normalise(process);

    if PROCESS_NAMES.iter().any(|n| p == normalise(n)) {
        return Sensitivity::Credentials(process.to_string());
    }
    if let Some(hit) = CREDENTIALS.iter().find(|k| keyword_hit(&t, k)) {
        return Sensitivity::Credentials((*hit).to_string());
    }
    if let Some(hit) = FINANCE.iter().find(|k| keyword_hit(&t, k)) {
        return Sensitivity::Finance((*hit).to_string());
    }
    if let Some(hit) = PRIVATE_BROWSING.iter().find(|k| keyword_hit(&t, k)) {
        return Sensitivity::PrivateBrowsing((*hit).to_string());
    }
    if let Some(hit) = SECRETS_FILE.iter().find(|k| t.contains(&normalise(k))) {
        return Sensitivity::SecretsFile((*hit).to_string());
    }
    for pattern in extra_patterns {
        let pat = normalise(pattern);
        if !pat.is_empty() && t.contains(&pat) {
            return Sensitivity::CustomPattern(pattern.clone());
        }
    }
    Sensitivity::Clear
}

#[cfg(test)]
mod tests {
    use super::*;

    fn extra(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn plain_windows_are_clear() {
        let v = classify("main.rs - rody-companion - Visual Studio Code", "Code.exe", &[]);
        assert_eq!(v, Sensitivity::Clear);
        assert!(!v.is_sensitive());
    }

    #[test]
    fn banking_titles_are_blindfolded() {
        let v = classify("Online Banking - Chase", "chrome.exe", &[]);
        assert!(matches!(v, Sensitivity::Finance(_)));
        let v2 = classify("Binance - Spot", "msedge.exe", &[]);
        assert!(matches!(v2, Sensitivity::Finance(_)));
        assert!(v2.reason().unwrap().contains("binance"));
    }

    #[test]
    fn password_managers_by_process_or_title() {
        assert!(matches!(
            classify("Anything at all", "1Password.exe", &[]),
            Sensitivity::Credentials(_)
        ));
        assert!(matches!(
            classify("Bitwarden — Vault", "chrome.exe", &[]),
            Sensitivity::Credentials(_)
        ));
    }

    #[test]
    fn private_browsing_is_masked() {
        assert!(matches!(
            classify("Google — Incognito", "chrome.exe", &[]),
            Sensitivity::PrivateBrowsing(_)
        ));
        assert!(matches!(
            classify("Whatever - InPrivate", "msedge.exe", &[]),
            Sensitivity::PrivateBrowsing(_)
        ));
    }

    #[test]
    fn secrets_files_are_masked() {
        assert!(matches!(
            classify(".env - Notepad", "notepad.exe", &[]),
            Sensitivity::SecretsFile(_)
        ));
        assert!(matches!(
            classify("id_rsa — ~/.ssh", "Code.exe", &[]),
            Sensitivity::SecretsFile(_)
        ));
    }

    #[test]
    fn word_boundaries_avoid_false_positives() {
        // "bankruptcy" contains "bank" but is not a finance screen.
        assert_eq!(
            classify("Bankruptcy filing notes", "notepad.exe", &[]),
            Sensitivity::Clear
        );
        // "embankment" likewise.
        assert_eq!(
            classify("Thames embankment photos", "chrome.exe", &[]),
            Sensitivity::Clear
        );
        // But mybank.com hits.
        assert!(matches!(
            classify("mybank.com/login", "chrome.exe", &[]),
            Sensitivity::Finance(_)
        ));
    }

    #[test]
    fn user_patterns_are_honoured() {
        let v = classify("Company payroll dashboard", "chrome.exe", &extra(&["payroll"]));
        assert_eq!(v, Sensitivity::CustomPattern("payroll".into()));
    }

    #[test]
    fn empty_inputs_are_clear() {
        assert_eq!(classify("", "", &[]), Sensitivity::Clear);
    }

    /// The same corpus the Python daemon's blindfold test reads. If either side
    /// changes a rule, one of the two suites fails.
    #[test]
    fn shared_case_corpus_matches() {
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../examples/privacy_cases.json");
        let raw = std::fs::read_to_string(path).expect("privacy corpus exists");
        let cases: Vec<serde_json::Value> = serde_json::from_str(&raw).unwrap();
        assert!(cases.len() >= 10);
        for case in cases {
            let name = case["name"].as_str().unwrap();
            let title = case["title"].as_str().unwrap();
            let process = case["process"].as_str().unwrap();
            let expected = case["expected"].as_str().unwrap();
            let patterns: Vec<String> = case["patterns"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_str().unwrap().to_string())
                .collect();
            let verdict = classify(title, process, &patterns);
            assert_eq!(verdict.kind(), expected, "case `{name}`");
        }
    }
}

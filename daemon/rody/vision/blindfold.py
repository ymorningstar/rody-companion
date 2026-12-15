"""Privacy blindfold — the Python half of the shared classifier.

`examples/privacy_cases.json` is asserted by both this module and the Rust
engine, so the two processes cannot drift. The rule set is the one from
SPEC §4.3: finance, credentials, private browsing, secrets files, user patterns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FINANCE = (
    "bank", "banking", "chase", "hsbc", "barclays", "cib", "banque misr", "qnb",
    "paypal", "stripe dashboard", "wise.com", "binance", "coinbase", "kraken",
    "western union", "instapay", "fawry", "mada", "visa secure", "3dsecure",
    "onlinebanking", "net banking",
)
CREDENTIALS = (
    "1password", "bitwarden", "keepass", "lastpass", "dashlane", "nordpass",
    "windows security", "credential manager", "passkeys", "authenticator",
)
PRIVATE_BROWSING = ("incognito", "inprivate", "private browsing", "private window", " tor browser")
SECRETS_FILE = (
    ".env", "secrets.json", "credentials.json", "id_rsa", "id_ed25519",
    ".pem", ".pfx", "auth.json", ".npmrc", ".netrc", "settings.local.json",
)
PROCESS_NAMES = (
    "1password.exe", "bitwarden.exe", "keepassxc.exe", "lastpass.exe",
    "dashlane.exe", "keeper.exe", "authy.exe", "nordpass.exe",
)

_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Sensitivity:
    kind: str  # clear | finance | credentials | private_browsing | custom_pattern | secrets_file
    detail: str = ""

    @property
    def sensitive(self) -> bool:
        return self.kind != "clear"

    def __bool__(self) -> bool:
        return self.sensitive


CLEAR = Sensitivity("clear")


def normalise(text: str) -> str:
    return _SPACES.sub(" ", (text or "").lower()).strip()


def keyword_hit(haystack: str, needle: str) -> bool:
    """Word-final match: catches 'Bank of America' and 'mybank.com', not 'bankruptcy'."""
    needle = needle.strip().lower()
    if not needle:
        return False
    start = 0
    while True:
        at = haystack.find(needle, start)
        if at < 0:
            return False
        end = at + len(needle)
        after = haystack[end] if end < len(haystack) else ""
        if not after or not after.isalnum():
            return True
        start = end


@dataclass
class Blindfold:
    extra_patterns: list[str] = field(default_factory=list)

    def classify(self, title: str, process: str) -> Sensitivity:
        t = normalise(title)
        p = normalise(process)
        if p in {normalise(n) for n in PROCESS_NAMES}:
            return Sensitivity("credentials", process)
        for keyword in CREDENTIALS:
            if keyword_hit(t, keyword):
                return Sensitivity("credentials", keyword)
        for keyword in FINANCE:
            if keyword_hit(t, keyword):
                return Sensitivity("finance", keyword)
        for keyword in PRIVATE_BROWSING:
            if keyword_hit(t, keyword):
                return Sensitivity("private_browsing", keyword)
        normalised_secrets = [normalise(s) for s in SECRETS_FILE]
        for keyword in normalised_secrets:
            if keyword and keyword in t:
                return Sensitivity("secrets_file", keyword)
        for pattern in self.extra_patterns:
            pat = normalise(pattern)
            if pat and pat in t:
                return Sensitivity("custom_pattern", pattern)
        return CLEAR

    def capture_allowed(self, title: str, process: str) -> bool:
        return not self.classify(title, process).sensitive

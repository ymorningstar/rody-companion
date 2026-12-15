from __future__ import annotations

from rody.egress_guard import EgressGuard, host_of
from rody.redact import Redactor


def test_host_parsing_and_malformed_urls():
    assert host_of("https://API.Example.com/x") == "api.example.com"
    assert host_of("example.com/path") == "example.com"
    assert host_of("") == ""


def test_allowlist_blocklist_and_private_ranges():
    guard = EgressGuard(allowlist=["*.example.com", "github.com"])
    assert guard.inspect("https://api.example.com/v1").allowed
    assert guard.inspect("https://github.com/x").allowed
    blocked = guard.inspect("https://evil.test/x")
    assert not blocked.allowed and blocked.reason == "not_allowlisted"
    assert not guard.inspect("http://127.0.0.1:7431").allowed
    assert not guard.inspect("http://169.254.169.254/meta").allowed

    deny = EgressGuard(blocklist=["ads.example"])
    assert not deny.inspect("https://ads.example/track").allowed
    assert deny.inspect("https://other.example").allowed


def test_secret_leak_refuses_the_request_and_logs_domains():
    guard = EgressGuard(redactor=Redactor(["sk-very-secret-value"]))
    leaked = guard.inspect("https://api.example.com", body="token=sk-very-secret-value")
    assert not leaked.allowed and leaked.leaked and leaked.reason == "secret_leak"
    allowed = guard.inspect("https://api.example.com/ok", body="hello")
    assert allowed.allowed
    assert guard.snapshot()[0]["host"] == "api.example.com"

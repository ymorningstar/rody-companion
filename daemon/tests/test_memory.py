from __future__ import annotations

import json

from rody.history import History
from rody.memory.co_evolve import CoEvolution
from rody.memory.embed import cosine, hashed_embedding, pack, unpack
from rody.memory.extractor import MemoryExtractor, extract
from rody.memory.store import MemoryStore
from rody.memory.twin import Twin
from rody.redact import Redactor


# ── embeddings ──────────────────────────────────────────────────────────────

def test_hashed_embeddings_are_real_vectors():
    a = hashed_embedding("vite dev server proxy error")
    b = hashed_embedding("vite proxy error again")
    c = hashed_embedding("chocolate cake recipe")
    assert len(a) == 384
    assert abs(cosine(a, hashed_embedding("vite dev server proxy error")) - 1.0) < 1e-6
    assert cosine(a, b) > cosine(a, c)
    assert all(abs(x - y) < 1e-6 for x, y in zip(unpack(pack(a)), a))


# ── store ───────────────────────────────────────────────────────────────────

def store(tmp_path):
    return MemoryStore(tmp_path / "rody.db")


def test_store_add_search_bilingual(tmp_path):
    mem = store(tmp_path)
    mem.add("Preferred stack is Python, Rust and TypeScript", kind="stack")
    mem.add("بستخدم VS Code و Neovim في الشغل", kind="stack")
    english = mem.search("Python Rust")
    assert english and "Python" in english[0]["text"]
    arabic = mem.search("Neovim")
    assert arabic and "Neovim" in arabic[0]["text"]
    assert mem.count() == 2
    mem.close()
    reopened = store(tmp_path)
    assert reopened.count() == 2
    reopened.close()


def test_store_semantic_recall_beats_unrelated(tmp_path):
    mem = store(tmp_path)
    mem.add("vite proxy ECONNREFUSED on port 5173")
    mem.add("gaming setup with dual monitors")
    results = mem.search("vite server refuses connection")
    assert results[0]["text"].startswith("vite proxy")


def test_store_forget_purge_and_edit(tmp_path):
    mem = store(tmp_path)
    a = mem.add("fact one")
    b = mem.add("fact two about cats")
    c = mem.add("fact three about cats")
    assert mem.forget(a)
    assert mem.count() == 2
    assert mem.forget_last(1) == 1
    assert mem.search("cats") == [] or all("three" not in r["text"] for r in mem.search("cats"))
    mem.add("delete this secret thought")
    assert mem.purge_matching("secret") == 1
    assert mem.search("secret") == []
    assert mem.edit(b, text="fact two updated")
    assert "updated" in mem.get(b)["text"]
    assert mem.pin(b)
    assert mem.list(pinned_only=True)[0]["id"] == b


def test_markdown_mirror_skips_secret_lines(tmp_path):
    mem = store(tmp_path)
    mem.add("Preferred stack is Rust")
    mem.add("password=hunter2hunter2 should never be written")
    out = tmp_path / "USER_MEMORY.md"
    written = mem.export_markdown(out, Redactor())
    assert written == 1
    text = out.read_text(encoding="utf-8")
    assert "Rust" in text and "hunter2" not in text


# ── twin ────────────────────────────────────────────────────────────────────

def test_twin_defaults_updates_and_persistence(tmp_path):
    path = tmp_path / "USER_TWIN.json"
    twin = Twin(path)
    assert twin.data["locale"] == "ar-EG"
    twin.update("likes", ["dark themes"])
    twin.update("likes", ["dark themes", "Rust"])
    assert twin.data["likes"] == ["dark themes", "Rust"]
    twin.update("humor_dial", 3.0)
    assert twin.data["humor_dial"] == 1.0
    twin.update("goals", "ship rody")
    twin.save()
    reloaded = Twin(path)
    assert reloaded.data["goals"] == ["ship rody"]
    assert "dark themes" in reloaded.render_markdown()
    with __import__("pytest").raises(KeyError):
        twin.update("favourite_color", "blue")


def test_twin_forget_removes_from_all_lists(tmp_path):
    twin = Twin(tmp_path / "t.json")
    twin.update("likes", ["Egyptian coffee", "dark mode"])
    twin.update("dislikes", ["Egyptian coffee breath"])
    assert twin.forget("egyptian") == 2
    assert twin.data["likes"] == ["dark mode"]
    assert twin.data["dislikes"] == []


# ── extractor ───────────────────────────────────────────────────────────────

def test_extract_rules_arabic_and_english():
    facts = extract("أنا بحب القهوة المصرية. I use VS Code and Rust. مش بحب الـ tabs. عايز أخلص project rody.")
    kinds = {(f.kind, f.text) for f in facts}
    assert ("like", "القهوة المصرية") in kinds
    assert any(k == "stack" and "VS Code" in t for k, t in kinds)
    assert any(k == "pet_peeve" and "tabs" in t for k, t in kinds)
    assert any(k == "goal" and "project rody" in t for k, t in kinds)


def test_extractor_writes_store_twin_and_mirror(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    twin = Twin(tmp_path / "t.json")
    mirror = tmp_path / "USER_MEMORY.md"
    ex = MemoryExtractor(mem, twin, memory_md=mirror)
    written = ex.absorb("اسمي يوسف وبستخدم Python وبحب الليل", source="test")
    assert written
    assert twin.data["name"] == "يوسف"
    assert "Python" in twin.data["stack"]
    assert "الليل" in twin.data["likes"]
    assert mirror.exists() and "Python" in mirror.read_text(encoding="utf-8")
    assert mem.count() == len(written)


def test_incognito_turns_write_nothing(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    twin = Twin(tmp_path / "t.json")
    ex = MemoryExtractor(mem, twin)
    ex.set_incognito(True)
    assert ex.absorb("بحب Chocolate cake") == []
    assert mem.count() == 0 and twin.data["likes"] == []
    ex.set_incognito(False)
    assert ex.absorb("بحب Chocolate cake")


def test_secret_lines_are_never_stored(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    twin = Twin(tmp_path / "t.json")
    ex = MemoryExtractor(mem, twin)
    assert ex.absorb("I use token=ghp_abcdefghijklmnopqrstuvwxyz1234") == []
    assert mem.count() == 0


def test_forget_deletes_from_store_twin_and_markdown(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    twin = Twin(tmp_path / "t.json")
    mirror = tmp_path / "USER_MEMORY.md"
    ex = MemoryExtractor(mem, twin, memory_md=mirror)
    ex.absorb("بحب القهوة المصرية وبستخدم Python")
    assert ex.forget_matching("القهوة") >= 1
    assert mem.search("القهوة") == []
    assert all("القهوة" not in item for item in twin.data["likes"])
    assert "القهوة" not in mirror.read_text(encoding="utf-8")
    count_before = mem.count()
    ex.absorb("عايز أتعلم Rust")
    assert ex.forget_last(1) == 1
    assert mem.count() == count_before


# ── co-evolution ────────────────────────────────────────────────────────────

def test_zero_annoyance_backoff(tmp_path):
    co = CoEvolution(MemoryExtractor(MemoryStore(tmp_path / "m.db"), Twin(tmp_path / "t.json")))
    assert co.nudge_cooldown_minutes() == 10
    co.record_nudge("dismissed")
    assert co.nudge_cooldown_minutes() == 20
    co.record_nudge("snoozed")
    assert co.nudge_cooldown_minutes() == 40
    for _ in range(10):
        co.record_nudge("dismissed")
    assert co.nudge_cooldown_minutes() == 240
    co.record_nudge("accepted")
    assert co.nudge_cooldown_minutes() == 10
    co.record_nudge("dismissed")
    assert co.relax() == 0


def test_style_mirroring_and_purge(tmp_path):
    store = MemoryStore(tmp_path / "m.db")
    twin = Twin(tmp_path / "t.json")
    co = CoEvolution(MemoryExtractor(store, twin))
    stats = co.measure_style("أنا بحب أكتب كود بالعربي والإنجليزي مع بعض")
    assert stats["arabic_ratio"] > 0.5
    style = co.mirror_style("أنا بحب أكتب كود بالعربي والإنجليزي في نفس الجملة")
    assert "Arabic" in style
    co.extractor.absorb("بحب القهوة")
    assert co.purge("القهوة") >= 1


# ── history ─────────────────────────────────────────────────────────────────

def test_history_ledger(tmp_path):
    hist = History(tmp_path / "h.db")
    hist.record("nudge", "نفس الخطأ اتكرر", body="vite proxy", ref="nudge-1")
    hist.record("script", "nightly report", body="exit 0", status="done")
    hist.record("task", "fix the build", body="vite proxy resolved", status="done")
    assert hist.count() == 3
    assert hist.recent()[0]["title"] == "fix the build"
    assert hist.recent(kind="script")[0]["status"] == "done"
    found = hist.search("vite")
    assert len(found) == 2
    try:
        hist.record("unknown", "x")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown kinds must be rejected")

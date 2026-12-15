from __future__ import annotations

import pytest

from rody.memory.store import MemoryStore


def test_add_list_edit_pin_and_filters(tmp_path):
    store = MemoryStore(tmp_path / "rody.db")
    first = store.add("prefers dark themes", kind="fact", pinned=True)
    second = store.add("uses FastAPI daily", kind="stack")
    assert store.count() == 2
    assert [row["id"] for row in store.list(kind="fact")] == [first]
    assert [row["id"] for row in store.list(pinned_only=True)] == [first]

    assert store.edit(second, text="uses FastAPI and Postgres") is True
    assert "Postgres" in store.get(second)["text"]
    assert store.pin(second) is True
    assert store.edit(9999, text="x") is False


def test_search_is_hybrid_and_forget_is_hard(tmp_path):
    store = MemoryStore(tmp_path / "rody.db")
    note_id = store.add("customer likes Egyptian coffee")
    results = store.search("coffee")
    assert results and results[0]["id"] == note_id
    assert store.search("") == []
    assert store.forget(note_id) is True
    assert store.get(note_id) is None
    assert store.forget(note_id) is False


def test_forget_last_skips_pinned_and_purge_matches(tmp_path):
    store = MemoryStore(tmp_path / "rody.db")
    store.add("pinned note", pinned=True)
    store.add("temporary alpha")
    store.add("temporary beta")
    assert store.forget_last(5) == 2
    assert store.count() == 1
    store.add("alpha again")
    assert store.purge_matching("alpha") == 1


def test_empty_text_and_sql_like_strings_are_safe(tmp_path):
    store = MemoryStore(tmp_path / "rody.db")
    with pytest.raises(ValueError):
        store.add("   ")
    store.add("kind=? OR 1=1; DROP TABLE notes;--")
    assert store.count() == 1
    assert store.list(kind="fact")[0]["text"].startswith("kind=?")

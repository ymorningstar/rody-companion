from __future__ import annotations

from rody import bus
from rody.config import Settings
from rody.providers.gateway import Gateway
from rody.server import RodySession


def make_session(tmp_path) -> RodySession:
    settings = Settings.load(env={"RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    return RodySession(settings=settings, gateway=Gateway(settings=settings))


async def test_yield_and_abort_are_silent_noops_when_idle(tmp_path):
    session = make_session(tmp_path)

    yielded = await session.handle(
        bus.request("agent.yield", {"reason": "mouse_movement", "displacement_px": 20}, id="1")
    )
    payload = yielded[0].payload["payload"]
    assert payload["yielded"] is False
    assert payload["state"] == "idle"
    assert not any(event.kind == "event.yield" for event in yielded)
    assert not any(event.kind == "event.orb" for event in yielded)

    aborted = await session.handle(bus.request("agent.abort", {"reason": "hotkey"}, id="2"))
    payload = aborted[0].payload["payload"]
    assert payload["aborted"] is False
    assert payload["state"] == "idle"


async def test_yield_is_a_noop_after_a_run_finishes(tmp_path):
    session = make_session(tmp_path)
    started = await session.handle(bus.request("agent.start", {"goal": "look", "run": False}, id="1"))
    assert started[0].payload["payload"]["state"] == "planning"
    plan = '{"steps":[{"action":"finish"}]}'
    await session.handle(bus.request("agent.plan", {"plan": plan}, id="2"))
    session.fsm.complete_step()
    assert session.fsm.run.state == "done"

    reply = await session.handle(bus.request("agent.yield", {"reason": "mouse_movement"}, id="3"))
    assert reply[0].payload["payload"] == {"yielded": False, "state": "idle"}
    assert not any(event.kind == "event.yield" for event in reply)

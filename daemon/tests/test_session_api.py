from __future__ import annotations

import inspect
from typing import Protocol

from rody.server_agent import AgentHandlers
from rody.server_handlers import CoreHandlers
from rody.server_tools import ToolHandlers
from rody.session_api import SessionView


def test_session_view_is_a_protocol_with_no_unimplemented_bodies():
    assert Protocol in SessionView.__mro__
    source = inspect.getsource(SessionView)
    assert "NotImplementedError" not in source
    assert source.count("...") >= 10


def test_every_mixin_implements_the_shared_surface():
    for cls in (CoreHandlers, AgentHandlers, ToolHandlers):
        assert SessionView in cls.__mro__
        assert callable(getattr(cls, "emit", None))
        assert callable(getattr(cls, "ui_language", None))


def test_handler_names_are_discoverable():
    for cls, expected in (
        (CoreHandlers, {"_m_status", "_m_chat_send", "_m_vision_region", "_m_memory_search"}),
        (AgentHandlers, {"_m_agent_start", "_m_agent_confirm", "_m_agent_hand_back"}),
        (ToolHandlers, {"_m_scripts_run", "_m_cron_list", "_m_mcp_tools", "_m_gifts_list"}),
    ):
        names = {name for name in dir(cls) if name.startswith("_m_")}
        assert expected <= names

import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import hermes_copod_plugin.plugin as plugin


class MockCtx:
    def __init__(self):
        self.tools = []
        self.hooks = []
        self.platforms = []

    def register_tool(self, **kwargs):
        self.tools.append(kwargs)

    def register_hook(self, name, fn):
        self.hooks.append((name, fn))

    def register_platform(self, **kwargs):
        self.platforms.append(kwargs)


def test_register_registers_tools_hooks_and_platform():
    ctx = MockCtx()
    plugin.register(ctx)
    assert len(ctx.tools) == len(plugin.HOST_API_TOOLS)
    assert {name for name, _ in ctx.hooks} == {"pre_llm_call", "pre_tool_call", "post_tool_call"}
    assert len(ctx.platforms) == 1
    assert ctx.platforms[0]["name"] == "copod"


def test_tool_availability_without_turn_context():
    assert plugin._tool_available() is False


def test_env_enablement_requires_token(monkeypatch):
    monkeypatch.delenv("COPOD_REGISTRATION_TOKEN", raising=False)
    assert plugin._env_enablement() is None
    monkeypatch.setenv("COPOD_REGISTRATION_TOKEN", "tok")
    seed = plugin._env_enablement()
    assert seed["registration_token"] == "tok"


def test_inject_turn_context_none_without_context():
    assert plugin._inject_turn_context() is None


def test_tool_schema_allows_freeform_args():
    schema = plugin._tool_schema("lookup_knowledge", "desc")
    assert schema["parameters"]["additionalProperties"] is True

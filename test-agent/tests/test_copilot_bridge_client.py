"""Tests for CopilotBridgeLLMClient against a real local HTTP server (not a
mock) standing in for the VS Code bridge extension — this exercises the
actual request/response wire format the extension.ts side implements."""
import pytest

from agent.exceptions import LLMGenerationError
from agent.generator import CopilotBridgeLLMClient
from tests.conftest import FakeCopilotBridgeHandler


def test_complete_returns_text_from_bridge(fake_bridge):
    client = CopilotBridgeLLMClient(base_url=fake_bridge, model_family="gpt-5-mini")
    text = client.complete(system="sys", user="generate tests for findById", max_tokens=4096, temperature=0.2)
    assert "testFoo" in text
    assert FakeCopilotBridgeHandler.last_request_body["user"] == "generate tests for findById"
    assert FakeCopilotBridgeHandler.last_request_body["system"] == "sys"


def test_init_fails_fast_when_bridge_unreachable():
    with pytest.raises(LLMGenerationError, match="Could not reach the Copilot Test Bridge"):
        CopilotBridgeLLMClient(base_url="http://127.0.0.1:1", model_family="gpt-5-mini", timeout_seconds=1)


def test_complete_raises_when_served_model_family_mismatches(fake_bridge):
    FakeCopilotBridgeHandler.generate_response = {"text": "whatever", "family": "gpt-4o", "model": "copilot-gpt-4o"}
    client = CopilotBridgeLLMClient(base_url=fake_bridge, model_family="gpt-5-mini")
    with pytest.raises(LLMGenerationError, match="not the required 'gpt-5-mini'"):
        client.complete(system="", user="x", max_tokens=100, temperature=0.2)


def test_complete_raises_on_bridge_error_payload(fake_bridge):
    FakeCopilotBridgeHandler.generate_response = {"error": "No Copilot chat model found for family=gpt-5-mini"}
    client = CopilotBridgeLLMClient(base_url=fake_bridge, model_family="gpt-5-mini")
    with pytest.raises(LLMGenerationError, match="No Copilot chat model found"):
        client.complete(system="", user="x", max_tokens=100, temperature=0.2)


def test_complete_raises_on_http_500(fake_bridge):
    FakeCopilotBridgeHandler.generate_status = 500
    FakeCopilotBridgeHandler.generate_response = {"error": "internal error"}
    client = CopilotBridgeLLMClient(base_url=fake_bridge, model_family="gpt-5-mini")
    with pytest.raises(LLMGenerationError, match="HTTP 500"):
        client.complete(system="", user="x", max_tokens=100, temperature=0.2)


def test_health_check_warns_but_does_not_fail_on_family_mismatch(fake_bridge, caplog):
    FakeCopilotBridgeHandler.family = "gpt-4o"
    with caplog.at_level("WARNING"):
        CopilotBridgeLLMClient(base_url=fake_bridge, model_family="gpt-5-mini")
    assert any("expects 'gpt-5-mini'" in r.message for r in caplog.records)

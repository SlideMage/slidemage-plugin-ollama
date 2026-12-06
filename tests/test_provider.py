# SPDX-FileCopyrightText: 2026 Stefan Palan, Jürgen Fleiß
# SPDX-License-Identifier: GPL-3.0-or-later
"""OllamaProvider against a throwaway local HTTP server (no external network): request shape, response
parsing, error mapping, abort, capabilities. The server is the `server` fixture (conftest.py)."""
from __future__ import annotations

import base64
import threading
import time

import pytest

from ollama.provider import OllamaProvider
from slidemage.plugin_api import (
    AssistantMessage, Cancelled as Canceled, ProviderError, ToolCall, ToolResult, ToolResultsMessage, ToolSpec, UserMessage,  # american-english: allow (name kept by SlideMage releases before the American spelling)
)
from fake_http import ollama_ndjson

PNG = b"\x89PNG\r\n\x1a\n" + b"fake"


# -- Ollama ------------------------------------------------------------------

def test_ollama_chat_request_shape_and_parsing(server):
    server.body = {"message": {"content": "answer", "thinking": "hm"}, "done_reason": "length"}
    provider = OllamaProvider("qwen3", host=server.url)
    reply = provider.chat(
        [{"role": "user", "content": "hi"}], system="be brief", images=[PNG],
        schema={"type": "object"}, temperature=0.1, max_tokens=99, num_ctx=4096)
    request = server.requests[0]
    assert (request["method"], request["path"]) == ("POST", "/api/chat")
    assert request["body"] == {
        "model": "qwen3", "stream": False, "format": {"type": "object"},
        "options": {"temperature": 0.1, "num_predict": 99, "num_ctx": 4096},
        "messages": [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi", "images": [base64.b64encode(PNG).decode()]}]}
    assert (reply.text, reply.thinking, reply.truncated) == ("answer", "hm", True)


def test_ollama_sends_think_only_when_enabled(server):
    server.body = {"message": {"content": "x"}}
    provider = OllamaProvider("m", host=server.url)
    provider.chat([{"role": "user", "content": "a"}])
    provider.chat([{"role": "user", "content": "a"}], think=True)
    assert "think" not in server.requests[0]["body"]
    assert server.requests[1]["body"]["think"] is True


def test_ollama_errors_become_provider_errors(server):
    provider = OllamaProvider("m", host=server.url)
    server.status, server.body = 500, {"error": "model crashed"}
    with pytest.raises(ProviderError, match="Ollama returned HTTP 500: model crashed"):
        provider.chat([{"role": "user", "content": "a"}])
    dead = OllamaProvider("m", host="http://127.0.0.1:9")
    with pytest.raises(ProviderError, match="Ollama unreachable"):
        dead.chat([{"role": "user", "content": "a"}])


def test_ollama_lists_models_newest_first_and_filters_vision(server):
    server.body = {"models": [
        {"name": "old", "modified_at": "2026-01-01", "size": 5, "capabilities": ["vision"]},
        {"name": "new", "modified_at": "2026-06-01", "size": 7},
    ]}
    provider = OllamaProvider(host=server.url)
    assert provider.list_models() == ["new", "old"]
    assert provider.list_models(vision_only=True) == ["old"]
    assert [m.size_bytes for m in provider.installed()] == [7, 5]
    assert OllamaProvider(host="http://127.0.0.1:9").list_models() == []


def test_abort_ends_a_running_request(server):
    server.hold = True
    provider = OllamaProvider("m", host=server.url)
    outcome = []

    def run():
        try:
            provider.chat([{"role": "user", "content": "a"}])
        except ProviderError as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.requests:
        thread.join(0.01)
        assert thread.is_alive(), "the request ended before it reached the server"
        assert time.monotonic() < deadline, "the request never reached the server"
    provider.abort()
    thread.join(5)
    assert not thread.is_alive()
    assert isinstance(outcome[0], Canceled)


def test_the_socket_is_known_before_the_body_goes_out_and_a_reset_is_not_unreachable(monkeypatch):
    marker = object()
    seen = []

    class Connection:
        fail = None

        def __init__(self, *_args, **_kwargs):
            self.sock = None

        def connect(self):
            if self.fail == "connect":
                raise ConnectionRefusedError("refused")
            self.sock = marker

        def request(self, *_args, **_kwargs):
            seen.append(provider._sock)             # what abort() would shut down while the upload runs
            raise ConnectionResetError("reset by peer")

        def close(self):
            pass

    monkeypatch.setattr("ollama.http.http.client.HTTPConnection", Connection)
    provider = OllamaProvider("m", host="http://ollama.test")
    with pytest.raises(ProviderError, match="dropped the connection"):
        provider.chat([{"role": "user", "content": "a"}])
    assert seen == [marker] and provider._sock is None
    Connection.fail = "connect"
    with pytest.raises(ProviderError, match="Ollama unreachable"):
        OllamaProvider("m", host="http://ollama.test").chat([{"role": "user", "content": "a"}])


def test_capabilities_are_asked_once_per_model(server):
    # Regression (1c7e047): cache successful capabilities, but retry unknown models.
    server.body = {"capabilities": ["completion", "vision"]}
    provider = OllamaProvider("m", host=server.url)
    assert provider.capabilities() == ("completion", "vision") and provider.capabilities() == ("completion", "vision")
    assert len([r for r in server.requests if r["path"] == "/api/show"]) == 1
    assert server.requests[0]["body"] == {"model": "m"}
    server.body = {}
    assert provider.capabilities("other") == () and provider.capabilities("other") == ()      # not kept: asked again
    assert len([r for r in server.requests if r["path"] == "/api/show"]) == 3
    server.status, server.body = 404, {"error": "model 'm' not found"}
    assert OllamaProvider("m", host=server.url).capabilities() == ()
    assert OllamaProvider("m", host="http://127.0.0.1:9").capabilities() == ()


def test_stream_turn_uses_the_public_agent_types(server):
    server.routes["/api/show"] = (200, {"capabilities": ["tools", "vision"]})
    server.body = ollama_ndjson(["Hello", " world"], [("inspect", {"slide": "one"})])
    messages = [UserMessage("hi"), AssistantMessage(tool_calls=[ToolCall("previous", "render", {})]),
                ToolResultsMessage([ToolResult("previous", "rendered", images=[PNG])])]
    texts = []
    reply = OllamaProvider("m", host=server.url).stream_turn(
        "be brief", messages, [ToolSpec("inspect", "Inspect a slide", {"type": "object"})], texts.append)
    assert isinstance(reply, AssistantMessage)
    assert texts == ["Hello", " world"] and reply.text == "Hello world"
    assert reply.stop == "tool_use" and reply.usage == {"input": 12, "output": 5}
    assert (reply.tool_calls[0].name, reply.tool_calls[0].input) == ("inspect", {"slide": "one"})
    request = server.requests[-1]["body"]
    assert request["messages"][-2] == {"role": "tool", "content": "rendered", "tool_name": "render"}
    assert request["messages"][-1]["images"] == [base64.b64encode(PNG).decode()]
    assert request["tools"][0]["function"]["name"] == "inspect"


def test_stream_errors_and_truncation_use_public_types(server):
    provider = OllamaProvider("m", host=server.url)
    server.body = ollama_ndjson(["partial"], done_reason="length")
    assert provider.stream_turn("", [UserMessage("hi")], [], lambda _: None).stop == "max_tokens"
    server.body = '{"error": "model does not support tools"}\n'
    with pytest.raises(ProviderError, match="m cannot call tools"):
        provider.stream_turn("", [UserMessage("hi")], [], lambda _: None)

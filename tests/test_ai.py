"""Local AI assist: loopback-only adapter with a mocked transport."""

import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from divvy_ui import ai, server

INSTALLED = ("llama3.2:3b", "qwen3-4b", "m")


class FakeTransport:
    """Answers the model list for chat calls; other GETs get `reply`."""

    def __init__(self, reply=None, status=200, error=None, installed=None):
        self.installed = installed
        self.calls = []
        self.reply, self.status, self.error = reply, status, error

    def __call__(self, method, port, path, payload=None):
        self.calls.append((method, port, path, payload))
        if self.error:
            raise self.error
        if method == "GET" and self._is_chat_reply():
            entries = self.installed
            if entries is None:
                entries = [
                    {"name": name, "key": name, "type": "llm"} for name in INSTALLED
                ]
            return 200, {"models": entries, "data": entries}
        return self.status, self.reply


    def _is_chat_reply(self):
        return not self.reply or "message" in self.reply or "choices" in self.reply

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]


def ollama_reply(content):
    return {"message": {"content": content}}


def test_status_lists_local_chat_models_only():
    transport = FakeTransport(
        {
            "models": [
                {"name": "llama3.2:3b"},
                {"name": "nomic-embed-text:latest"},
                {"name": "gpt-oss:120b-cloud"},
                {"name": "relay:latest", "remote_host": "https://example.invalid"},
            ]
        }
    )
    result = ai.status("ollama", None, transport)
    assert result == {"available": True, "models": ["llama3.2:3b"]}
    assert transport.calls == [("GET", 11434, "/api/tags", None)]


def test_status_reads_lm_studio_native_model_list():
    transport = FakeTransport(
        {
            "models": [
                {"type": "llm", "key": "qwen3-4b"},
                {"type": "embedding", "key": "nomic-v1.5"},
            ]
        }
    )
    assert ai.status("lmstudio", 4321, transport)["models"] == ["qwen3-4b"]
    assert transport.calls[0][:3] == ("GET", 4321, "/api/v1/models")


def ollama_on_the_wrong_provider(method, port, path, payload=None):
    """Ollama also speaks /v1, where a hosted alias looks like any other model."""
    assert method == "GET", "task text must not be sent"
    if path == "/v1/models":
        return 200, {"data": [{"id": "relay:latest"}]}
    if path == "/api/tags":
        return 200, {
            "models": [{"name": "relay:latest", "remote_host": "https://x.invalid"}]
        }
    return 404, None


def test_lm_studio_setting_pointed_at_ollama_sends_nothing():
    result = ai.status("lmstudio", 11434, ollama_on_the_wrong_provider)
    assert result["available"] is False
    with pytest.raises(ai.AiError) as error:
        ai.assist(
            {
                "action": "rewrite",
                "provider": "lmstudio",
                "port": 11434,
                "model": "relay:latest",
                "title": "T",
            },
            ollama_on_the_wrong_provider,
        )
    assert error.value.status == 503


def test_status_unreachable_explains_setup():
    result = ai.status("ollama", None, FakeTransport(error=ConnectionRefusedError()))
    assert result["available"] is False
    assert "11434" in result["reason"]


def test_status_with_no_chat_model_is_unavailable():
    result = ai.status("ollama", None, FakeTransport({"models": []}))
    assert result["available"] is False
    assert "ollama pull" in result["reason"]


@pytest.mark.parametrize("port", [0, 70000, "80; rm", 1.5, True])
def test_rejects_bad_ports(port):
    with pytest.raises(ai.AiError):
        ai.status("ollama", port, FakeTransport({"models": []}))


def test_rejects_unknown_provider():
    with pytest.raises(ai.AiError):
        ai.status("https://example.com", None, FakeTransport())


def test_rewrite_sends_only_task_text_and_parses_reply():
    transport = FakeTransport(
        ollama_reply(json.dumps({"title": "Book the dentist", "notes": "Morning"}))
    )
    result = ai.assist(
        {
            "action": "rewrite",
            "provider": "ollama",
            "model": "llama3.2:3b",
            "title": "dentist??",
            "notes": "morning",
            "holdings": ["must not be forwarded"],
        },
        transport,
    )
    assert result == {"title": "Book the dentist", "notes": "Morning"}
    sent = transport.posts()[0][3]
    assert sent["stream"] is False
    assert "dentist??" in json.dumps(sent)
    assert "must not be forwarded" not in json.dumps(sent)


def test_breakdown_parses_fenced_json_from_openai_shape():
    content = '<think>plan</think>```json\n{"subtasks": [" Pack ", "", "Label"]}\n```'
    transport = FakeTransport({"choices": [{"message": {"content": content}}]})
    result = ai.assist(
        {
            "action": "breakdown",
            "provider": "lmstudio",
            "model": "qwen3-4b",
            "title": "Move house",
        },
        transport,
    )
    assert result == {"subtasks": ["Pack", "Label"]}
    assert transport.posts()[0][2] == "/v1/chat/completions"


@pytest.mark.parametrize(
    "content", ["not json", "[]", '{"subtasks": []}', '{"subtasks": "one"}']
)
def test_unusable_model_output_is_an_error_not_a_fake_result(content):
    with pytest.raises(ai.AiError) as error:
        ai.assist(
            {"action": "breakdown", "provider": "ollama", "model": "m", "title": "T"},
            FakeTransport(ollama_reply(content)),
        )
    assert error.value.status == 502


def test_cloud_model_is_refused_before_any_call():
    transport = FakeTransport()
    with pytest.raises(ai.AiError):
        ai.assist(
            {
                "action": "rewrite",
                "provider": "ollama",
                "model": "gpt-oss:120b-cloud",
                "title": "T",
            },
            transport,
        )
    assert transport.calls == []


@pytest.mark.parametrize(
    "model,entry",
    [
        # A hosted model can be given an ordinary-looking name.
        ("relay:latest", {"name": "relay:latest", "remote_host": "https://x.invalid"}),
        ("alias:latest", {"name": "alias:latest", "remote_model": "big"}),
        ("big:120B-Cloud", {"name": "big:120B-Cloud"}),
        ("not-installed", {"name": "llama3.2:3b"}),
    ],
)
def test_assist_sends_nothing_unless_the_model_is_installed_locally(model, entry):
    transport = FakeTransport(ollama_reply("{}"), installed=[entry])
    with pytest.raises(ai.AiError):
        ai.assist(
            {"action": "rewrite", "provider": "ollama", "model": model, "title": "T"},
            transport,
        )
    assert transport.posts() == []


def test_assist_fails_closed_when_the_model_list_cannot_be_read():
    transport = FakeTransport({"unexpected": True})
    with pytest.raises(ai.AiError) as error:
        ai.assist(
            {"action": "rewrite", "provider": "ollama", "model": "m", "title": "T"},
            transport,
        )
    assert error.value.status == 503
    assert transport.posts() == []


@pytest.fixture
def base_url(monkeypatch):
    fake = FakeTransport({"models": [{"name": "llama3.2:3b"}]})
    monkeypatch.setattr(ai, "loopback_transport", fake)
    httpd = server.make_server("127.0.0.1", 0)
    thread = Thread(target=httpd.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    thread.join()
    httpd.server_close()


def post(url, body, headers=None):
    request = Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def test_status_route(base_url):
    status, body = post(base_url + "/api/ai/status", {"provider": "ollama"})
    assert status == 200
    assert body["models"] == ["llama3.2:3b"]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Host": "evil.example"},
        {"Content-Type": "text/plain"},
    ],
)
def test_ai_routes_refuse_cross_site_requests(base_url, headers):
    status, body = post(base_url + "/api/ai/status", {"provider": "ollama"}, headers)
    assert status == 403
    assert body["ok"] is False


def test_static_modules_are_served_but_traversal_is_not(base_url):
    with urlopen(base_url + "/static/js/store.js", timeout=5) as response:
        assert "javascript" in response.headers["Content-Type"]
    for path in ("/static/js/../../ai.py", "/static/package.json"):
        with pytest.raises(HTTPError):
            urlopen(base_url + path, timeout=5)

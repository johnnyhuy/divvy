"""Optional task writing help from a model running on this computer.

Only a task's title and notes are ever sent, and only to 127.0.0.1. This module
has no access to trades or reports, and it never invents a result: if the model
is missing or replies with something unusable, the caller gets an error.
"""
from __future__ import annotations

import http.client
import json
import re

HOST = "127.0.0.1"
TIMEOUT = 120
MAX_REPLY_BYTES = 1_000_000
MAX_TITLE = 500
MAX_NOTES = 4000
PROVIDERS = {
    "ollama": {
        "port": 11434,
        "name": "Ollama",
        "setup": "Start Ollama, then run: ollama pull llama3.2",
    },
    "lmstudio": {
        "port": 1234,
        "name": "LM Studio",
        "setup": "Download a chat model in LM Studio and start its local server.",
    },
}
PROMPTS = {
    "rewrite": (
        "Rewrite the to-do item so it is clear, concise and starts with a verb. "
        "Keep its meaning and language. Do not add facts, names or dates. "
        'Reply with JSON only: {"title": "...", "notes": "..."}'
    ),
    "breakdown": (
        "Break the to-do item into 2 to 7 short, concrete subtasks in order. "
        "Do not add facts that are not implied by the item. "
        'Reply with JSON only: {"subtasks": ["...", "..."]}'
    ),
}


class AiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def loopback_transport(method, port, path, payload=None):
    """HTTP to 127.0.0.1 only. http.client ignores proxies and redirects."""
    connection = http.client.HTTPConnection(HOST, port, timeout=TIMEOUT)
    try:
        body = None if payload is None else json.dumps(payload)
        connection.request(method, path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(MAX_REPLY_BYTES + 1)
        if len(raw) > MAX_REPLY_BYTES:
            raise AiError(502, "The local model sent a reply that is too large")
        try:
            return response.status, json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return response.status, None
    finally:
        connection.close()


def _provider(name, port):
    if not isinstance(name, str) or name not in PROVIDERS:
        raise AiError(400, "provider must be 'ollama' or 'lmstudio'")
    if port in (None, ""):
        port = PROVIDERS[name]["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise AiError(400, "port must be a whole number from 1 to 65535")
    return PROVIDERS[name], port


def _is_cloud(model):
    return re.search(r"[:-]cloud$", model, re.IGNORECASE) is not None


def _models(name, payload):
    if name == "ollama":
        names = [
            item.get("name")
            for item in payload.get("models", [])
            # Ollama can list hosted models that would send text off this machine.
            if not item.get("remote_host") and not item.get("remote_model")
        ]
    else:
        names = [
            item.get("key")
            for item in payload["models"]
            if item.get("type") == "llm"
        ]
    return [
        model
        for model in names
        if isinstance(model, str) and "embed" not in model and not _is_cloud(model)
    ]


def status(name, port=None, transport=None):
    transport = transport or loopback_transport
    provider, port = _provider(name, port)
    # LM Studio's own list, not the OpenAI-style /v1/models: Ollama serves that too,
    # without saying which models are hosted elsewhere.
    path = "/api/tags" if name == "ollama" else "/api/v1/models"
    try:
        code, payload = transport("GET", port, path)
        if code != 200 or not isinstance(payload, dict):
            raise OSError("unexpected reply")
        models = _models(name, payload)
    except (OSError, http.client.HTTPException, AttributeError, KeyError, TypeError):
        return {
            "available": False,
            "models": [],
            "reason": (
                f"{provider['name']} is not answering on 127.0.0.1:{port}. "
                f"{provider['setup']}"
            ),
        }
    if not models:
        return {
            "available": False,
            "models": [],
            "reason": f"No local chat model is installed. {provider['setup']}",
        }
    return {"available": True, "models": models}


def _text(value, limit, name):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise AiError(400, f"{name} must be text of at most {limit} characters")
    return value.strip()


def _parse_reply(content):
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object")
    return json.loads(content[start : end + 1])


def _shape(action, data):
    if action == "rewrite":
        title = data.get("title")
        notes = data.get("notes", "")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("no title")
        notes = notes if isinstance(notes, str) else ""
        return {
            "title": title.strip()[:MAX_TITLE],
            "notes": notes.strip()[:MAX_NOTES],
        }
    items = data.get("subtasks")
    if not isinstance(items, list):
        raise TypeError("no subtasks")
    subtasks = [
        item.strip()[:MAX_TITLE]
        for item in items
        if isinstance(item, str) and item.strip()
    ][:12]
    if not subtasks:
        raise ValueError("empty subtasks")
    return {"subtasks": subtasks}


def assist(request, transport=None):
    transport = transport or loopback_transport
    name = request.get("provider")
    provider, port = _provider(name, request.get("port"))
    action = request.get("action")
    if action not in PROMPTS:
        raise AiError(400, "action must be 'rewrite' or 'breakdown'")
    model = _text(request.get("model"), 200, "model")
    if not model or _is_cloud(model):
        raise AiError(400, "Choose a model that runs on this computer")
    title = _text(request.get("title"), MAX_TITLE, "title")
    if not title:
        raise AiError(400, "Give the task a name first")
    notes = _text(request.get("notes"), MAX_NOTES, "notes")
    # The browser names the model, so check it again before any task text leaves:
    # it must be in the same local-only list that status() offers.
    listed = status(name, port, transport)
    if model not in listed["models"]:
        if not listed["available"]:
            raise AiError(503, listed["reason"])
        raise AiError(400, "Choose a model that runs on this computer")
    messages = [
        {"role": "system", "content": PROMPTS[action]},
        {"role": "user", "content": json.dumps({"title": title, "notes": notes})},
    ]
    payload = {"model": model, "messages": messages, "stream": False}
    if name == "ollama":
        path = "/api/chat"
        payload["format"] = "json"
    else:
        path = "/v1/chat/completions"
    try:
        code, reply = transport("POST", port, path, payload)
    except TimeoutError as exc:
        raise AiError(504, "The local model took too long to reply") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise AiError(503, f"{provider['name']} stopped answering") from exc
    if code != 200:
        raise AiError(502, f"{provider['name']} returned HTTP {code}")
    try:
        message = (
            reply["message"] if name == "ollama" else reply["choices"][0]["message"]
        )
        return _shape(action, _parse_reply(message["content"]))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise AiError(
            502, "The model's reply could not be used. Try again or another model."
        ) from exc

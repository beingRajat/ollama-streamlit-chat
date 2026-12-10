"""End-to-end tests for app.py: AppTest + a stand-in Ollama HTTP server."""
import json
import socket
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).with_name("app.py"))
STATS = "42 tokens · 21.0 tok/s · 2.0s"  # eval_count=42, eval_duration=2s


class FakeOllama:
    """Implements GET /api/tags and POST /api/chat (streaming NDJSON or single JSON)."""

    def __init__(self):
        self.requests = []        # every /api/chat body, in order
        self.reply = "Hello from the fake model."
        self.thinking = "Let me think about that."
        self.summary = "SUMMARY-TEXT"
        self.fail = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, payload, ctype="application/json"):
                data = payload.encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/tags":
                    self._send(200, json.dumps({"models": [{"name": "test-model", "model": "test-model"}]}))
                else:
                    self._send(404, "{}")

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(body)
                if fake.fail:
                    return self._send(500, json.dumps({"error": "boom"}))
                if not body.get("stream", True):
                    msg = {"role": "assistant", "content": fake.summary}
                    return self._send(200, json.dumps({"model": body["model"], "message": msg, "done": True}))
                chunks = []
                if body.get("think"):
                    chunks.append({"role": "assistant", "content": "", "thinking": fake.thinking})
                half = len(fake.reply) // 2
                chunks += [{"role": "assistant", "content": fake.reply[:half]},
                           {"role": "assistant", "content": fake.reply[half:]}]
                lines = [{"model": body["model"], "message": m, "done": False} for m in chunks]
                lines.append({"model": body["model"], "message": {"role": "assistant", "content": ""},
                              "done": True, "done_reason": "stop",
                              "eval_count": 42, "eval_duration": 2_000_000_000})
                self._send(200, "".join(json.dumps(x) + "\n" for x in lines), "application/x-ndjson")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def chat_requests(self):
        return [r for r in self.requests if r.get("stream", True)]

    def summary_requests(self):
        return [r for r in self.requests if not r.get("stream", True)]


@pytest.fixture
def server():
    fake = FakeOllama()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "chat.db"


@pytest.fixture
def new_app(server, db_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_CHAT_URL", server.url)
    monkeypatch.setenv("CHAT_DB", str(db_path))
    return lambda: AppTest.from_file(APP, default_timeout=15).run()


def send(at, text):
    at.chat_input[0].set_value(text).run()
    assert not at.exception, at.exception
    return at


def chat_buttons(at):
    return [b for b in at.sidebar.button if b.key and b.key.startswith("chat_")]


def test_two_turn_history(new_app, server):
    at = new_app()
    send(at, "first question")
    send(at, "second question")

    body = server.chat_requests()[-1]
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("system", "You are a helpful assistant."),
        ("user", "first question"),
        ("assistant", server.reply),
        ("user", "second question"),
    ]
    assert body["options"] == {"temperature": 0.7, "num_ctx": 8192}
    assert body["think"] is False
    assert [m.markdown[0].value for m in at.chat_message] == [
        "first question", server.reply, "second question", server.reply]
    assert STATS in [c.value for c in at.caption]
    assert not [e for e in at.expander if e.label == "Thinking"]
    assert not [b for b in at.button if b.key == "stop"]  # Stop disappears once the reply is done
    assert "pending" not in at.session_state


def test_thinking_shown_when_on(new_app, server):
    at = new_app()
    at.toggle(key="think").set_value(True).run()
    send(at, "why?")

    assert server.chat_requests()[-1]["think"] is True
    thinking = [e for e in at.expander if e.label == "Thinking"]
    assert thinking and thinking[0].markdown[0].value == server.thinking
    # Thinking is persisted and shown again after a rerun from the DB.
    at.run()
    assert [e for e in at.expander if e.label == "Thinking"]


def test_persistence_across_instances(new_app, server):
    send(new_app(), "remember this chat please")
    st.cache_resource.clear()  # force a fresh DB connection

    at = new_app()
    assert not at.chat_message
    buttons = chat_buttons(at)
    assert [b.label for b in buttons] == ["remember this chat please"]
    buttons[0].click().run()
    assert [m.markdown[0].value for m in at.chat_message] == ["remember this chat please", server.reply]
    assert STATS in [c.value for c in at.caption]


def test_summary_triggers_and_is_used(new_app, server):
    server.reply = "word " * 600  # 3000 chars per reply -> fills a 4096-token context in 4 turns
    at = new_app()
    at.slider(key="num_ctx").set_value(4096).run()
    for i in range(1, 5):
        send(at, f"question {i}")

    # Turn 4 pushed the estimate over 75% of 4096: messages of turn 1 were summarized.
    [summary_req] = server.summary_requests()
    assert summary_req["think"] is False
    assert summary_req["options"]["temperature"] == 0
    assert "question 1" in summary_req["messages"][0]["content"]
    assert "question 2" not in summary_req["messages"][0]["content"]

    send(at, "question 5")
    msgs = server.chat_requests()[-1]["messages"]
    assert msgs[0]["role"] == "system" and "SUMMARY-TEXT" in msgs[0]["content"]
    contents = [m["content"] for m in msgs[1:]]
    assert "question 1" not in contents          # summarized -> no longer sent
    assert contents[0] == "question 2" and contents[-1] == "question 5"
    assert len(contents) == 7                    # last 6 unsummarized + new message
    # Summarized messages are still shown in the UI.
    assert "question 1" in [m.markdown[0].value for m in at.chat_message]
    assert any(c.value.startswith("Context ≈") for c in at.sidebar.caption)


def test_remember_updates_memory(new_app, server, db_path):
    at = new_app()
    send(at, "/remember I prefer metric units")

    assert server.chat_requests() == []                    # not sent to the model
    assert "I prefer metric units" in at.success[0].value  # confirmation
    assert at.text_area(key="memory").value == "I prefer metric units"
    assert not at.chat_message and not chat_buttons(at)    # not saved as a message

    send(at, "hello")
    system = server.chat_requests()[-1]["messages"][0]
    assert system["role"] == "system" and "I prefer metric units" in system["content"]
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2


def test_delete_chat(new_app, db_path):
    at = new_app()
    send(at, "delete me")
    assert len(chat_buttons(at)) == 1

    at.button(key="delete_chat").click().run()
    assert not chat_buttons(at) and not at.chat_message
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_failed_request_is_not_saved(new_app, server, db_path):
    server.fail = True
    at = new_app()
    send(at, "will fail")
    assert "Request failed" in at.error[0].value
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_server_down(db_path, monkeypatch):
    with socket.socket() as s:  # grab a free port, then close it so nothing listens there
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("OLLAMA_CHAT_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("CHAT_DB", str(db_path))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.error[0].value == "Can't reach Ollama — is the SSH tunnel open?"
    assert not at.chat_input

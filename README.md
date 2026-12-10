# Local LLM Chat

A lightweight, tested chat client for self-hosted LLMs served by [Ollama](https://ollama.com), built for a
remote GPU (for example a RunPod pod) reached over an SSH tunnel or Tailscale. The repository also ships a
locked-down launcher for [Open WebUI](https://github.com/open-webui/open-webui) and a script that joins the
GPU pod to a private Tailscale network.

## Features

- **Streaming chat** with Markdown rendering and a **Stop** button that discards the partial reply and puts
  your message back in the input for editing
- **Thinking mode**: the model's reasoning is shown in a collapsible panel
- **Per-reply stats**: tokens, tokens per second and generation time
- **Persistent conversations** in SQLite: create, reopen and delete chats
- **Rolling summary** that keeps long chats inside the model's context window
- **Long-term memory** shared by all chats: edit it in the sidebar or type `/remember <fact>`
- **Safe failure handling**: an unreachable server or failed request never leaves half-saved history
- Two small modules, standard-library `sqlite3`, no frameworks beyond Streamlit

## Architecture

```text
Browser ──> Streamlit app (app.py) ──> Ollama API ──> GPU pod (e.g. qwen3.5:9b)
                   │                    SSH tunnel  127.0.0.1:11435
                   ▼                    Tailscale   gpu-pod:11434
           SQLite (store.py, chat.db)
```

## Quick start

Requirements: Python 3.12+ and a reachable Ollama server.

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m streamlit run app.py
```

Then open http://localhost:8501. The app listens on localhost only (see `.streamlit/config.toml`).

### Configuration

| Variable          | Default                  | Purpose                              |
| ----------------- | ------------------------ | ------------------------------------ |
| `OLLAMA_CHAT_URL` | `http://127.0.0.1:11435` | Ollama server URL                    |
| `CHAT_DB`         | `./chat.db`              | SQLite database for chats and memory |

Model, system prompt, thinking, temperature and context size (`num_ctx`) are set in the sidebar.

### Connecting to a GPU pod

**SSH tunnel** (quick setup): forward the pod's Ollama port to the local port the app expects.

```bash
ssh -N -L 11435:127.0.0.1:11434 root@<POD_IP> -p <SSH_PORT> -i ~/.ssh/<KEY>
```

**Tailscale** (permanent): see [Tailscale](#tailscale-permanent-connection).

> Ollama has no authentication. Keep port 11434 private on the pod and reach it only through SSH or Tailscale.

## How context and memory work

Each request sends one system message (system prompt + long-term memory + conversation summary, whichever
exist), followed by the messages that have not been summarized yet.

After every reply the app estimates the context size as characters / 3.5. When it exceeds 75% of `num_ctx`,
all but the newest 6 messages are folded into the conversation summary with one non-streaming call
(temperature 0, at most 200 words, keeping facts, names, numbers and decisions). Summarized messages stay
visible in the UI but are no longer sent. The sidebar shows the current estimate and the summary.

Long-term memory is a single text block applied to every chat. `/remember <fact>` appends to it without
sending anything to the model.

## Tests

The suite drives the real app with Streamlit's `AppTest` against a stand-in Ollama server built on the
standard library's `http.server`, so it needs no GPU or network access.

```bash
pip install -r requirements-dev.txt
pytest
```

Covered: multi-turn history, thinking display, persistence across sessions, summary trigger and reuse,
`/remember`, chat deletion, failed requests not being saved, and the server-unreachable message.
GitHub Actions runs the suite on every push to `main` and on pull requests.

## Open WebUI (full-featured alternative)

For a richer interface (multiple model servers, document chat, user accounts), `scripts/start-openwebui.cmd`
runs Open WebUI against the same Ollama server with safe defaults: bound to localhost, data stored outside
the repository in `%LOCALAPPDATA%\open-webui`, and third-party telemetry disabled.

1. Install once: `uv tool install --python 3.12 open-webui`
2. Start: double-click `scripts\start-openwebui.cmd`, then open http://localhost:8080
3. First run: create your account (the first account becomes the admin), then open
   **Admin Settings → Models → Model Defaults → Model Parameters → Add parameter**, set
   **`num_ctx (Ollama)` = 16384** and **Save**.
   Open WebUI's built-in tools add about 6.5k tokens to every prompt, more than Ollama's default
   4096-token context allows.

Upgrade with `uv tool upgrade open-webui`. Back up by copying `%LOCALAPPDATA%\open-webui`. Any
OpenAI-compatible server (vLLM, llama.cpp, LM Studio) or provider (OpenRouter, Groq, Together) can be added
under **Admin Settings → Connections**.

## Tailscale (permanent connection)

Replaces the SSH tunnel with a private, auto-reconnecting network; nothing is exposed to the internet.
Installing Tailscale on Windows requires administrator rights.

1. Install Tailscale on your computer and sign in: https://tailscale.com/download
2. Create a one-off auth key in the Tailscale admin console under **Settings → Keys**
3. On the pod, run `TS_AUTHKEY=tskey-auth-... bash scripts/runpod-tailscale.sh`.
   After a pod restart, run `bash scripts/runpod-tailscale.sh` again; the key is only needed once.
4. Verify from your computer: `curl http://gpu-pod:11434/api/tags`
5. Point the clients at it: set `OLLAMA_CHAT_URL=http://gpu-pod:11434` for this app, and update the URL
   under **Admin Settings → Connections** in Open WebUI.

## Project structure

```text
.
├── app.py                      # Streamlit UI: chat, sidebar, summarization
├── store.py                    # SQLite persistence: conversations, messages, memory
├── test_app.py                 # End-to-end tests with a stand-in Ollama server
├── requirements.txt            # Runtime dependencies
├── requirements-dev.txt        # Runtime + test dependencies
├── .streamlit/config.toml      # Localhost-only server, usage stats off
├── scripts/
│   ├── start-openwebui.cmd     # Open WebUI launcher (Windows)
│   └── runpod-tailscale.sh     # Joins the GPU pod to your tailnet
└── .github/workflows/tests.yml # CI
```

## Privacy

Chat history and memory never leave your machine except as requests to your own model server. They are
stored in `chat.db` (this app) and `%LOCALAPPDATA%\open-webui` (Open WebUI), and are excluded from version
control.

## License

Released under the [MIT License](LICENSE).

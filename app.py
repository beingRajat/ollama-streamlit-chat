"""Streamlit chat UI for an Ollama server (reached via SSH tunnel), with SQLite history and memory."""
import os
from contextlib import closing

import ollama
import streamlit as st

import store

OLLAMA_URL = os.environ.get("OLLAMA_CHAT_URL", "http://127.0.0.1:11435")
DB_PATH = os.environ.get("CHAT_DB", "./chat.db")
KEEP_RECENT = 6          # newest messages that are never summarized
SUMMARY_AT = 0.75        # summarize when the context estimate exceeds this share of num_ctx
SUMMARY_PROMPT = """Update the running summary of a conversation.
Merge the existing summary with the new messages into one summary of at most 200 words.
Keep facts, names, numbers and decisions. Reply with the summary only.

Existing summary:
{summary}

New messages:
{transcript}"""

st.set_page_config(page_title="Local LLM Chat", page_icon="💬")


@st.cache_resource
def get_db(path):
    return store.connect(path)


@st.cache_resource
def get_client(url):
    return ollama.Client(host=url)


db, client = get_db(DB_PATH), get_client(OLLAMA_URL)
state = st.session_state
state.setdefault("conv_id", None)


# --- Widget callbacks (run before the script body on the next rerun) ---
def open_chat(cid):
    state.conv_id = cid


def delete_chat():
    store.delete_conversation(db, state.conv_id)
    state.conv_id = None


def save_memory():
    store.set_memory(db, state.memory)


def stop_reply():
    """Stop button: its rerun interrupts the stream; put the unsaved message back in the input."""
    if prompt := state.pop("pending", None):  # None if the reply already finished and was saved
        state.chat_input = prompt
        state.stopped = True


# --- Helpers ---
def estimate_tokens(text):
    return round(len(text) / 3.5)


def system_text(conv):
    """System prompt + long-term memory + conversation summary, whichever exist."""
    parts = [system_prompt.strip()]
    if memory := store.get_memory(db):
        parts.append(f"Long-term memory about the user:\n{memory}")
    if conv and conv["summary"]:
        parts.append(f"Summary of the earlier conversation:\n{conv['summary']}")
    return "\n\n".join(p for p in parts if p)


def context_tokens(conv, rows):
    return estimate_tokens(system_text(conv) + "".join(m["content"] for m in rows))


def format_stats(chunk):
    if not chunk or not chunk.eval_count or not chunk.eval_duration:
        return None
    secs = chunk.eval_duration / 1e9
    return f"{chunk.eval_count} tokens · {chunk.eval_count / secs:.1f} tok/s · {secs:.1f}s"


def render(msg):
    with st.chat_message(msg["role"]):
        if msg["thinking"]:
            st.expander("Thinking").markdown(msg["thinking"])
        st.markdown(msg["content"])
        if msg["stats"]:
            st.caption(msg["stats"])


def send(prompt):
    """Stream a reply; persist the turn only if the request succeeds."""
    cid = state.conv_id
    conv = store.get_conversation(db, cid) if cid else None
    history = store.get_messages(db, cid, unsummarized_only=True) if cid else []
    messages = [{"role": m["role"], "content": m["content"]} for m in history]
    messages.append({"role": "user", "content": prompt})
    if sys_text := system_text(conv):
        messages.insert(0, {"role": "system", "content": sys_text})

    with st.chat_message("user"):
        st.markdown(prompt)
    state.pending = prompt  # cleared once saved; lets Stop restore it
    with st.chat_message("assistant"):
        head, body, stop_slot = st.container(), st.empty(), st.empty()
        stop_slot.button("Stop", key="stop", icon=":material/stop_circle:", on_click=stop_reply)
        reply = thinking = ""
        think_box = final = None
        try:
            # closing(): if Stop interrupts the loop, drop the HTTP stream so Ollama stops generating.
            with closing(client.chat(model=model, messages=messages, stream=True, think=think,
                                     options={"temperature": temperature, "num_ctx": num_ctx})) as stream:
                for chunk in stream:
                    if chunk.message.thinking:
                        think_box = think_box or head.expander("Thinking").empty()
                        thinking += chunk.message.thinking
                        think_box.markdown(thinking)
                        if not reply:
                            body.markdown("_Thinking…_")
                    if chunk.message.content:
                        reply += chunk.message.content
                        body.markdown(reply + "▌")
                    final = chunk
        except Exception as e:  # connection drop, HTTP error, model error...
            body.empty()
            stop_slot.empty()
            st.error(f"Request failed: {e}")
            return
        stop_slot.empty()
        body.markdown(reply)
        stats = format_stats(final)
        if stats:
            st.caption(stats)

    state.conv_id = store.save_turn(db, cid, prompt, reply, thinking or None, stats)
    state.pop("pending", None)  # saved: a late Stop click must not restore it
    maybe_summarize(state.conv_id)


def maybe_summarize(cid):
    """Fold all but the newest messages into the rolling summary when context gets too full."""
    conv = store.get_conversation(db, cid)
    rows = store.get_messages(db, cid, unsummarized_only=True)
    if len(rows) <= KEEP_RECENT or context_tokens(conv, rows) <= SUMMARY_AT * num_ctx:
        return
    old = rows[:-KEEP_RECENT]
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in old)
    prompt = SUMMARY_PROMPT.format(summary=conv["summary"] or "(none)", transcript=transcript)
    with st.spinner("Summarizing older messages…"):
        try:
            resp = client.chat(model=model, messages=[{"role": "user", "content": prompt}],
                               think=False, options={"temperature": 0, "num_ctx": num_ctx})
        except Exception as e:
            st.warning(f"Summarization failed: {e}")
            return
    store.set_summary(db, cid, resp.message.content.strip(), [m["id"] for m in old])


# --- Connection check ---
try:
    models = [m.model for m in client.list().models]
except Exception:
    st.error("Can't reach Ollama — is the SSH tunnel open?")
    st.stop()

# --- Sidebar: settings now; chat list and memory/context filled after the reply is handled ---
with st.sidebar:
    st.button("➕ New chat", on_click=open_chat, args=(None,), width="stretch")
    chat_list = st.container()
    st.divider()
    model = st.selectbox("Model", models, key="model")
    system_prompt = st.text_area("System prompt", "You are a helpful assistant.", key="system_prompt")
    think = st.toggle("Thinking", key="think")
    temperature = st.slider("Temperature", 0.0, 2.0, 0.7, 0.05, key="temperature")
    num_ctx = st.slider("num_ctx", 4096, 32768, 8192, 1024, key="num_ctx")
    st.divider()
    memory_box = st.container()

# --- Main: history + new input ---
if state.conv_id and not store.get_conversation(db, state.conv_id):
    state.conv_id = None  # deleted elsewhere
for m in store.get_messages(db, state.conv_id) if state.conv_id else []:
    render(m)
if state.pop("stopped", False):
    st.info("Stopped. Nothing was saved. Your message is back in the box below to edit and resend.",
            icon=":material/stop_circle:")

if prompt := st.chat_input("Message  ·  /remember <fact> saves to memory", key="chat_input"):
    if prompt.startswith("/remember "):
        fact = prompt.removeprefix("/remember ").strip()
        if fact:
            store.append_memory(db, fact)
            st.success(f"Saved to memory: {fact}")
    else:
        send(prompt)

# --- Sidebar (late): reflects anything created or changed above ---
with chat_list:
    for c in store.list_conversations(db):
        st.button(c["title"], key=f"chat_{c['id']}", on_click=open_chat, args=(c["id"],),
                  type="primary" if c["id"] == state.conv_id else "secondary", width="stretch")
    if state.conv_id:
        st.button("🗑️ Delete chat", key="delete_chat", on_click=delete_chat, width="stretch")

with memory_box:
    state.memory = store.get_memory(db)  # keep the widget in sync with the DB (e.g. after /remember)
    st.text_area("Memory", key="memory", on_change=save_memory,
                 help="Applied to every chat. Add a line with /remember <fact>.")
    conv = store.get_conversation(db, state.conv_id) if state.conv_id else None
    rows = store.get_messages(db, state.conv_id, unsummarized_only=True) if conv else []
    st.caption(f"Context ≈ {context_tokens(conv, rows)} / {num_ctx} tokens")
    with st.expander("Conversation summary"):
        st.markdown(conv["summary"] if conv and conv["summary"] else "_No summary yet._")

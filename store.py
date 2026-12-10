"""SQLite persistence for conversations, messages and long-term memory."""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    summary TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    thinking TEXT,
    stats TEXT,
    summarized INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY CHECK (id = 1), text TEXT);
"""


def connect(path):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # enables ON DELETE CASCADE
    conn.executescript(SCHEMA)
    return conn


def list_conversations(conn):
    return conn.execute(
        "SELECT id, title FROM conversations ORDER BY updated_at DESC, id DESC").fetchall()


def get_conversation(conn, cid):
    return conn.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()


def delete_conversation(conn, cid):
    with conn:
        conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))


def get_messages(conn, cid, unsummarized_only=False):
    sql = "SELECT * FROM messages WHERE conversation_id = ?"
    if unsummarized_only:
        sql += " AND summarized = 0"
    return conn.execute(sql + " ORDER BY id", (cid,)).fetchall()


def save_turn(conn, cid, user_text, reply, thinking, stats):
    """Atomically store a user message + its reply; creates the conversation if cid is None."""
    with conn:
        if cid is None:
            title = " ".join(user_text.split())[:40]
            cid = conn.execute("INSERT INTO conversations (title) VALUES (?)", (title,)).lastrowid
        conn.execute("INSERT INTO messages (conversation_id, role, content) VALUES (?, 'user', ?)",
                     (cid, user_text))
        conn.execute("INSERT INTO messages (conversation_id, role, content, thinking, stats) "
                     "VALUES (?, 'assistant', ?, ?, ?)", (cid, reply, thinking, stats))
        conn.execute("UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (cid,))
    return cid


def set_summary(conn, cid, summary, message_ids):
    """Store the rolling summary and mark the messages it covers as summarized."""
    with conn:
        conn.execute("UPDATE conversations SET summary = ? WHERE id = ?", (summary, cid))
        conn.executemany("UPDATE messages SET summarized = 1 WHERE id = ?",
                         [(i,) for i in message_ids])


def get_memory(conn):
    row = conn.execute("SELECT text FROM memory WHERE id = 1").fetchone()
    return (row["text"] or "") if row else ""


def set_memory(conn, text):
    with conn:
        conn.execute("INSERT INTO memory (id, text) VALUES (1, ?) "
                     "ON CONFLICT(id) DO UPDATE SET text = excluded.text", (text,))


def append_memory(conn, fact):
    set_memory(conn, f"{get_memory(conn)}\n{fact}".strip())

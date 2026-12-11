"""
TelePort2PI — Memory System
Per-user long-term memory with embedding-based semantic retrieval.

Storage: SQLite (data/memory.db next to the legacy data/memory.json path).
A power cut mid-write can no longer corrupt the store (WAL + transactions),
and concurrent access is serialized by the DB instead of a fragile JSON
rewrite. A pre-existing memory.json is migrated automatically on first use.

Embeddings are cached per text (hash → vector) and batch-fetched, so
retrieval no longer re-embeds every memory on every message. The cache
is bounded (LRU, EMBED_CACHE_MAX entries): every user query embedding
would otherwise accumulate in RAM forever on a small Pi.
"""

import hashlib
import json
from collections import OrderedDict
import logging
import math
import os
import sqlite3
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────
MAX_MEMORIES_PER_USER = 50
TOP_K_MEMORIES = 3
SIMILARITY_THRESHOLD = 0.4          # below this score, memory is ignored
MEMORY_TRIGGER_PHRASES = (
    "remember ",
    "save this",
    "note that ",
    "note: ",
    "don't forget ",
    "keep in mind ",
)
EMBED_MODEL = "nomic-embed-text"    # pulled separately: ollama pull nomic-embed-text
EMBED_CACHE_MAX = 512               # LRU cap for the in-memory embedding cache

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    embedding TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_memories_hash ON memories(text_hash);
"""


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _db_path(json_path: str) -> str:
    """SQLite path next to the legacy JSON path (data/memory.json → .db)."""
    if json_path.endswith(".json"):
        return json_path[: -len(".json")] + ".db"
    return json_path + ".db"


class MemoryManager:
    """
    Per-user long-term memory backed by SQLite.

    Public API is unchanged from the JSON version:
    detect_memory_intent / add_memory / retrieve_relevant / list_memories /
    delete_memory / clear_memories / build_memory_context.
    """

    def __init__(self, data_path: str, ollama_base_url: str):
        # data_path kept for API compatibility (callers pass memory.json);
        # the real DB lives beside it as memory.db.
        self.data_path = data_path
        self.db_path = _db_path(data_path)
        self.ollama_base_url = ollama_base_url.rstrip("/")
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._lock = threading.RLock()
        self._embed_cache: OrderedDict[str, list[float]] = OrderedDict()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            # WAL was promised in the module docstring but never set:
            # it is what makes a power cut mid-write safe on the Pi.
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
            self._migrate_json_if_present()

    # ── Public API ───────────────────────────────────────────

    def detect_memory_intent(self, text: str) -> Optional[str]:
        """
        Check if the message is asking to store something.
        Returns the text to remember (stripped of trigger phrase), or None.
        """
        lower = text.lower()
        for phrase in MEMORY_TRIGGER_PHRASES:
            if lower.startswith(phrase):
                memory_text = text[len(phrase):].strip()
                if memory_text:
                    return memory_text
        return None

    def add_memory(self, user_id: int, text: str) -> bool:
        """
        Store a new memory for the user. Returns True on success.
        Embeddings are generated if the embed model is available; otherwise stored as None.
        """
        uid = str(user_id)
        thash = _text_hash(text)

        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM memories WHERE user_id = ? AND text_hash = ? LIMIT 1",
                (uid, thash),
            ).fetchone()
            if existing:
                logger.debug("Memory already exists for user %s: %s", uid, text[:60])
                return False

        embedding = self._get_embeddings([text])
        emb_json = json.dumps(embedding[0]) if embedding and embedding[0] is not None else None

        with self._lock:
            self._conn.execute(
                "INSERT INTO memories (user_id, text, text_hash, embedding, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (uid, text, thash, emb_json, time.time()),
            )
            # Enforce per-user limit (drop oldest beyond the cap)
            self._conn.execute(
                "DELETE FROM memories WHERE user_id = ? AND id NOT IN "
                "(SELECT id FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
                (uid, uid, MAX_MEMORIES_PER_USER),
            )
            self._conn.commit()
        logger.info("Stored memory for user %s: %s", uid, text[:60])
        return True

    def retrieve_relevant(self, user_id: int, query: str) -> list[str]:
        """
        Return up to TOP_K_MEMORIES memory texts most relevant to the query.
        Falls back to recency-based retrieval if embeddings unavailable.
        """
        uid = str(user_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, text_hash, embedding FROM memories "
                "WHERE user_id = ? ORDER BY created_at ASC",
                (uid,),
            ).fetchall()
        if not rows:
            return []

        query_embs = self._get_embeddings([query])
        query_embedding = query_embs[0] if query_embs else None

        if query_embedding is None:
            # No embed model — return last TOP_K recent memories
            return [r["text"] for r in rows[-TOP_K_MEMORIES:]]

        # Batch-embed any memories stored without a vector (one request),
        # then score against the cache.
        missing = [r for r in rows if not r["embedding"]]
        if missing:
            texts = [r["text"] for r in missing]
            embs = self._get_embeddings(texts)
            if embs:
                with self._lock:
                    for row, emb in zip(missing, embs):
                        if emb is not None:
                            self._conn.execute(
                                "UPDATE memories SET embedding = ? WHERE id = ?",
                                (json.dumps(emb), row["id"]),
                            )
                    self._conn.commit()

        scored = []
        for row in rows:
            emb_json = row["embedding"]
            emb = None
            if emb_json:
                try:
                    emb = json.loads(emb_json)
                except (json.JSONDecodeError, TypeError):
                    emb = None
            if emb is None:
                emb = self._embed_cache.get(row["text_hash"])
            if emb:
                score = _cosine_similarity(query_embedding, emb)
                if score >= SIMILARITY_THRESHOLD:
                    scored.append((score, row["text"]))

        scored.sort(reverse=True, key=lambda x: x[0])
        return [text for _, text in scored[:TOP_K_MEMORIES]]

    def list_memories(self, user_id: int) -> list[str]:
        """Return all stored memory texts for a user (no embeddings)."""
        uid = str(user_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT text FROM memories WHERE user_id = ? ORDER BY created_at ASC",
                (uid,),
            ).fetchall()
        return [r["text"] for r in rows]

    def delete_memory(self, user_id: int, fragment: str) -> bool:
        """
        Delete a memory whose text contains `fragment` (case-insensitive).
        Returns True if something was deleted.
        """
        uid = str(user_id)
        # Escape LIKE metacharacters so a fragment containing % or _
        # matches literally instead of deleting unintended memories.
        escaped = (
            fragment.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memories WHERE user_id = ? AND lower(text) LIKE ? ESCAPE '\\'",
                (uid, f"%{escaped}%"),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def clear_memories(self, user_id: int) -> int:
        """Wipe all memories for a user. Returns count deleted."""
        uid = str(user_id)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memories WHERE user_id = ?", (uid,)
            )
            self._conn.commit()
            return cur.rowcount

    # ── Prompt Helper ────────────────────────────────────────

    def build_memory_context(self, user_id: int, query: str) -> str:
        """
        Return a formatted memory block ready for prompt injection,
        or an empty string if no relevant memories found.
        """
        relevant = self.retrieve_relevant(user_id, query)
        if not relevant:
            return ""
        lines = "\n".join(f"- {m}" for m in relevant)
        return f"Relevant context about the user:\n{lines}\n"

    # ── Migration ────────────────────────────────────────────

    def _migrate_json_if_present(self) -> None:
        """One-time import of a legacy data/memory.json store (if any)."""
        json_path = self.data_path
        if not os.path.exists(json_path):
            return
        try:
            count = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        except sqlite3.Error:
            count = 0
        if count:
            return  # DB already populated — nothing to migrate
        try:
            with open(json_path, "r") as f:
                raw = f.read().strip()
            if not raw:
                return
            store = json.loads(raw)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Legacy memory.json unreadable (%s) — skipping migration", e)
            return

        migrated = 0
        for uid, payload in (store or {}).items():
            for mem in (payload or {}).get("memories", []) or []:
                text = mem.get("text")
                if not text:
                    continue
                emb = mem.get("embedding")
                self._conn.execute(
                    "INSERT INTO memories (user_id, text, text_hash, embedding, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        str(uid),
                        text,
                        _text_hash(text),
                        json.dumps(emb) if emb is not None else None,
                        float(mem.get("created_at") or time.time()),
                    ),
                )
                migrated += 1
        if migrated:
            self._conn.commit()
            logger.info("Migrated %d memories from legacy memory.json to SQLite", migrated)
            # Keep the JSON as a read-only archive; never overwrite it again.
            try:
                os.rename(json_path, json_path + ".migrated")
            except OSError:
                pass

    # ── Embeddings (cached + batched) ────────────────────────

    def _get_embeddings(self, texts: list[str]) -> list[Optional[list[float]]]:
        """Embed texts via Ollama /api/embed, using the in-memory cache.

        Returns a list aligned with *texts* (None entries = unavailable).
        Batches cache misses into as few requests as possible.
        """
        results: list[Optional[list[float]]] = [None] * len(texts)
        miss_idx: list[int] = []
        miss_texts: list[str] = []
        cache = self._embed_cache
        for i, text in enumerate(texts):
            key = _text_hash(text)
            cached = cache.get(key)
            if cached is not None:
                cache.move_to_end(key)  # LRU touch
                results[i] = cached
            else:
                miss_idx.append(i)
                miss_texts.append(text)

        if not miss_texts:
            return results

        try:
            import requests

            resp = requests.post(
                f"{self.ollama_base_url}/api/embed",
                json={"model": EMBED_MODEL, "input": miss_texts},
                timeout=30,
            )
            if resp.status_code != 200:
                logger.debug("Embedding endpoint returned %s", resp.status_code)
                return results
            data = resp.json()
            embeddings = data.get("embeddings") or []
            for idx, emb in zip(miss_idx, embeddings):
                if emb:
                    results[idx] = emb
                    cache[_text_hash(texts[idx])] = emb
            # Newest entries sit at the end; drop least-recently-used.
            while len(cache) > EMBED_CACHE_MAX:
                cache.popitem(last=False)
        except Exception as e:
            logger.debug("Embedding unavailable (%s) — falling back to recency", e)
        return results

    def _get_embedding(self, text: str) -> Optional[list[float]]:
        """Single-text convenience wrapper (kept for compatibility)."""
        embs = self._get_embeddings([text])
        return embs[0] if embs else None

    # ── Legacy JSON helpers (kept for reference/tests) ──────

    def _load(self) -> dict:
        """Legacy JSON loader — SQLite is authoritative now."""
        if os.path.exists(self.data_path):
            try:
                with open(self.data_path, "r") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError):
                return {}
        return {}

    def _save(self) -> None:
        """Legacy no-op: writes are transactional in SQLite now."""
        logger.debug("memory._save() called — no-op (SQLite store is authoritative)")


# ── Math Helper ──────────────────────────────────────────────

def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors (pure Python)."""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    mag_a = math.sqrt(sum(x * x for x in a))
    mag_b = math.sqrt(sum(y * y for y in b))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)

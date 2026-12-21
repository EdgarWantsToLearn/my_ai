"""
Long-term memory using ChromaDB (local, no API key needed).
Three collections:
  - conversations : past Q&A exchanges
  - knowledge     : documents you feed to the AI
  - corrections   : user-validated fixes (highest priority, searched first)
"""

import hashlib
from agent.operations import before_commit
from agent.receipts import Receipts
from functools import wraps
import os
import re
import threading
from datetime import datetime
import uuid

try:
    import chromadb
    from chromadb.utils import embedding_functions
    from chromadb.config import Settings
except ImportError:  # pragma: no cover - exercised in CI environments without chromadb
    chromadb = None
    embedding_functions = None
    Settings = None

try:
    from chromadb.utils.embedding_functions.ollama_embedding_function import (
        OllamaEmbeddingFunction as _ChromaOllamaEF,
    )
    _OLLAMA_EF_AVAILABLE = True
except ImportError:
    _ChromaOllamaEF = None
    _OLLAMA_EF_AVAILABLE = False

from config import OLLAMA_BASE_URL, OLLAMA_EMBED_MODEL

_QUERY_WORDS = {"remember", "correction", "question", "what", "which", "where", "when", "why", "how", "this", "that", "project", "session", "from", "have", "does", "quel", "quelle", "quels", "quelles", "est", "pour", "dans", "avec", "projet", "code", "name", "nom", "the", "des", "une", "les", "notre", "votre", "please", "private", "phrase", "information", "fact"}


class PublicInputError(ValueError):
    """An input error safe to return to the client."""


def _with_current_sources(write):
    """Serialize derived writes with corrections and reject outdated versions."""
    @wraps(write)
    def checked(self, *args, **kwargs):
        refs = kwargs.get("refs") or getattr(args[0] if args else kwargs.get("exchange_text"), "refs", {})
        if not refs:
            return write(self, *args, **kwargs)
        with self._fact_lock:
            facts = [key[4:] for key in refs if not key.startswith("ref_doc_")]
            current = self.document_refs() if len(facts) != len(refs) else {}
            if facts:
                row = self.knowledge.get(ids=facts, include=["metadatas"])
                current.update({"ref_" + k: v.get("timestamp") for k, v in zip(row["ids"], row["metadatas"])})
            if any(current.get(k) != v for k, v in refs.items()):
                raise PublicInputError("Memory changed during this turn. Please retry.")
            return write(self, *args, **kwargs)
    return checked


class RetrievedText(str):
    """Text with project source versions, kept out of the model prompt."""

    def __new__(cls, text, refs):
        obj = super().__new__(cls, text)
        obj.refs = refs
        return obj


class MemoryUnavailableError(RuntimeError):
    """The memory store could not answer a search; an empty search is different."""


def _document_chunk_id(source: str, chunk_index: int) -> str:
    """Stable source and position let a replay update the same fragment."""
    payload = f"{source}\0{chunk_index}".encode("utf-8")
    return "doc-" + hashlib.sha256(payload).hexdigest()


def _relevant_results(query: str, results: dict, max_distance: float = 0.50, *, document_refs=None):
    """Use named anchors or shared topic words to exclude unrelated memories."""
    words = re.findall(r"\b[\w-]+\b", query)
    identifiers = {w.casefold() for w in words
                   if (any(c.isdigit() for c in w) or (w[:1].isupper() and len(w) > 3))
                   and w.casefold() not in _QUERY_WORDS}
    topic_words = {w.casefold() for w in words if len(w) >= 4 and w.casefold() not in _QUERY_WORDS}
    # Adjacent proper names qualify one another. Keep separately named
    # subjects independent when a question compares two entities.
    compounds = []
    for group in re.findall(r"\b[A-ZÀ-ÖØ-Þ][\w-]+(?:[ \t]+[A-ZÀ-ÖØ-Þ][\w-]+)+", query):
        tokens = set(group.casefold().split()) - _QUERY_WORDS - {
            "compare", "comparer", "give", "show", "tell", "donne", "affiche", "rappelle", "explain", "explique",
        }
        if len(tokens) > 1:
            compounds.append(tokens)
    documents, distances, metadata = results["documents"][0], results["distances"][0], results["metadatas"][0]
    versions = None
    kept = []
    for i, (doc, distance, meta) in enumerate(zip(documents, distances, metadata)):
        doc_words = {w.casefold() for w in re.findall(r"\b[\w-]+\b", doc)}
        if any(group & doc_words and not group <= doc_words for group in compounds) and not any(
                group <= doc_words for group in compounds):
            continue
        if identifiers and not identifiers.intersection(doc_words):
            continue
        limit = max_distance if identifiers or topic_words.intersection(doc_words) else 0.30
        if distance <= limit:
            refs = {k: v for k, v in (meta or {}).items() if k.startswith("ref_")}
            if (meta or {}).get("source") == "user_memory" and results.get("ids"):
                refs["ref_" + results["ids"][0][i]] = meta.get("timestamp", "")
            if (meta or {}).get("kind") == "versioned":
                refs["ref_doc_" + meta["generation"]] = meta["generation"]
            if document_refs and any(k.startswith("ref_doc_") for k in refs):
                if versions is None:
                    versions = document_refs()
                if any(versions.get(k) != v for k, v in refs.items() if k.startswith("ref_doc_")):
                    continue
            kept.append((RetrievedText(doc, refs) if refs else doc, distance, meta))
    return ([v[0] for v in kept], [v[1] for v in kept], [v[2] for v in kept])


# Word limits used when condensing a dropped exchange into a summary.
_SUMMARY_Q_WORDS = 40
_SUMMARY_A_WORDS = 100

# Similarity threshold for near-duplicate detection in the knowledge base.
# ChromaDB returns squared L2 distance; for unit-norm embeddings the relation holds:
#   squared_L2 = 2 * (1 - cosine_similarity)  →  0.10 ≈ cosine_sim ≥ 0.95
# Applies to nomic-embed-text, mxbai-embed-large, and all-MiniLM-L6-v2.
#
# ⚠  MIGRATION NOTE: existing ChromaDB vectors were built with all-MiniLM-L6-v2
#    (DefaultEmbeddingFunction).  The constructor now falls back to the
#    persisted/default embedding space if it detects that the existing
#    collections were created that way, so restored backups can still be
#    opened without a manual rebuild.  If you want to migrate to a new
#    embedding backend, rebuild data/chroma_db explicitly.
_NEAR_DUPLICATE_THRESHOLD = 0.10


class Memory:
    def __init__(self, persist_dir: str | None = None):
        if persist_dir is None:
            persist_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "chroma_db")
        self._fact_lock = threading.RLock()
        if chromadb is None or embedding_functions is None:
            raise RuntimeError(
                "chromadb is required to use Memory. Install project dependencies before running the agent."
            )

        from agent.chroma_runtime import prepare_chroma, require_ready
        require_ready(persist_dir)
        prepare_chroma()
        self.client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(
                is_persistent=True,
                persist_directory=persist_dir,
                chroma_query_request_timeout_seconds=30,
                chroma_sysdb_request_timeout_seconds=30,
                chroma_logservice_request_timeout_seconds=30,
            ),
        )
        if _OLLAMA_EF_AVAILABLE:
            self.ef = _ChromaOllamaEF(
                url=OLLAMA_BASE_URL,
                model_name=OLLAMA_EMBED_MODEL,
            )
        else:
            self.ef = embedding_functions.DefaultEmbeddingFunction()

        try:
            self.conversations = self._open_collection("conversations")
            self.knowledge     = self._open_collection("knowledge")
            self.corrections   = self._open_collection("corrections")
        except RuntimeError as exc:
            if _OLLAMA_EF_AVAILABLE and "persisted: default" in str(exc):
                self.ef = embedding_functions.DefaultEmbeddingFunction()
                self.conversations = self._open_collection("conversations")
                self.knowledge     = self._open_collection("knowledge")
                self.corrections   = self._open_collection("corrections")
            else:
                raise

        from agent.documents import Documents
        self.documents = Documents(persist_dir, self.knowledge, getattr(self.ef, "model_name", "all-MiniLM-L6-v2"))
        self.receipts = Receipts(persist_dir)
        self.revision = 0
        self.documents.lock = self._fact_lock
        self.documents.invalidate = self._retire_document
        self.documents.recover()

    def document_refs(self):
        return {"ref_doc_" + row["generation"]: row["generation"]
                for row in self.documents.active().values() if row.get("count")}

    def _retire_document(self, generation):
        self.revision += 1
        self._invalidate_refs("doc_" + generation, generation)

    def _open_collection(self, name: str):
        """
        Open or create a ChromaDB collection with self.ef.

        If the stored embedding-function config conflicts with self.ef, we refuse
        to auto-delete the existing collection.  Instead, the caller may choose to
        fall back to a compatible embedding backend.  That avoids silent data
        loss while still allowing restored backups to open.
        """
        try:
            return self.client.get_or_create_collection(
                name=name,
                embedding_function=self.ef,
            )
        except ValueError as exc:
            if "Embedding function conflict" not in str(exc):
                raise
            import logging
            logging.getLogger("ai_agent.memory").warning(
                "Embedding function changed for '%s' collection. "
                "Refusing to auto-delete data; falling back to a compatible "
                "embedding backend or re-run ingest.py after migrating the "
                "existing knowledge base.",
                name,
            )
            raise RuntimeError(
                f"Embedding function conflict for '{name}': {exc}"
            ) from exc

    # ── Conversations ──────────────────────────────────────────────────────────

    @staticmethod
    def _delete_linked(collection, where):
        while ids := collection.get(where=where, limit=500, include=[])["ids"]:
            collection.delete(ids=ids)
            if collection.get(ids=ids, include=[])["ids"]:
                raise MemoryUnavailableError("Source cleanup failed.")

    def _invalidate_refs(self, entry_id, timestamp):
        for collection in (self.conversations, self.knowledge, self.corrections):
            self._delete_linked(collection, {"ref_" + entry_id: timestamp})

    @_with_current_sources
    def save_exchange(self, user_msg: str, ai_msg: str, session_id: str = "default", fact_id: str | None = None, refs=None):
        """Save a question + answer pair to long-term memory with utility_score=1."""
        doc = f"User: {user_msg}\nAssistant: {ai_msg}"
        entry_id = str(uuid.uuid4())
        self.conversations.add(
            documents=[doc],
            ids=[entry_id],
            metadatas=[{
                "session": session_id,
                "timestamp": datetime.now().isoformat(),
                "utility_score": 1,
                **(refs or {}),
                **({"fact_id": fact_id} if fact_id else {}),
            }],
        )
        return entry_id

    def rate_exchange(self, entry_id, session_id):
        with self._fact_lock:
            row = self.conversations.get(ids=[entry_id], include=["metadatas"])
            if not row["ids"] or row["metadatas"][0].get("session") != session_id:
                raise PublicInputError("Unknown exchange in this session.")
            self.conversations.update(ids=[entry_id], metadatas=[{"utility_score": 5}])

    def purge_private(self, cutoff, *, confirm=False):
        """Offline maintenance only. Preview by default, skip undated records."""
        count = 0
        with self._fact_lock:
            for collection, where in (
                (self.conversations, {"session": {"$ne": ""}}),
                (self.corrections, {"scope": "session"}),
                (self.knowledge, {"source": "summary"}),
            ):
                offset = 0
                while True:
                    rows = collection.get(where=where, limit=500, offset=offset, include=["metadatas"])
                    if not rows["ids"]:
                        break
                    expired = [key for key, meta in zip(rows["ids"], rows["metadatas"])
                               if meta.get("session") and meta.get("timestamp")
                               and datetime.fromisoformat(meta["timestamp"]) < cutoff]
                    count += len(expired)
                    offset += len(rows["ids"])
                    if confirm and expired:
                        collection.delete(ids=expired)
                        if collection.get(ids=expired, include=[])["ids"]:
                            raise MemoryUnavailableError("Private purge incomplete.")
                        offset -= len(expired)
        return count

    def search_conversations(self, query: str, n: int = 3, session_id: str | None = None) -> list[str]:
        fetch = max(n, 8)
        try:
            results = self.conversations.query(
                query_texts=[query],
                n_results=fetch,
                where={"session": session_id} if session_id else None,
                include=["documents", "distances", "metadatas"],
            )
        except Exception as exc:
            raise MemoryUnavailableError("Conversation search unavailable") from exc
        if not results["documents"]:
            return []
        docs, distances, metadatas = _relevant_results(query, results, document_refs=self.document_refs)
        return _rerank_by_recency(
            docs,
            distances,
            metadatas,
            n=n,
            recency_weight=0.25,   # reduced to make room for utility
            utility_weight=0.20,   # validated answers rise above trivial chatter
        )

    # ── Knowledge base ─────────────────────────────────────────────────────────

    def add_document(
        self,
        text: str,
        source: str = "manual",
        chunk_size: int = 500,
        content_hash: str = "",
    ):
        """Add a document to the knowledge base, split into chunks."""
        chunks = _split_text(text, chunk_size)
        for i, chunk in enumerate(chunks):
            self.knowledge.add(
                documents=[chunk],
                ids=[str(uuid.uuid4())],
                metadatas=[{"source": source, "chunk": i, "content_hash": content_hash,
                            "timestamp": datetime.now().isoformat()}],
            )
        return len(chunks)

    def _verify_fact(self, entry_id, expected):
        row = self.knowledge.get(ids=[entry_id], include=["documents"])
        if row["ids"] != [entry_id] or row["documents"] != [expected]:
            raise MemoryUnavailableError("Project memory could not be verified.")

    def add_user_fact(self, text: str, operation_id=None) -> str:
        with self._fact_lock:
            entry_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "fact:" + operation_id) if operation_id else uuid.uuid4())
            rows = self.knowledge.get(where={"source": "user_memory"}, include=["documents"])
            for key, doc in zip(rows["ids"], rows["documents"]):
                if key == entry_id and doc != text:
                    raise PublicInputError("Operation already used.")
                if doc == text:
                    return key
            before_commit()
            self.knowledge.add(
                documents=[text], ids=[entry_id],
                metadatas=[{"source": "user_memory", "chunk": 0, "content_hash": "",
                            "timestamp": datetime.now().isoformat()}],
            )
            self._verify_fact(entry_id, text)
            return entry_id

    def is_document_known(self, content_hash: str) -> bool:
        """Return True if a document with this MD5 hash is already in the knowledge base."""
        if not content_hash:
            return False
        results = self.knowledge.get(where={"content_hash": content_hash})
        return len(results["ids"]) > 0

    def chunk_text(self, text: str, chunk_size: int = 500) -> list[str]:
        """Split text into overlapping chunks. Public wrapper used by ingest.py."""
        return _split_text(text, chunk_size)

    def is_chunk_known(self, chunk_hash: str) -> bool:
        """Return True if a chunk with this MD5 hash is already in the knowledge base."""
        if not chunk_hash:
            return False
        results = self.knowledge.get(where={"content_hash": chunk_hash})
        return len(results["ids"]) > 0

    def add_chunk(self, text: str, source: str, chunk_index: int):
        """Add a single chunk to the knowledge base with a timestamp."""
        self.knowledge.upsert(
            documents=[text],
            ids=[_document_chunk_id(source, chunk_index)],
            metadatas=[{
                "source": source,
                "chunk": chunk_index,
                "timestamp": datetime.now().isoformat(),
            }],
        )

    def add_chunks(self, texts: list[str], source: str, chunk_indices: list[int]):
        """Add multiple chunks in one Chroma write."""
        if not texts:
            return
        if len(texts) != len(chunk_indices):
            raise ValueError("Every chunk needs a matching index")
        timestamp = datetime.now().isoformat()
        self.knowledge.upsert(
            documents=texts,
            ids=[_document_chunk_id(source, chunk_index) for chunk_index in chunk_indices],
            metadatas=[
                {
                    "source": source,
                    "chunk": chunk_index,
                    "timestamp": timestamp,
                }
                for chunk_index in chunk_indices
            ],
        )

    def search_knowledge(self, query: str, n: int = 3, session_id: str | None = None) -> list[str]:
        fetch = max(n, 8)
        try:
            shared = self.documents.query(
                query_texts=[query], n_results=fetch,
                include=["documents", "distances", "metadatas"],
            )
            scoped = None
            if session_id:
                scoped = self.knowledge.query(
                    query_texts=[query], n_results=fetch,
                    where={"$and": [{"source": "summary"}, {"session": session_id}]},
                    include=["documents", "distances", "metadatas"],
                )
        except Exception as exc:
            raise MemoryUnavailableError("Knowledge search unavailable") from exc
        docs, distances, metadatas = _relevant_results(query, shared, document_refs=self.document_refs)
        # A dense neighborhood can push all named matches outside the top-k.
        # Retry with a lexical filter, retaining the same visibility and distance gates.
        if not docs:
            names = list(dict.fromkeys(w for w in re.findall(r"\b[\w-]{4,}\b", query)
                                       if w[0].isupper() and w.casefold() not in _QUERY_WORDS))
            terms = [{"$contains": word} for word in names[:6]]
            if terms:
                try:
                    matches = self.documents.query(
                        query_texts=[query], n_results=fetch,
                        where_document=terms[0] if len(terms) == 1 else {"$or": terms},
                        include=["documents", "distances", "metadatas"])
                except Exception as exc:
                    raise MemoryUnavailableError("Named source search unavailable") from exc
                docs, distances, metadatas = _relevant_results(query, matches, document_refs=self.document_refs)
        if scoped is not None:
            private_docs, private_distances, private_meta = _relevant_results(query, scoped, document_refs=self.document_refs)
            docs.extend(private_docs)
            distances.extend(private_distances)
            metadatas.extend(private_meta)
        return _rerank_by_recency(docs, distances, metadatas, n=n, recency_weight=0.15)

    def correct_user_fact(self, statement: str):
        """Replace one project fact in place, keeping its stable ID."""
        natural = re.match(
            r"^(.+?)\s+(uses|utilise)\s+(.+?),\s*(?:not|pas)\s+(.+?)\.?$",
            statement.strip(), re.IGNORECASE,
        )
        if natural:
            subject, verb, value, replaced = (part.strip() for part in natural.groups())
            replacement = f"{subject} {verb.lower()} {value}"
            subject_prefixes = (f"{subject} uses ", f"{subject} utilise ")
        else:
            replacement = None
        match = re.match(
            r"^(.+?)\s+(?:is now|is|est maintenant|est désormais|est|vaut)\s+(.+?)"
            r"(?:,\s*(?:replacing|remplaçant)\s+(.+?))?\.?$",
            statement.strip(), re.IGNORECASE,
        )
        if not match and not natural:
            raise PublicInputError("Correction must state a subject and its new value.")
        if not natural:
            subject, value, replaced = (part.strip() if part else "" for part in match.groups())
            subject_prefixes = (f"{subject} is ", f"{subject} est ")
        canonical = replacement or f"{subject} is {value}"
        with self._fact_lock:
            existing = self.knowledge.get(where={"source": "user_memory"}, include=["documents", "metadatas"])
            matches = [(entry_id, doc, meta) for entry_id, doc, meta in zip(existing["ids"], existing["documents"], existing["metadatas"])
                       if any(doc.casefold().startswith(prefix.casefold()) for prefix in subject_prefixes)]
            if replaced:
                expected = replaced
                if natural:
                    # An abbreviated previous value inherits the property label.
                    label, _, _ = value.rpartition(" ")
                    if label and not replaced.casefold().startswith(label.casefold() + " "):
                        expected = f"{label} {replaced}"
                candidates = {f"{prefix}{expected}".casefold() for prefix in subject_prefixes}
                matches = [row for row in matches if row[1].strip().removesuffix(".").casefold() in candidates]
            if not matches:
                raise PublicInputError("No project fact matches this correction and its previous value.")
            if len(matches) > 1:
                raise PublicInputError("Several project facts match this correction; specify the previous value more precisely.")
            entry_id, old, meta = matches[0]
            before_commit()
            self._invalidate_refs(entry_id, meta["timestamp"])
            new_meta = dict(meta)
            new_meta.update({"timestamp": datetime.now().isoformat(), "corrected": True})
            self.knowledge.update(ids=[entry_id], documents=[canonical], metadatas=[new_meta])
            stored = self.knowledge.get(ids=[entry_id], include=["documents"])
            if stored["ids"] != [entry_id] or stored["documents"] != [canonical]:
                raise MemoryUnavailableError("Project memory could not be verified after correction.")
            self.revision += 1
        return canonical

    def list_user_facts(self) -> list[dict]:
        rows = self.knowledge.get(where={"source": "user_memory"}, include=["documents", "metadatas"])
        return [{"id": entry_id, "content": doc, "scope": "project",
                 "source": "user_memory", "timestamp": (meta or {}).get("timestamp", "")}
                for entry_id, doc, meta in zip(rows["ids"], rows["documents"], rows["metadatas"])]

    def edit_user_fact(self, entry_id: str, content: str) -> dict:
        if not content.strip():
            raise PublicInputError("Fact content is required.")
        with self._fact_lock:
            row = self.knowledge.get(ids=[entry_id], include=["documents", "metadatas"])
            if not row["ids"] or row["metadatas"][0].get("source") != "user_memory":
                raise PublicInputError("Unknown project memory ID.")
            meta = dict(row["metadatas"][0])
            before_commit()
            self._invalidate_refs(entry_id, meta["timestamp"])
            meta.update({"timestamp": datetime.now().isoformat(), "corrected": True})
            self.knowledge.update(ids=[entry_id], documents=[content.strip()], metadatas=[meta])
            self._verify_fact(entry_id, content.strip())
            self.revision += 1
        return {"id": entry_id, "content": content.strip(), "scope": "project"}

    def forget_user_fact(self, entry_id: str) -> bool:
        with self._fact_lock:
            row = self.knowledge.get(ids=[entry_id], include=["metadatas"])
            if not row["ids"] or row["metadatas"][0].get("source") != "user_memory":
                return False
            before_commit()
            self._invalidate_refs(entry_id, row["metadatas"][0]["timestamp"])
            # Keep the source until cleanup succeeds so a retry can finish it.
            for collection in (self.corrections, self.conversations):
                self._delete_linked(collection, {"fact_id": entry_id})
            self.knowledge.delete(ids=[entry_id])
            if self.knowledge.get(ids=[entry_id])["ids"]:
                raise MemoryUnavailableError("Deletion could not be verified.")
            self.revision += 1
            return True

    # ── Corrections (auto-learning) ────────────────────────────────────────────

    @_with_current_sources
    def save_correction(self, question: str, wrong_answer: str, correct_answer: str, session_id: str | None = None, fact_id: str | None = None, refs=None):
        """
        Save a user correction as verified knowledge.
        This is the core of auto-learning: the AI learns from its mistakes.
        """
        doc = (
            f"Question: {question}\n"
            f"Wrong answer: {wrong_answer}\n"
            f"Correct answer: {correct_answer}"
        )
        entry_id = str(uuid.uuid4())
        before_commit()
        self.corrections.add(
            documents=[doc],
            ids=[entry_id],
            metadatas=[{
                "question": question,
                "timestamp": datetime.now().isoformat(),
                "type": "user_correction",
                **(refs or {}),
                "scope": "session" if session_id else "project",
                "session": session_id or "",
                **({"fact_id": fact_id} if fact_id else {}),
            }],
        )
        return entry_id

    def search_corrections(self, query: str, n: int = 2, session_id: str | None = None) -> list[str]:
        """Search corrections — always called first, highest priority."""
        fetch = max(n, 20)
        try:
            scope_filter = {"$or": [{"scope": {"$ne": "session"}}, {"session": session_id}]} \
                if session_id else {"scope": {"$ne": "session"}}
            results = self.corrections.query(
                query_texts=[query],
                n_results=fetch,
                where=scope_filter,
                include=["documents", "distances", "metadatas"],
            )
            corrected = self.knowledge.query(
                query_texts=[query], n_results=fetch,
                where={"corrected": True},
                include=["documents", "distances", "metadatas"],
            )
        except Exception as exc:
            raise MemoryUnavailableError("Correction search unavailable") from exc
        # Keep only the newest correction for an identical original question.
        docs, distances, metadatas = _relevant_results(query, results, document_refs=self.document_refs)
        fact_docs, fact_distances, fact_metadatas = _relevant_results(query, corrected, document_refs=self.document_refs)
        docs.extend(fact_docs)
        distances.extend(fact_distances)
        metadatas.extend(fact_metadatas)
        scoped = [(doc, distance, meta) for doc, distance, meta in zip(docs, distances, metadatas)
                  if (meta or {}).get("scope") != "session" or (meta or {}).get("session") == session_id]
        docs = [row[0] for row in scoped]
        distances = [row[1] for row in scoped]
        metadatas = [row[2] for row in scoped]
        latest = {}
        for doc, distance, meta in zip(docs, distances, metadatas):
            key = (meta or {}).get("question", doc).strip().casefold()
            if key not in latest or (meta or {}).get("timestamp", "") > (latest[key][2] or {}).get("timestamp", ""):
                latest[key] = (doc, distance, meta)
        rows = list(latest.values())
        docs = [row[0] for row in rows]
        distances = [row[1] for row in rows]
        metadatas = [row[2] for row in rows]
        return _rerank_by_recency(
            docs,
            distances,
            metadatas,
            n=n,
            recency_weight=0.35,
        )

    # Near-duplicate detection

    def find_similar_chunk(
        self,
        text: str,
        threshold: float = _NEAR_DUPLICATE_THRESHOLD,
    ) -> str | None:
        """
        Search the knowledge collection for a chunk whose embedding is very
        close to text.

        Returns the ChromaDB ID of the nearest neighbour if its distance is
        below threshold, otherwise None.

        Threshold rationale (all-MiniLM-L6-v2, squared L2 space):
          squared_L2 = 2 * (1 - cosine_similarity)
          threshold=0.10  →  cosine_similarity ≥ 0.95  (near-duplicate)
        """
        results = self.documents.query(
            documents_only=True, query_texts=[text],
            n_results=1,
            include=["distances"],
        )
        if not results["ids"] or not results["ids"][0]:
            return None
        distance = results["distances"][0][0]
        return results["ids"][0][0] if distance < threshold else None

    def find_similar_chunks(
        self,
        texts: list[str],
        threshold: float = _NEAR_DUPLICATE_THRESHOLD,
    ) -> list[str | None]:
        """Batch variant of find_similar_chunk()."""
        if not texts:
            return []
        results = self.documents.query(
            documents_only=True, query_texts=texts,
            n_results=1,
            include=["distances"],
        )
        ids = results.get("ids", [])
        distances = results.get("distances", [])
        matches: list[str | None] = []
        for i, _text in enumerate(texts):
            if i >= len(ids) or not ids[i]:
                matches.append(None)
                continue
            if i >= len(distances) or not distances[i]:
                matches.append(None)
                continue
            matches.append(ids[i][0] if distances[i][0] < threshold else None)
        return matches

    def update_chunk_timestamp(self, chunk_id: str):
        """
        Refresh the timestamp of an existing knowledge chunk.
        Called when a near-duplicate is detected during ingestion — marks the
        chunk as recently seen without re-inserting identical content.
        ChromaDB update() replaces metadata entirely, so we fetch first.
        """
        result = self.knowledge.get(ids=[chunk_id], include=["metadatas"])
        if not result["ids"]:
            return
        meta = result["metadatas"][0]
        meta["timestamp"] = datetime.now().isoformat()
        self.knowledge.update(ids=[chunk_id], metadatas=[meta])

    def update_chunk_timestamps(self, chunk_ids: list[str]):
        """Refresh timestamps for multiple existing knowledge chunks."""
        unique_ids = list(dict.fromkeys(chunk_ids))
        if not unique_ids:
            return
        result = self.knowledge.get(ids=unique_ids, include=["metadatas"])
        if not result["ids"]:
            return
        timestamp = datetime.now().isoformat()
        metadatas = []
        ids = []
        for chunk_id, meta in zip(result["ids"], result["metadatas"]):
            if not meta:
                continue
            meta = dict(meta)
            meta["timestamp"] = timestamp
            ids.append(chunk_id)
            metadatas.append(meta)
        if ids:
            self.knowledge.update(ids=ids, metadatas=metadatas)

    # ── Summarisation ──────────────────────────────────────────────────────────

    @_with_current_sources
    def summarize_old_exchange(self, exchange_text: str, session_id: str = "default"):
        """
        Compress a conversation exchange that is about to be dropped from the
        active context window into a short digest, then store it in the
        knowledge collection (source='summary') so it remains accessible via
        semantic search in future turns.

        exchange_text format (produced by save_exchange):
            "User: <question>\\nAssistant: <answer>"

        Deduplication: the digest is hashed with MD5; if an identical summary
        already exists it is silently skipped (uses the same chunk-hash
        infrastructure as ingest.py).
        """
        # Split into question / answer parts
        parts = exchange_text.split("\nAssistant:", 1)
        q_raw = parts[0].removeprefix("User:").strip()
        a_raw = parts[1].strip() if len(parts) > 1 else ""

        q_summary = " ".join(q_raw.split()[:_SUMMARY_Q_WORDS])
        a_summary = " ".join(a_raw.split()[:_SUMMARY_A_WORDS])

        doc = f"[Archived exchange summary]\nQ: {q_summary}\nA: {a_summary}"

        content_hash = hashlib.md5((session_id + "\0" + doc).encode("utf-8")).hexdigest()
        if self.is_chunk_known(content_hash):
            return  # identical summary already stored

        self.knowledge.add(
            documents=[doc],
            ids=[str(uuid.uuid4())],
            metadatas=[{
                "source": "summary",
                **getattr(exchange_text, "refs", {}),
                "session": session_id,
                "timestamp": datetime.now().isoformat(),
                "content_hash": content_hash,
            }],
        )

    # ── Stats ──────────────────────────────────────────────────────────────────

    def stats(self) -> dict:
        return {
            "conversations": self.conversations.count(),
            "knowledge_chunks": self.knowledge.count(),
            "corrections": self.corrections.count(),
        }


# ── Helpers ────────────────────────────────────────────────────────────────────

def _rerank_by_recency(
    documents: list[str],
    distances: list[float],
    metadatas: list[dict],
    n: int,
    recency_weight: float = 0.3,
    utility_weight: float = 0.0,
) -> list[str]:
    """
    Re-rank ChromaDB results by blending three signals.

    Scoring
    -------
    similarity_score  = 1 / (1 + L2_distance)    → 0..1, higher = better match
    recency_score     = normalised timestamp       → 0..1, 1 = most recent
    utility_score     = (raw_score - 1) / 4       → 0..1, 1 = user-validated (score 5)

    final_score = sim_weight * similarity
                + recency_weight * recency
                + utility_weight * utility
    where sim_weight = 1 - recency_weight - utility_weight

    Missing timestamps → neutral 0.5 (not penalised).
    Missing utility_score → 0.0 (unvalidated; no boost, no penalty beyond baseline).
    """
    if not documents:
        return []

    # ── Similarity scores ──────────────────────────────────────────────────────
    sim_scores = [1.0 / (1.0 + d) for d in distances]

    # ── Parse timestamps from metadata ─────────────────────────────────────────
    epoch_times: list[float | None] = []
    for meta in metadatas:
        ts_str = meta.get("timestamp", "") if isinstance(meta, dict) else ""
        if ts_str:
            try:
                epoch_times.append(datetime.fromisoformat(ts_str).timestamp())
            except ValueError:
                epoch_times.append(None)
        else:
            epoch_times.append(None)

    # Normalise timestamps to [0, 1] range across this result set.
    known = [t for t in epoch_times if t is not None]
    if len(known) >= 2:
        t_min, t_max = min(known), max(known)
        t_range = t_max - t_min
    else:
        t_min = t_max = t_range = None  # can't normalise with < 2 points

    rec_scores: list[float] = []
    for t in epoch_times:
        if t is None or t_range is None or t_range == 0:
            rec_scores.append(0.5)   # neutral — missing or single timestamp
        else:
            rec_scores.append((t - t_min) / t_range)

    # ── Utility scores (1→0.0, 5→1.0) ─────────────────────────────────────────
    util_scores: list[float] = []
    for meta in metadatas:
        raw = meta.get("utility_score", 1) if isinstance(meta, dict) else 1
        util_scores.append((raw - 1) / 4.0)

    # ── Blend and sort ─────────────────────────────────────────────────────────
    sim_weight = 1.0 - recency_weight - utility_weight
    combined = [
        sim_weight * sim + recency_weight * rec + utility_weight * util
        for sim, rec, util in zip(sim_scores, rec_scores, util_scores)
    ]

    ranked = sorted(zip(combined, documents), key=lambda x: x[0], reverse=True)
    return [doc for _, doc in ranked[:n] if isinstance(doc, str)]


def _split_text(text: str, chunk_size: int) -> list[str]:
    words = text.split()
    chunks = []
    overlap = chunk_size // 5
    i = 0
    while i < len(words):
        chunk = " ".join(words[i: i + chunk_size])
        chunks.append(chunk)
        i += chunk_size - overlap
    return chunks if chunks else [text]

"""
Long-term memory using ChromaDB (local, no API key needed).
Three collections:
  - conversations : past Q&A exchanges
  - knowledge     : documents you feed to the AI
  - corrections   : user-validated fixes (highest priority, searched first)
"""

import chromadb
from chromadb.utils import embedding_functions
from datetime import datetime
import uuid


class Memory:
    def __init__(self, persist_dir: str = "data/chroma_db"):
        self.client = chromadb.PersistentClient(path=persist_dir)
        self.ef = embedding_functions.DefaultEmbeddingFunction()

        self.conversations = self.client.get_or_create_collection(
            name="conversations",
            embedding_function=self.ef,
        )
        self.knowledge = self.client.get_or_create_collection(
            name="knowledge",
            embedding_function=self.ef,
        )
        # Corrections = highest priority memory, built from user feedback
        self.corrections = self.client.get_or_create_collection(
            name="corrections",
            embedding_function=self.ef,
        )

    # ── Conversations ──────────────────────────────────────────────────────────

    def save_exchange(self, user_msg: str, ai_msg: str, session_id: str = "default"):
        """Save a question + answer pair to long-term memory."""
        doc = f"User: {user_msg}\nAssistant: {ai_msg}"
        self.conversations.add(
            documents=[doc],
            ids=[str(uuid.uuid4())],
            metadatas=[{"session": session_id, "timestamp": datetime.now().isoformat()}],
        )

    def search_conversations(self, query: str, n: int = 3) -> list[str]:
        count = self.conversations.count()
        if count == 0:
            return []
        fetch = min(20, count)
        results = self.conversations.query(
            query_texts=[query],
            n_results=fetch,
            include=["documents", "distances", "metadatas"],
        )
        if not results["documents"]:
            return []
        return _rerank_by_recency(
            results["documents"][0],
            results["distances"][0],
            results["metadatas"][0],
            n=n,
            recency_weight=0.35,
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
                metadatas=[{"source": source, "chunk": i, "content_hash": content_hash}],
            )
        return len(chunks)

    def is_document_known(self, content_hash: str) -> bool:
        """Return True if a document with this MD5 hash is already in the knowledge base."""
        if not content_hash or self.knowledge.count() == 0:
            return False
        results = self.knowledge.get(where={"content_hash": content_hash})
        return len(results["ids"]) > 0

    def search_knowledge(self, query: str, n: int = 3) -> list[str]:
        count = self.knowledge.count()
        if count == 0:
            return []
        fetch = min(20, count)
        results = self.knowledge.query(
            query_texts=[query],
            n_results=fetch,
            include=["documents", "distances", "metadatas"],
        )
        if not results["documents"]:
            return []
        # Lower recency weight: knowledge chunks often have no timestamp.
        return _rerank_by_recency(
            results["documents"][0],
            results["distances"][0],
            results["metadatas"][0],
            n=n,
            recency_weight=0.15,
        )

    # ── Corrections (auto-learning) ────────────────────────────────────────────

    def save_correction(self, question: str, wrong_answer: str, correct_answer: str):
        """
        Save a user correction as verified knowledge.
        This is the core of auto-learning: the AI learns from its mistakes.
        """
        doc = (
            f"Question: {question}\n"
            f"Wrong answer: {wrong_answer}\n"
            f"Correct answer: {correct_answer}"
        )
        self.corrections.add(
            documents=[doc],
            ids=[str(uuid.uuid4())],
            metadatas={
                "question": question,
                "timestamp": datetime.now().isoformat(),
                "type": "user_correction",
            },
        )

    def search_corrections(self, query: str, n: int = 2) -> list[str]:
        """Search corrections — always called first, highest priority."""
        count = self.corrections.count()
        if count == 0:
            return []
        fetch = min(20, count)
        results = self.corrections.query(
            query_texts=[query],
            n_results=fetch,
            include=["documents", "distances", "metadatas"],
        )
        if not results["documents"]:
            return []
        # High recency weight: the latest correction is the most authoritative.
        return _rerank_by_recency(
            results["documents"][0],
            results["distances"][0],
            results["metadatas"][0],
            n=n,
            recency_weight=0.35,
        )

    def save_positive_feedback(self, question: str, good_answer: str):
        """
        Mark a good answer as confirmed knowledge.
        Reinforces what the AI does well.
        """
        doc = f"Confirmed good answer:\nQuestion: {question}\nAnswer: {good_answer}"
        self.knowledge.add(
            documents=[doc],
            ids=[str(uuid.uuid4())],
            metadatas=[{"source": "user_validated", "timestamp": datetime.now().isoformat()}],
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
) -> list[str]:
    """
    Re-rank ChromaDB results by blending semantic similarity with recency.

    Scoring
    -------
    similarity_score  = 1 / (1 + L2_distance)   → 0..1, higher = better match
    recency_score     = normalised timestamp      → 0..1, 1 = most recent
    final_score       = (1 - recency_weight) * similarity + recency_weight * recency

    Missing timestamps receive a neutral score of 0.5 so they are not
    unfairly penalised (knowledge chunks often have no timestamp).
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

    # ── Blend and sort ─────────────────────────────────────────────────────────
    combined = [
        (1.0 - recency_weight) * sim + recency_weight * rec
        for sim, rec in zip(sim_scores, rec_scores)
    ]

    ranked = sorted(zip(combined, documents), key=lambda x: x[0], reverse=True)
    return [doc for _, doc in ranked[:n]]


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

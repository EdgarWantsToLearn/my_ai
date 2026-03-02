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
        results = self.conversations.query(
            query_texts=[query],
            n_results=min(n, count),
        )
        return results["documents"][0] if results["documents"] else []

    # ── Knowledge base ─────────────────────────────────────────────────────────

    def add_document(self, text: str, source: str = "manual", chunk_size: int = 500):
        """Add a document to the knowledge base, split into chunks."""
        chunks = _split_text(text, chunk_size)
        for i, chunk in enumerate(chunks):
            self.knowledge.add(
                documents=[chunk],
                ids=[str(uuid.uuid4())],
                metadatas=[{"source": source, "chunk": i}],
            )
        return len(chunks)

    def search_knowledge(self, query: str, n: int = 3) -> list[str]:
        count = self.knowledge.count()
        if count == 0:
            return []
        results = self.knowledge.query(
            query_texts=[query],
            n_results=min(n, count),
        )
        return results["documents"][0] if results["documents"] else []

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
        results = self.corrections.query(
            query_texts=[query],
            n_results=min(n, count),
        )
        return results["documents"][0] if results["documents"] else []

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

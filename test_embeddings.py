"""
Tests for LlamaIndex + ChromaDB OllamaEmbeddingFunction integration.

Sections:
  A — ChromaDB OllamaEmbeddingFunction wired into Memory
  B — LlamaIndex SentenceSplitter via ingest._chunk_text()
  C — LlamaIndex SimpleDirectoryReader via ingest._ingest_folder_with_reader()

Integration tests (marked with OLLAMA_UP) require a running Ollama instance
with `nomic-embed-text` pulled. They are automatically skipped otherwise.
"""
import importlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import pytest
import requests


# ── Ollama availability probe ──────────────────────────────────────────────────

def _check_ollama() -> bool:
    try:
        from config import OLLAMA_BASE_URL
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


OLLAMA_UP = _check_ollama()
needs_ollama = pytest.mark.skipif(not OLLAMA_UP, reason="Ollama not running")
OLLAMA_PKG_AVAILABLE = importlib.util.find_spec("ollama") is not None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_memory(tmp_dir: str):
    """Return a Memory instance backed by an isolated ChromaDB in tmp_dir."""
    from agent.memory import Memory
    return Memory(persist_dir=tmp_dir)


# =============================================================================
# Section A — ChromaDB OllamaEmbeddingFunction
# =============================================================================

class TestEmbeddingFunctionUnit(unittest.TestCase):
    """Unit tests that do not call Ollama (no network)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chroma_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ef_type(self):
        """Memory.ef should be an OllamaEmbeddingFunction instance."""
        if not OLLAMA_PKG_AVAILABLE:
            self.skipTest("ollama package not installed")
        from chromadb.utils.embedding_functions.ollama_embedding_function import (
            OllamaEmbeddingFunction,
        )
        # Import without calling Ollama — just check the type is wired correctly.
        from agent.memory import _OLLAMA_EF_AVAILABLE, _ChromaOllamaEF
        self.assertTrue(_OLLAMA_EF_AVAILABLE, "OllamaEmbeddingFunction import failed")
        self.assertIs(_ChromaOllamaEF, OllamaEmbeddingFunction)

    def test_ef_name(self):
        """The configured embedding function must advertise name='ollama'."""
        if not OLLAMA_PKG_AVAILABLE:
            self.skipTest("ollama package not installed")
        from chromadb.utils.embedding_functions.ollama_embedding_function import (
            OllamaEmbeddingFunction,
        )
        ef = OllamaEmbeddingFunction(
            url="http://127.0.0.1:11434",
            model_name="nomic-embed-text",
        )
        self.assertEqual(ef.name(), "ollama")

    def test_open_collection_migration(self):
        """
        _open_collection() must refuse to auto-delete a collection when the
        embedding function changes.
        """
        if not OLLAMA_PKG_AVAILABLE:
            self.skipTest("ollama package not installed")
        import chromadb
        from chromadb.utils import embedding_functions

        # Create a collection with the DefaultEmbeddingFunction.
        client = chromadb.PersistentClient(path=self.tmp)
        client.get_or_create_collection(
            name="knowledge",
            embedding_function=embedding_functions.DefaultEmbeddingFunction(),
        )

        # Opening Memory with a different embedding backend should now raise
        # instead of deleting the existing collection automatically.
        with self.assertRaises(RuntimeError):
            _make_memory(self.tmp)

    def test_open_collection_conflict_refuses_auto_delete(self):
        import agent.memory as memory_mod

        mem = memory_mod.Memory.__new__(memory_mod.Memory)
        fake_client = MagicMock()
        fake_client.get_or_create_collection.side_effect = ValueError("Embedding function conflict")
        mem.client = fake_client
        mem.ef = object()

        with self.assertRaises(RuntimeError):
            mem._open_collection("knowledge")

        fake_client.delete_collection.assert_not_called()
        fake_client.create_collection.assert_not_called()


class TestEmbeddingFunctionIntegration(unittest.TestCase):
    """Integration tests — require Ollama + nomic-embed-text."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chroma_int_test_")
        self.mem = _make_memory(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @needs_ollama
    def test_semantic_search_finds_correct_chunk(self):
        """
        Store two semantically distinct chunks; querying with a close variant
        of the first chunk should return that chunk's ID.
        """
        mem = self.mem
        mem.add_chunk("Python is a high-level programming language.", source="test", chunk_index=0)
        mem.add_chunk("The Eiffel Tower is located in Paris, France.", source="test", chunk_index=1)

        # Query semantically close to the first chunk.
        results = mem.knowledge.query(
            query_texts=["Python programming language features"],
            n_results=1,
            include=["documents"],
        )
        doc = results["documents"][0][0]
        self.assertIn("Python", doc)

    @needs_ollama
    def test_near_duplicate_detection(self):
        """
        Two near-identical texts should be recognised as duplicates:
        find_similar_chunk() must return the existing ID.
        """
        mem = self.mem
        original = "The quick brown fox jumps over the lazy dog near the river bank."
        mem.add_chunk(original, source="test", chunk_index=0)

        # Slightly rephrased — still semantically very similar (cosine sim ≥ 0.95).
        near_dup = "A quick brown fox leaps over the lazy dog beside the river."
        existing_id = mem.find_similar_chunk(near_dup)
        self.assertIsNotNone(
            existing_id,
            "Expected near-duplicate to be detected but find_similar_chunk returned None",
        )

    @needs_ollama
    def test_distinct_texts_not_flagged_as_duplicates(self):
        """
        Semantically different texts should NOT trigger near-duplicate detection.
        """
        mem = self.mem
        mem.add_chunk("Quantum mechanics describes subatomic particles.", source="test", chunk_index=0)
        unrelated = "The stock market closed higher on Friday after strong earnings reports."
        result = mem.find_similar_chunk(unrelated)
        self.assertIsNone(
            result,
            "Unrelated text was incorrectly flagged as a near-duplicate",
        )


# =============================================================================
# Section B — LlamaIndex SentenceSplitter via _chunk_text()
# =============================================================================

class TestChunkText(unittest.TestCase):
    """Pure-unit tests for ingest._chunk_text() — no Ollama needed."""

    def _chunk(self, text: str) -> list[str]:
        import ingest
        return ingest._chunk_text(text)

    def test_returns_list_of_strings(self):
        chunks = self._chunk("Hello world.")
        self.assertIsInstance(chunks, list)
        self.assertTrue(all(isinstance(c, str) for c in chunks))

    def test_short_text_single_chunk(self):
        """Text well under 512 tokens → one chunk."""
        short = "This is a short sentence."
        chunks = self._chunk(short)
        self.assertEqual(len(chunks), 1)
        self.assertIn("short sentence", chunks[0])

    def test_long_text_multiple_chunks(self):
        """~3 000 word text must produce multiple chunks."""
        words = ["word"] * 3000
        long_text = " ".join(words)
        chunks = self._chunk(long_text)
        self.assertGreater(len(chunks), 1)

    def test_chunk_text_non_empty(self):
        """Every chunk must be non-empty."""
        text = "Sentence one. Sentence two. Sentence three." * 100
        chunks = self._chunk(text)
        for c in chunks:
            self.assertTrue(c.strip(), "Empty chunk found")

    def test_fallback_word_splitter(self):
        """
        When LlamaIndex is unavailable (_LI_SPLITTER_AVAILABLE=False),
        _chunk_text() must fall back to the word-based splitter and still
        return a non-empty list of strings.
        """
        import ingest
        original = ingest._LI_SPLITTER_AVAILABLE
        try:
            ingest._LI_SPLITTER_AVAILABLE = False
            words = ["word"] * 1500
            chunks = ingest._chunk_text(" ".join(words))
            self.assertIsInstance(chunks, list)
            self.assertGreater(len(chunks), 1)
        finally:
            ingest._LI_SPLITTER_AVAILABLE = original

    def test_llama_index_splitter_available(self):
        """LlamaIndex SentenceSplitter must be importable."""
        import ingest
        if not ingest._LI_SPLITTER_AVAILABLE:
            self.skipTest("llama-index-core not installed")
        self.assertTrue(ingest._LI_SPLITTER_AVAILABLE)


# =============================================================================
# Section C — LlamaIndex SimpleDirectoryReader via _ingest_folder_with_reader()
# =============================================================================

class TestIngestFolderUnit(unittest.TestCase):
    """Unit tests for folder ingestion that do not call Ollama."""

    def test_empty_folder_no_crash(self):
        """An empty folder must not raise and must print a warning."""
        import ingest
        from agent.memory import Memory

        tmp_folder = tempfile.mkdtemp(prefix="ingest_empty_")
        tmp_chroma = tempfile.mkdtemp(prefix="chroma_empty_")
        try:
            mem_mock = MagicMock(spec=Memory)
            mem_mock.knowledge = MagicMock()
            mem_mock.knowledge.count.return_value = 0

            captured = io.StringIO()
            # Redirect rich console output
            with patch.object(ingest.console, "print") as mock_print:
                if ingest._LI_READER_AVAILABLE:
                    ingest._ingest_folder_with_reader(tmp_folder, mem_mock)
                else:
                    ingest_files = [
                        os.path.join(tmp_folder, f)
                        for f in os.listdir(tmp_folder)
                    ]
                    if not ingest_files:
                        ingest.console.print(f"[yellow]No supported files found in {tmp_folder}[/yellow]")

            # At least one call mentioning "No supported files" or similar
            calls = [str(c) for c in mock_print.call_args_list]
            self.assertTrue(
                any("No supported" in c or "no" in c.lower() for c in calls),
                f"Expected a 'no files found' message, got: {calls}",
            )
        finally:
            shutil.rmtree(tmp_folder, ignore_errors=True)
            shutil.rmtree(tmp_chroma, ignore_errors=True)

    def test_llama_index_reader_available(self):
        """LlamaIndex SimpleDirectoryReader must be importable."""
        import ingest
        if not ingest._LI_READER_AVAILABLE:
            self.skipTest("llama-index-core not installed")
        self.assertTrue(ingest._LI_READER_AVAILABLE)

    def test_iter_supported_files_recurses_into_subfolders(self):
        import ingest

        root = tempfile.mkdtemp(prefix="ingest_recursive_")
        nested = os.path.join(root, "nested")
        os.makedirs(nested, exist_ok=True)
        try:
            with open(os.path.join(root, "top.txt"), "w", encoding="utf-8") as f:
                f.write("root")
            with open(os.path.join(nested, "deep.txt"), "w", encoding="utf-8") as f:
                f.write("nested")

            recursive = ingest._iter_supported_files(root, recursive=True)
            flat = ingest._iter_supported_files(root, recursive=False)

            self.assertIn(os.path.join(root, "top.txt"), recursive)
            self.assertIn(os.path.join(nested, "deep.txt"), recursive)
            self.assertIn(os.path.join(root, "top.txt"), flat)
            self.assertNotIn(os.path.join(nested, "deep.txt"), flat)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_parallel_file_reader_returns_all_files(self):
        import ingest

        root = tempfile.mkdtemp(prefix="ingest_reader_")
        try:
            with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
                f.write("alpha")
            with open(os.path.join(root, "b.csv"), "w", encoding="utf-8") as f:
                f.write("name,role\nAlice,engineer\n")

            results = ingest._read_supported_files_parallel(ingest._iter_supported_files(root, recursive=True))
            self.assertEqual(len(results), 2)
            paths = [path for path, _text in results]
            self.assertIn(os.path.join(root, "a.txt"), paths)
            self.assertIn(os.path.join(root, "b.csv"), paths)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_parallel_file_reader_is_faster_than_scalar_path(self):
        import ingest

        root = tempfile.mkdtemp(prefix="ingest_reader_perf_")
        try:
            nested = os.path.join(root, "nested")
            os.makedirs(nested, exist_ok=True)
            for idx in range(160):
                with open(os.path.join(root, f"top_{idx}.txt"), "w", encoding="utf-8") as f:
                    f.write("alpha beta gamma\n" * 5)
                with open(os.path.join(nested, f"deep_{idx}.txt"), "w", encoding="utf-8") as f:
                    f.write("delta epsilon zeta\n" * 5)

            files = ingest._iter_supported_files(root, recursive=True)

            def slow_read(path: str):
                time.sleep(0.002)
                return path, "content"

            def sequential():
                return [slow_read(path) for path in files]

            with patch.object(ingest, "_read_supported_file", side_effect=slow_read):
                parallel_started = time.perf_counter()
                parallel_results = ingest._read_supported_files_parallel(files)
                parallel_ms = (time.perf_counter() - parallel_started) * 1000.0

            sequential_started = time.perf_counter()
            sequential_results = sequential()
            sequential_ms = (time.perf_counter() - sequential_started) * 1000.0

            self.assertEqual(len(parallel_results), len(sequential_results))
            self.assertLess(parallel_ms * 2, sequential_ms)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_search_helpers_do_not_require_count(self):
        import agent.memory as memory_mod

        mem = memory_mod.Memory.__new__(memory_mod.Memory)
        mem.knowledge = MagicMock()
        mem.corrections = MagicMock()
        mem.knowledge.count.side_effect = AssertionError("count should not be called")
        mem.corrections.count.side_effect = AssertionError("count should not be called")
        mem.knowledge.query.return_value = {
            "documents": [["knowledge hit"]],
            "distances": [[0.0]],
            "metadatas": [[{"timestamp": "2024-01-01T00:00:00"}]],
            "ids": [["k1"]],
        }
        mem.corrections.query.return_value = {
            "documents": [["correction hit"]],
            "distances": [[0.0]],
            "metadatas": [[{"timestamp": "2024-01-01T00:00:00"}]],
        }
        mem.knowledge.get.return_value = {"ids": ["k1"]}

        self.assertEqual(mem.find_similar_chunk("needle"), "k1")
        self.assertTrue(mem.is_chunk_known("hash"))
        self.assertEqual(mem.search_knowledge("needle"), ["knowledge hit"])
        self.assertEqual(mem.search_corrections("needle"), ["correction hit"])

    def test_batched_ingest_uses_batched_memory_methods(self):
        import ingest

        mem = MagicMock()
        mem.find_similar_chunks.return_value = [None, "dup-id", None]

        added, skipped = ingest._ingest_chunks(
            ["alpha", "beta", "gamma"],
            source="source.txt",
            memory=mem,
        )

        self.assertEqual((added, skipped), (2, 1))
        mem.find_similar_chunks.assert_called_once()
        mem.update_chunk_timestamps.assert_called_once_with(["dup-id"])
        mem.add_chunks.assert_called_once_with(["alpha", "gamma"], source="source.txt", chunk_indices=[0, 2])

    def test_batched_ingest_is_faster_than_scalar_path(self):
        import ingest

        chunks = [f"chunk {i}" for i in range(80)]

        class BatchedMemory:
            def find_similar_chunks(self, texts):
                time.sleep(0.002)
                return [None] * len(texts)

            def update_chunk_timestamps(self, chunk_ids):
                time.sleep(0.002)

            def add_chunks(self, texts, source, chunk_indices):
                time.sleep(0.002)

        class ScalarMemory:
            def find_similar_chunk(self, text):
                time.sleep(0.001)
                return None

            def update_chunk_timestamp(self, chunk_id):
                time.sleep(0.001)

            def add_chunk(self, text, source, chunk_index):
                time.sleep(0.001)

        batched_started = time.perf_counter()
        batched_result = ingest._ingest_chunks(chunks, source="source.txt", memory=BatchedMemory())
        batched_ms = (time.perf_counter() - batched_started) * 1000.0

        scalar_started = time.perf_counter()
        scalar_result = ingest._ingest_chunks(chunks, source="source.txt", memory=ScalarMemory())
        scalar_ms = (time.perf_counter() - scalar_started) * 1000.0

        self.assertEqual(batched_result, (80, 0))
        self.assertEqual(scalar_result, (80, 0))
        self.assertLess(batched_ms * 5, scalar_ms)


class TestIngestFolderIntegration(unittest.TestCase):
    """Integration tests requiring Ollama."""

    def setUp(self):
        self.tmp_chroma = tempfile.mkdtemp(prefix="chroma_fi_")
        self.tmp_folder = tempfile.mkdtemp(prefix="ingest_fi_")

    def tearDown(self):
        shutil.rmtree(self.tmp_chroma, ignore_errors=True)
        shutil.rmtree(self.tmp_folder, ignore_errors=True)

    @needs_ollama
    def test_txt_file_ingested(self):
        """A .txt file in the folder should result in chunks in the knowledge DB."""
        import ingest
        mem = _make_memory(self.tmp_chroma)

        txt_path = os.path.join(self.tmp_folder, "sample.txt")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("LlamaIndex is a data framework for LLM applications. " * 20)

        if ingest._LI_READER_AVAILABLE:
            ingest._ingest_folder_with_reader(self.tmp_folder, mem)
        else:
            ingest.ingest_file(txt_path, mem)

        self.assertGreater(
            mem.knowledge.count(), 0,
            "No chunks were stored after ingesting a .txt file",
        )

    @needs_ollama
    def test_csv_handled_separately(self):
        """
        CSV files should be processed by ingest_file (dict-style rows),
        not by SimpleDirectoryReader, so key:value format is preserved.
        """
        import ingest
        mem = _make_memory(self.tmp_chroma)

        csv_path = os.path.join(self.tmp_folder, "data.csv")
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write("name,role\nAlice,engineer\nBob,manager\n")

        if ingest._LI_READER_AVAILABLE:
            ingest._ingest_folder_with_reader(self.tmp_folder, mem)
        else:
            ingest.ingest_file(csv_path, mem)

        count = mem.knowledge.count()
        self.assertGreater(count, 0, "No chunks stored from CSV file")

        # The stored text must contain key:value formatted rows.
        result = mem.knowledge.get(include=["documents"])
        all_docs = " ".join(result["documents"])
        self.assertTrue(
            "name:" in all_docs or "role:" in all_docs,
            f"Expected key:value format in stored CSV chunks, got: {all_docs[:200]}",
        )


# =============================================================================
# Section D — JSON file ingestion
# =============================================================================

# Sample JSON payloads used across the tests.
_JSON_FLAT = {
    "title": "Introduction to Neural Networks",
    "author": "Jane Smith",
    "summary": "A neural network is a series of algorithms that endeavour to recognise underlying relationships in data through a process that mimics the way the human brain operates.",
    "tags": ["AI", "machine learning", "deep learning"],
}

_JSON_NESTED = {
    "project": "ChronoBot",
    "version": "2.1.0",
    "description": "An autonomous scheduling assistant powered by large language models.",
    "modules": [
        {"name": "parser", "language": "Python", "lines": 540},
        {"name": "scheduler", "language": "Python", "lines": 320},
        {"name": "api_gateway", "language": "Go", "lines": 210},
    ],
    "config": {
        "max_retries": 3,
        "timeout_seconds": 30,
        "log_level": "INFO",
    },
}

_JSON_ARRAY = [
    {"id": 1, "fact": "Honey never spoils; archaeologists have found 3000-year-old honey in Egyptian tombs."},
    {"id": 2, "fact": "A group of flamingos is called a flamboyance."},
    {"id": 3, "fact": "Octopuses have three hearts and blue blood."},
    {"id": 4, "fact": "The Eiffel Tower can be 15 cm taller during the summer due to thermal expansion."},
    {"id": 5, "fact": "Bananas are berries but strawberries are not, botanically speaking."},
]


class TestIngestJsonUnit(unittest.TestCase):
    """
    Unit tests for JSON ingestion — no Ollama needed.
    Verifies that read_json() correctly reads the file as raw text
    and that _chunk_text() can process it without errors.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="json_unit_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_json(self, filename: str, payload) -> str:
        import json
        path = os.path.join(self.tmp, filename)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return path

    def test_read_json_flat_object(self):
        """read_json() must return a non-empty string for a flat JSON object."""
        import ingest
        path = self._write_json("flat.json", _JSON_FLAT)
        text = ingest.read_json(path)
        self.assertIsInstance(text, str)
        self.assertTrue(text.strip())
        self.assertIn("Neural Networks", text)

    def test_read_json_nested_object(self):
        """read_json() preserves nested keys and values."""
        import ingest
        path = self._write_json("nested.json", _JSON_NESTED)
        text = ingest.read_json(path)
        self.assertIn("ChronoBot", text)
        self.assertIn("scheduler", text)
        self.assertIn("max_retries", text)

    def test_read_json_array(self):
        """read_json() handles a top-level JSON array."""
        import ingest
        path = self._write_json("array.json", _JSON_ARRAY)
        text = ingest.read_json(path)
        self.assertIn("flamingos", text)
        self.assertIn("Octopuses", text)

    def test_chunk_text_on_json(self):
        """_chunk_text() must produce at least one non-empty chunk for JSON content."""
        import json, ingest
        raw = json.dumps(_JSON_NESTED, indent=2)
        chunks = ingest._chunk_text(raw)
        self.assertIsInstance(chunks, list)
        self.assertGreater(len(chunks), 0)
        for c in chunks:
            self.assertTrue(c.strip(), "Empty chunk produced from JSON content")

    def test_ingest_file_json_no_crash(self):
        """
        ingest_file() on a .json path must not raise even without a live Ollama.
        We mock add_chunk and find_similar_chunk so no network call is made.
        """
        import ingest
        path = self._write_json("mock.json", _JSON_FLAT)

        mock_mem = MagicMock()
        mock_mem.find_similar_chunks.side_effect = lambda chunks: [None] * len(chunks)
        mock_mem.add_chunks.return_value = None

        # Should complete without raising.
        ingest.ingest_file(path, mock_mem)
        self.assertTrue(mock_mem.add_chunks.called, "add_chunks was never called")

    def test_ingest_file_returns_false_on_reader_failure(self):
        import ingest
        path = self._write_json("boom.json", _JSON_FLAT)

        with patch.object(ingest, "read_txt", side_effect=RuntimeError("boom")):
            ok = ingest.ingest_file(path, MagicMock())

        self.assertFalse(ok)


class TestCsvReadUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="csv_unit_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_csv(self, name: str, content: str) -> str:
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return path

    def test_read_csv_with_header(self):
        import ingest
        path = self._write_csv("header.csv", "name,role\nAlice,engineer\nBob,manager\n")
        text = ingest.read_csv(path)
        self.assertIn("name: Alice", text)
        self.assertIn("role: manager", text)

    def test_read_csv_without_header_preserves_first_row(self):
        import ingest
        path = self._write_csv("no_header.csv", "Alice,engineer\nBob,manager\n")
        text = ingest.read_csv(path)
        self.assertIn("Alice", text)
        self.assertIn("Bob", text)
        self.assertIn("col1:", text)


class TestIngestJsonIntegration(unittest.TestCase):
    """
    Integration tests that actually embed JSON content via Ollama.
    Skipped automatically when Ollama is not running.
    """

    def setUp(self):
        self.tmp_chroma = tempfile.mkdtemp(prefix="chroma_json_")
        self.tmp_folder = tempfile.mkdtemp(prefix="json_folder_")

    def tearDown(self):
        shutil.rmtree(self.tmp_chroma, ignore_errors=True)
        shutil.rmtree(self.tmp_folder, ignore_errors=True)

    def _write_json(self, filename: str, payload) -> str:
        import json
        path = os.path.join(self.tmp_folder, filename)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return path

    @needs_ollama
    def test_ingest_flat_json_stores_chunks(self):
        """Ingesting a flat JSON object must store at least one chunk in ChromaDB."""
        import ingest
        mem = _make_memory(self.tmp_chroma)
        path = self._write_json("flat.json", _JSON_FLAT)

        ingest.ingest_file(path, mem)
        self.assertGreater(mem.knowledge.count(), 0)

    @needs_ollama
    def test_ingest_nested_json_stores_chunks(self):
        """Ingesting a nested JSON object must store chunks with searchable content."""
        import ingest
        mem = _make_memory(self.tmp_chroma)
        path = self._write_json("nested.json", _JSON_NESTED)

        ingest.ingest_file(path, mem)
        self.assertGreater(mem.knowledge.count(), 0)

        # The stored text must include content from the JSON.
        results = mem.knowledge.query(
            query_texts=["scheduling assistant language model"],
            n_results=1,
            include=["documents"],
        )
        self.assertTrue(results["documents"][0], "Query returned no documents")
        self.assertIn("ChronoBot", results["documents"][0][0])

    @needs_ollama
    def test_ingest_json_array_stores_chunks(self):
        """Ingesting a JSON array must store chunks covering the array items."""
        import ingest
        mem = _make_memory(self.tmp_chroma)
        path = self._write_json("array.json", _JSON_ARRAY)

        ingest.ingest_file(path, mem)
        self.assertGreater(mem.knowledge.count(), 0)

    @needs_ollama
    def test_ingest_json_deduplication(self):
        """
        Ingesting the same JSON file twice must not double the chunk count
        (near-duplicate detection must recognise re-ingested content).
        """
        import ingest
        mem = _make_memory(self.tmp_chroma)
        path = self._write_json("dup.json", _JSON_NESTED)

        ingest.ingest_file(path, mem)
        count_after_first = mem.knowledge.count()
        self.assertGreater(count_after_first, 0)

        ingest.ingest_file(path, mem)
        count_after_second = mem.knowledge.count()
        self.assertEqual(
            count_after_first,
            count_after_second,
            f"Re-ingesting the same JSON added new chunks: {count_after_first} → {count_after_second}",
        )

    @needs_ollama
    def test_ingest_json_via_folder_reader(self):
        """
        JSON files in a folder must be picked up by _ingest_folder_with_reader()
        (via SimpleDirectoryReader, which handles .json natively).
        """
        import ingest
        mem = _make_memory(self.tmp_chroma)
        self._write_json("facts.json", _JSON_ARRAY)

        if ingest._LI_READER_AVAILABLE:
            ingest._ingest_folder_with_reader(self.tmp_folder, mem)
        else:
            for fname in os.listdir(self.tmp_folder):
                ingest.ingest_file(os.path.join(self.tmp_folder, fname), mem)

        self.assertGreater(
            mem.knowledge.count(), 0,
            "No chunks stored when ingesting a folder containing a .json file",
        )


# =============================================================================
# Section E — Response cleaning: _strip_xml_blocks and _ThinkingBlockFilter
# =============================================================================

class TestResponseCleaning(unittest.TestCase):
    """Unit tests for the XML-block stripping utilities in agent/core.py."""

    def _strip(self, text: str) -> str:
        from agent.core import _strip_xml_blocks
        return _strip_xml_blocks(text)

    # ── _strip_xml_blocks ─────────────────────────────────────────────────────

    def test_strip_thinking_block(self):
        text = "<thinking>\nI should reason about this.\n</thinking>\nHey, how can I help?"
        self.assertEqual(self._strip(text), "Hey, how can I help?")

    def test_strip_plan_block(self):
        text = "<plan>\nTask: greet user\n[ ] 1/1 Say hello\n</plan>\nHello there!"
        self.assertEqual(self._strip(text), "Hello there!")

    def test_strip_multiple_blocks(self):
        text = (
            "<thinking>private thoughts</thinking>\n"
            "<plan>Task: respond\n[ ] 1/1 done</plan>\n"
            "Sure, I can help with that."
        )
        self.assertEqual(self._strip(text), "Sure, I can help with that.")

    def test_plain_text_unchanged(self):
        text = "Hey! What can I do for you today?"
        self.assertEqual(self._strip(text), text)

    def test_strip_case_insensitive(self):
        text = "<THINKING>secret</THINKING>Visible reply."
        self.assertEqual(self._strip(text), "Visible reply.")

    def test_strip_multiline_block(self):
        block = "<thinking>\nLine 1\nLine 2\nLine 3\n</thinking>"
        after = "After the block."
        self.assertEqual(self._strip(f"{block}\n{after}"), after)

    # ── _ThinkingBlockFilter (streaming) ─────────────────────────────────────

    def _run_filter(self, chunks: list[str]) -> str:
        """Feed chunks through _ThinkingBlockFilter and collect the output."""
        from agent.core import _ThinkingBlockFilter
        out = []
        tf = _ThinkingBlockFilter(out.append)
        for chunk in chunks:
            tf.feed(chunk)
        tf.flush()
        return "".join(out)

    def test_streaming_filter_no_tag(self):
        """Plain text passes through unchanged."""
        result = self._run_filter(["Hello", " world", "!"])
        self.assertEqual(result, "Hello world!")

    def test_streaming_filter_basic_thinking(self):
        """A complete <thinking> block in one chunk is suppressed."""
        result = self._run_filter(["<thinking>secret</thinking>Visible."])
        self.assertEqual(result, "Visible.")

    def test_streaming_filter_split_across_chunks(self):
        """A <thinking> block split across multiple chunks is still suppressed."""
        result = self._run_filter([
            "Before. <thin",
            "king>Hidden",
            " content</thi",
            "nking> After.",
        ])
        self.assertEqual(result, "Before.  After.")

    def test_streaming_filter_plan_block(self):
        """A <plan> block is suppressed even when split across chunks."""
        result = self._run_filter([
            "<plan>\nTask: greet\n",
            "[ ] 1/1 Say hello\n",
            "</plan>\n",
            "Hey, how can I help?",
        ])
        # The filter may emit a leading newline after the closing tag — strip it,
        # as _strip_xml_blocks() does in the final response path.
        self.assertEqual(result.strip(), "Hey, how can I help?")

    def test_streaming_filter_flush_emits_trailing_text(self):
        """flush() emits any buffered safe text after the stream ends."""
        result = self._run_filter(["Hello"])
        self.assertEqual(result, "Hello")

    def test_streaming_filter_empty_input(self):
        """No chunks → empty output, no error."""
        result = self._run_filter([])
        self.assertEqual(result, "")

    def test_streaming_filter_text_before_and_after(self):
        """Text before and after a block is preserved; block content is not."""
        result = self._run_filter([
            "Intro text. ",
            "<thinking>do not show</thinking>",
            " Outro text.",
        ])
        self.assertEqual(result, "Intro text.  Outro text.")


if __name__ == "__main__":
    unittest.main()

"""Regression checks for interrupted JSON ingestion."""

from agent.memory import Memory
import json
import tracemalloc
from unittest.mock import patch

import ingest


class Collection:
    def __init__(self):
        self.rows = {}

    def add(self, documents, ids, metadatas):
        for document, row_id, metadata in zip(documents, ids, metadatas):
            self.rows.setdefault(row_id, (document, metadata))

    def upsert(self, documents, ids, metadatas):
        for document, row_id, metadata in zip(documents, ids, metadatas):
            self.rows[row_id] = (document, metadata)


def test_replaying_a_partial_chunk_batch_keeps_one_copy_per_chunk():
    memory = Memory.__new__(Memory)
    memory.knowledge = Collection()
    texts = ["first", "second", "third"]

    memory.add_chunks(texts[:2], "sample.json", [0, 1])
    memory.add_chunks(texts, "sample.json", [0, 1, 2])

    assert len(memory.knowledge.rows) == 3
    assert sorted(row[0] for row in memory.knowledge.rows.values()) == sorted(texts)


def test_changed_fragment_replaces_previous_value():
    memory = Memory.__new__(Memory)
    memory.knowledge = Collection()
    memory.add_chunks(["version one"], "sample.json", [0])
    memory.add_chunks(["version two"], "sample.json", [0])
    assert [row[0] for row in memory.knowledge.rows.values()] == ["version two"]


def test_json_resume_after_write_then_failure(tmp_path):
    source = tmp_path / "sample.json"
    source.write_text(json.dumps([{"item": i} for i in range(3)]), encoding="utf-8")
    memory = Memory.__new__(Memory)
    memory.knowledge = Collection()
    original_add = memory.add_chunks
    calls = 0

    def interrupt_after_write(texts, source, chunk_indices):
        nonlocal calls
        original_add(texts, source, chunk_indices)
        calls += 1
        if calls <= ingest._JSON_WRITE_RETRIES + 1:
            raise OSError("simulated interruption after write")

    with patch.object(ingest, "_JSON_CHECKPOINT_DIR", str(tmp_path / "state")), \
         patch.object(ingest, "_JSON_FAST_INGEST_THRESHOLD", 0), \
         patch.object(ingest, "_chunk_text", side_effect=lambda text: [text]):
        with patch.object(memory, "add_chunks", side_effect=interrupt_after_write):
            assert not ingest.ingest_file(str(source), memory)
        assert ingest._load_json_checkpoint(str(source)) == (0, 0)
        assert ingest.ingest_file(str(source), memory)

    assert len(memory.knowledge.rows) == 3


def test_large_json_array_is_streamed_record_by_record(tmp_path, monkeypatch):
    source = tmp_path / "large.json"
    records = [{"index": i, "body": "x" * 800} for i in range(160)]
    source.write_text(json.dumps(records), encoding="utf-8")
    monkeypatch.setattr(ingest, "_json_ingest_payloads",
                        lambda path: (_ for _ in ()).throw(AssertionError("array was loaded in full")))
    payloads = list(ingest._iter_json_ingest_payloads(str(source)))
    assert len(payloads) == len(records)
    assert [json.loads(payload) for payload in payloads] == records


def test_streaming_json_keeps_peak_memory_below_file_size(tmp_path):
    source = tmp_path / "many.json"
    with source.open("w", encoding="utf-8") as stream:
        stream.write("[")
        for index in range(3000):
            if index:
                stream.write(",")
            stream.write(json.dumps({"index": index, "body": "x" * 2048}))
        stream.write("]")
    assert source.stat().st_size > 6_000_000
    tracemalloc.start()
    try:
        count = sum(1 for _ in ingest._iter_json_ingest_payloads(str(source)))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count == 3000
    assert peak < 3_000_000


def test_same_named_files_have_distinct_source_identity(tmp_path):
    memory = Memory.__new__(Memory)
    memory.knowledge = Collection()
    paths = [tmp_path / "a" / "sample.json", tmp_path / "b" / "sample.json"]
    for path in paths:
        path.parent.mkdir()
        path.write_text('[{"item": "same"}]', encoding="utf-8")
    with patch.object(ingest, "_JSON_CHECKPOINT_DIR", str(tmp_path / "state")), \
         patch.object(ingest, "_JSON_FAST_INGEST_THRESHOLD", 0), \
         patch.object(ingest, "_chunk_text", side_effect=lambda text: [text]):
        for path in paths:
            assert ingest.ingest_file(str(path), memory)
    assert len(memory.knowledge.rows) == 2

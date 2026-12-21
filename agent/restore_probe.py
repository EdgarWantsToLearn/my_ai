"""Offline store checks. Run in a child so all Chroma handles close before rename."""
import json
from pathlib import Path
import sys

from agent.chroma_runtime import prepare_chroma


def check_versions(store, versions):
    for source, record in versions.items():
        generation = record["generation"]
        count = record["count"]
        if type(count) is not int or count < 0:
            raise ValueError("Invalid fragment count")
        for start in range(0, count, 500):
            ids = [f"doc-{generation}-{i}" for i in range(start, min(count, start+500))]
            rows = store.get(ids=ids, include=["metadatas"])
            if set(ids) != set(rows["ids"]) or any(
                m["source"] != source or m["generation"] != generation for m in rows["metadatas"]
            ):
                raise ValueError("Incomplete document version")


def query_sample(collection, where=None):
    row = collection.get(where=where, limit=1, include=["embeddings", "metadatas"])
    if not row["ids"]:
        if where is None and collection.count():
            raise ValueError("Missing sample")
        return
    vector = row["embeddings"][0]
    meta = row["metadatas"][0] or {}
    if collection.name in {"conversations", "corrections"} and meta.get("session"):
        where = {"session": meta["session"]}
    match = collection.query(query_embeddings=[vector], n_results=1, where=where,
                             include=["metadatas"])
    if not match["ids"][0]:
        raise ValueError("Index query failed")
    if where and any((match["metadatas"][0][0] or {}).get(k) != v for k, v in where.items()):
        raise ValueError("Unexpected filter result")


def probe(path):
    import chromadb
    from chromadb.config import Settings

    prepare_chroma()
    with chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False)) as client:
        collections = {c.name: c for c in client.list_collections()}
        versions = path / "document_versions.json"
        if not collections:
            raise ValueError("Missing collections")
        if versions.exists() or collections.keys() & {"knowledge", "corrections", "conversations"}:
            if not {"knowledge", "corrections", "conversations"} <= collections.keys():
                raise ValueError("Missing Gnosis collection")
            knowledge = collections["knowledge"]
            if versions.exists():
                check_versions(knowledge, json.loads(versions.read_text(encoding="utf-8")))
            # Revisit a cold knowledge segment after opening the private collections.
            query_sample(knowledge)
            query_sample(collections["conversations"])
            query_sample(collections["corrections"])
            query_sample(knowledge, {"corrected": True})
        for collection in collections.values():
            query_sample(collection)


if __name__ == "__main__":
    probe(Path(sys.argv[1]))

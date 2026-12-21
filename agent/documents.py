"""Versioned Chroma documents. A single atomic manifest selects visible rows."""
import hashlib
import itertools
import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

_writer = threading.Lock()
_visibility = threading.RLock()


def groups(items, size=32):
    iterator = iter(items)
    while batch := list(itertools.islice(iterator, size)):
        yield batch


class Documents:
    def __init__(self, directory, collection, model):
        self.model = model
        self.path = Path(directory) / "document_versions.json"
        self.collection = collection

        self.lock = threading.RLock()
        self.invalidate = None

    def _switch(self, versions, source, replacement):
        old = versions.get(source, {})
        replacement["cleanup"] = old.get("generation") if old.get("count") else None
        versions[source] = replacement

    def _finish_cleanup(self, versions):
        dirty = False
        for source, row in versions.items():
            if "cleanup" not in row:
                continue
            if row["cleanup"] and self.invalidate:
                self.invalidate(row["cleanup"])
            self._clean(source, row["generation"] if row["count"] else None)
            del row["cleanup"]
            dirty = True
        if dirty:
            self._commit(versions)

    def recover(self):
        with _writer, self.lock, _visibility:
            self._finish_cleanup(self.active())

    def active(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _commit(self, versions):
        temp = self.path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        with temp.open("x", encoding="utf-8") as stream:
            json.dump(versions, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.path)

    def query(self, *, documents_only=False, **kwargs):
        with _visibility:
            versions = self.active()
            excluded = ["summary", *versions]
            if documents_only:
                excluded.extend(["user_memory", "user_validated"])
            legacy = {"$and": [{"source": {"$nin": excluded}},
                               {"kind": {"$ne": "versioned"}}]}
            ids = [row["generation"] for row in versions.values()]
            where = {"$or": [legacy, {"generation": {"$in": ids}}]} if ids else legacy
            return self.collection.query(where=where, **kwargs)

    def _clean(self, source, keep=None):
        where = {"source": source}
        if keep:
            where = {"$and": [where, {"generation": {"$ne": keep}}]}
        while True:
            ids = self.collection.get(where=where, limit=500, include=[])["ids"]
            if not ids:
                return
            self.collection.delete(ids=ids)
            if self.collection.get(ids=ids, include=[])["ids"]:
                raise RuntimeError("Document cleanup incomplete")

    def remove(self, source):
        with _writer, self.lock, _visibility:
            versions = self.active()
            if source not in versions:
                raise ValueError("Unknown indexed source")
            # Tombstone hides legacy rows too if cleanup is interrupted.
            self._finish_cleanup(versions)
            self._switch(versions, source, dict(generation="removed", count=0))
            self._commit(versions)
            self._finish_cleanup(versions)

    def publish(self, source, chunks, *, previous=None, validate=None, fingerprint=None, splitter="pre-split-v1"):
        if source in {"user_memory", "user_validated", "summary"}:
            raise ValueError("Reserved source")
        with _writer:
            versions = self.active()
            with self.lock, _visibility:
                self._finish_cleanup(versions)
            metric = self.collection.configuration["hnsw"]["space"]
            profile = dict(model=self.model, metric=metric, splitter=splitter)
            for row in versions.values():
                if row.get("count") and row.get("model", self.model) != self.model:
                    raise ValueError("Embedding model changed. Rebuild on an isolated copy.")
            if previous and (previous not in versions or previous == source or source in versions):
                raise ValueError("Invalid source move")
            active = versions.get(source, {})
            compatible = all(active.get(k) == v for k, v in profile.items())
            if not previous and compatible and fingerprint and fingerprint == active.get("fingerprint"):
                validate()
                return active["count"]
            # Keep staging separate from the published generation even after a crash.
            identity = json.dumps([source, profile], sort_keys=True).encode()
            pending = self.path.with_name("pending-" + hashlib.sha256(identity).hexdigest())
            generation = pending.read_text() if pending.exists() else ""
            if not generation or generation == versions.get(source, {}).get("generation"):
                generation = uuid.uuid4().hex
                pending.write_text(generation)
            count = 0
            digest = hashlib.sha256(identity)
            for batch in groups(chunks):
                for text in batch:
                    digest.update(hashlib.sha256(text.encode()).digest())
                indices = range(count, count + len(batch))
                ids = [f"doc-{generation}-{i}" for i in indices]
                metadata = [dict(**profile, kind="versioned", source=source, generation=generation,
                                 timestamp=datetime.now().isoformat(), chunk=i) for i in indices]
                cached = self.collection.get(ids=ids, include=["documents"])
                if dict(zip(cached["ids"], cached["documents"])) != dict(zip(ids, batch)):
                    reusable = {}
                    if compatible and active.get("count"):
                        old_ids = [f"doc-{active['generation']}-{i}" for i in indices]
                        old = self.collection.get(ids=old_ids, include=["documents", "embeddings"])
                        reusable = dict(zip(old["documents"], old["embeddings"]))
                    for reuse in (True, False):
                        selected = [i for i, text in enumerate(batch) if (text in reusable) == reuse]
                        if selected:
                            vectors = {"embeddings": [reusable[batch[i]] for i in selected]} if reuse else {}
                            self.collection.upsert(ids=[ids[i] for i in selected],
                                                   documents=[batch[i] for i in selected],
                                                   metadatas=[metadata[i] for i in selected], **vectors)
                rows = self.collection.get(ids=ids, include=["documents"])
                if dict(zip(rows["ids"], rows["documents"])) != dict(zip(ids, batch)):
                    raise RuntimeError("Document verification failed")
                count += len(batch)
            # A resumed input may have shrunk since the interrupted batch.
            tail = {"$and": [{"generation": generation}, {"chunk": {"$gte": count}}]}
            if self.collection.get(where=tail, limit=1, include=[])["ids"]:
                self.collection.delete(where=tail)
                if self.collection.get(where=tail, limit=1, include=[])["ids"]:
                    raise RuntimeError("Staging contains obsolete fragments")
            if count:
                sample = self.collection.get(ids=[f"doc-{generation}-0"], include=["embeddings"])
                profile["dimension"] = len(sample["embeddings"][0])
            if validate:
                validate()
            with self.lock, _visibility:
                signature = digest.hexdigest()
                if not previous and versions.get(source, {}).get("digest") == signature:
                    if fingerprint and active.get("fingerprint") != fingerprint:
                        active["fingerprint"] = fingerprint
                        self._commit(versions)
                    self._clean(source, versions[source]["generation"])
                    pending.unlink(missing_ok=True)
                    return count
                self._switch(versions, source, dict(**profile, generation=generation,
                                                    count=count, digest=signature, fingerprint=fingerprint))
                if previous:
                    self._switch(versions, previous, dict(generation="removed", count=0))
                # Visibility and the list of remaining work change atomically.
                self._commit(versions)
                self._finish_cleanup(versions)
                pending.unlink(missing_ok=True)
            return count

"""Cold reopen with three collections, independent of Ollama and its tokenizer."""
import sys

import chromadb
import pytest

from agent.chroma_runtime import prepare_chroma


@pytest.mark.chroma
@pytest.mark.parametrize("size", [2, 1100])
def test_alternate_collections_after_cold_open(tmp_path, size):
    prepare_chroma()
    prepare_chroma()
    if sys.platform == "win32":
        import ctypes
        assert ctypes.windll.msvcrt._getmaxstdio() >= 2048

    names = ("knowledge", "corrections", "conversations")
    with chromadb.PersistentClient(path=str(tmp_path)) as db:
        for index, name in enumerate(names):
            n = size if index == 0 else 1
            db.create_collection(name, embedding_function=None).add(
                ids=[f"{name}-{i}" for i in range(n)],
                embeddings=[[float(i), 1.0] for i in range(n)],
                metadatas=[{"target": i == 0} for i in range(n)],
            )
    with chromadb.PersistentClient(path=str(tmp_path)) as db:
        collections = [db.get_collection(name, embedding_function=None) for name in names]
        assert collections[0].get(where={"target": True})["ids"] == ["knowledge-0"]
        for index in (0, 1, 0, 2, 1, 2, 0, 1, 0):
            found = collections[index].query(query_embeddings=[[0., 1.]], n_results=1,
                                             where={"target": True})
            assert found["ids"] == [[names[index] + "-0"]]

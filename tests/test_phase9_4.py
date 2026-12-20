import pytest
from scripts.backend_integration import check_gpu, check_reply


@pytest.mark.parametrize("answer", ["15","5 or 6","5.0","55",""])
def test_wrong_answer(answer):
    with pytest.raises(RuntimeError):
        check_reply(answer, {"type":"done"})


def test_reply():
    check_reply(" 5\n", {"type":"done"})
    with pytest.raises(RuntimeError):
        check_reply("5", {"type":"done","response":"50"})
    with pytest.raises(RuntimeError):
        check_reply("5", {"type":"error"})


def test_residency():
    for value in (0, 94):
        with pytest.raises(RuntimeError):
            check_gpu({"size":100, "size_vram":value})
    check_gpu({"size":100,"size_vram":95})


@pytest.mark.chroma
def test_chroma_offline(tmp_path):
    import chromadb
    db = chromadb.PersistentClient(path=str(tmp_path))
    coll = db.create_collection("offline", embedding_function=None)
    coll.add(ids=["first","second"], embeddings=[[1.,0.],[0.,1.]])
    assert coll.query(query_embeddings=[[0.,1.]], n_results=1)["ids"] == [["second"]]
    coll.delete(ids=["second"])
    assert coll.get()["ids"] == ["first"]

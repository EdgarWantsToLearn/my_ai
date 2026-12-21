from concurrent.futures import ThreadPoolExecutor
import threading
import time
import pytest
from agent.operations import Operation, before_commit, current, CancelledOperation
from agent.receipts import Receipts
from agent.memory import PublicInputError


def perform(log, op, write, payload="item"):
    token = current.set(op)
    try:
        op.start(time.perf_counter()+10)
        return log.perform("remember", payload, write, lambda x:x)
    finally:
        current.reset(token)


@pytest.mark.parametrize("after", [False, True])
def test_cancel_before_or_after(tmp_path, after):
    log = Receipts(tmp_path)
    started, release = threading.Event(), threading.Event()
    changes = []
    def write():
        if after:
            before_commit()
        started.set()
        assert release.wait(5)
        if not after:
            before_commit()
        changes.append(1)
        return "id"
    with ThreadPoolExecutor() as pool:
        op = Operation("test")
        f = pool.submit(perform,log,op,write)
        assert started.wait(5)
        with pytest.raises(PublicInputError):
            perform(log,Operation("test"),write)
        op.cancel()
        assert log.status("test")["state"] == ("unknown" if after else "cancelled")
        release.set()
        if after:
            assert f.result() == ("id",False)
            assert perform(Receipts(tmp_path), Operation("test"), write) == ("id",True)
            with pytest.raises(PublicInputError):
                perform(log,Operation("test"),write,"new")
        else:
            with pytest.raises(CancelledOperation):
                f.result()
    assert changes == ([1] if after else [])
    assert log.status("test")["state"] == ("committed" if after else "cancelled")

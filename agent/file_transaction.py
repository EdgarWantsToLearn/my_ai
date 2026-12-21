"""One backend writer. Recover a paired file/backup on the next access."""
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time

from agent.operations import before_commit, current

lock = threading.RLock()


def digest(path):
    try:
        with open(path, "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def journal(path):
    key = hashlib.sha256(os.fsencode(os.path.normcase(path.name))).hexdigest()
    return path.with_name(".my_ai_txn_" + key)


def _recover(path):
    folder = journal(path)
    if not os.path.lexists(folder):
        return
    backup = Path(str(path) + ".bak")
    names = {"ready", "stage", "previous", "backup", "new"}
    if (folder.resolve() != folder or backup.resolve() != backup or
            any(p.name not in names or p.is_symlink() or not p.is_file() for p in folder.iterdir())):
        raise OSError("Unsafe file recovery paths")
    ready = folder / "ready"
    if ready.exists():
        old, previous = json.loads(ready.read_bytes())
        # Consuming 'new' by rename is the point of no return.
        if old is not None and (folder / "new").exists() and not (folder / "backup").exists():
            if digest(backup) != previous:
                if digest(backup) != old:
                    raise OSError("Backup changed during recovery")
                if previous is None:
                    backup.unlink()
                elif digest(folder / "previous") == previous:
                    os.replace(folder / "previous", backup)
                else:
                    raise OSError("Damaged backup journal")
        ready.unlink()
    for name in names - {"ready"}:
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()


def recover(safe):
    with lock:
        path = Path(safe)
        if safe.lower().endswith(".bak"):
            _recover(Path(safe[:-4]))
        _recover(path)


def snapshot(safe):
    with lock:
        recover(safe)
        path = Path(safe)
        backup = Path(safe + ".bak")
        if backup.resolve() != backup or backup.is_symlink():
            raise OSError("Unsafe backup path")
        return safe, digest(path), digest(backup)


def _stage(dst, data):
    with dst.open("xb") as stream:
        if isinstance(data, Path):
            with data.open("rb") as source:
                shutil.copyfileobj(source, stream)
        else:
            stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def publish(safe, data, grant):
    version = snapshot(safe)
    if grant and grant["version"] != version:
        raise OSError("File changed. Read again and request new approval.")
    _, old, previous = version
    path = Path(safe)
    backup = Path(safe + ".bak")
    folder = journal(path)
    op = current.get()
    folder.mkdir(parents=True)
    try:
        _stage(folder / "new", data)
        if old is not None:
            _stage(folder / "backup", path)
            if previous is not None:
                _stage(folder / "previous", backup)
            if digest(folder / "backup") != old or digest(folder / "previous") != previous:
                raise OSError("File changed during write.")
        _stage(folder / "stage", json.dumps([old, previous]).encode())
        os.replace(folder / "stage", folder / "ready")
        if old is not None:
            if digest(backup) != previous or digest(path) != old:
                raise OSError("File changed during write.")
            if op:
                op.stage_backup(True)
            os.replace(folder / "backup", str(backup))
        with grant["commit_lock"] if grant else nullcontext():
            if grant and (grant["cancelled"].is_set() or time.monotonic() > grant["expires"]):
                raise OSError("Tool approval expired or was cancelled before commit.")
            if digest(path) != old or (old is not None and digest(backup) != old):
                raise OSError("File changed during write.")
            if grant and any(digest(source) != version for source, version in grant.get("sources", {}).items()):
                raise OSError("Source changed since approval.")
            before_commit()
            os.replace(folder / "new", safe)
        if digest(path) != hashlib.sha256(data).hexdigest() or (old is not None and digest(backup) != old):
            raise OSError("Written file verification failed.")
        return {"bytes_written": len(data), "backup_created": old is not None, "backup_digest": old}
    finally:
        _recover(path)
        if op:
            op.stage_backup(False)

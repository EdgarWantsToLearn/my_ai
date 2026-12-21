"""Durable mutation receipts. The payload is fingerprinted, never stored."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import threading

from agent.operations import current, CancelledOperation

_live = {}
_guard = threading.Lock()


class Receipts:
    def __init__(self, directory):
        self.path = Path(directory) / "operations.sqlite3"

    def _open(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=3)
        db.execute("""CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY, kind TEXT, fingerprint TEXT, state TEXT, result TEXT)""")
        return db

    def status(self, key):
        with _guard, closing(self._open()) as db:
            row = db.execute("SELECT kind,state,result FROM operations WHERE id=?", (key,)).fetchone()
            if not row:
                return {"state": "not_found"}
            op = _live.get((self.path, key))
            return {"kind": row[0], "state": op.state if op else row[1],
                    "result": json.loads(row[2]) if row[2] else None}

    def perform(self, kind, payload, action, summarize):
        from agent.memory import PublicInputError
        op = current.get()
        if op is None:
            return action(), False
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        key = (self.path, op.key)
        with closing(self._open()) as db:
            with _guard:
                # A crash with no final receipt is ambiguous. Never replay it blindly.
                inserted = db.execute("INSERT OR IGNORE INTO operations VALUES (?,?,?,'unknown',NULL)",
                                      (op.key, kind, digest)).rowcount
                if not inserted:
                    old = db.execute("SELECT kind,fingerprint,state,result FROM operations WHERE id=?",
                                     (op.key,)).fetchone()
                    if old[:2] != (kind, digest):
                        raise PublicInputError("Operation ID already used for a different action.")
                    if old[2] != "committed":
                        raise PublicInputError("Operation already recorded. Check operation_status.")
                    op.committed()
                    return json.loads(old[3]), True
                _live[key] = op
            try:
                if op.state == "cancelled":
                    raise CancelledOperation()
                value = action()
                result = json.dumps(summarize(value))
                db.execute("UPDATE operations SET state='committed', result=? WHERE id=?", (result, op.key))
                op.committed()
                return value, False
            except Exception:
                op.finish("failed")
                db.execute("UPDATE operations SET state=? WHERE id=?", (op.state, op.key))
                raise
            finally:
                with _guard:
                    _live.pop(key, None)

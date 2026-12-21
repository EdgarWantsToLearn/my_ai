"""One operation can span several request frames and outlive its caller."""
from contextvars import ContextVar
from threading import Lock
from time import perf_counter

current = ContextVar("operation", default=None)


class CancelledOperation(RuntimeError):
    pass


class Operation:
    def __init__(self, key):
        self.key = key
        self.state = "pending"
        self.expires = None
        self.lock = Lock()
        self.committing = False
        self.staging = False

    def start(self, expires):
        with self.lock:
            if self.state != "pending":
                raise ValueError("Operation is no longer pending")
            self.expires = expires
            self.state = "running"

    def cancel(self):
        with self.lock:
            if self.state in {"pending", "running"}:
                self.state = "unknown" if self.committing or self.staging else "cancelled"

    def stage_backup(self, active):
        with self.lock:
            if active and (self.state != "running" or perf_counter() >= self.expires):
                self.state = "cancelled"
                raise CancelledOperation("Operation cancelled before backup")
            self.staging = active
            if not active and self.state == "unknown" and not self.committing:
                self.state = "cancelled"

    def finish(self, state):
        with self.lock:
            if self.state == "running":
                self.state = "unknown" if state == "failed" and self.committing else state

    def begin_commit(self):
        with self.lock:
            if self.state != "running" or perf_counter() >= self.expires:
                self.state = "unknown" if self.staging else "cancelled"
                raise CancelledOperation("Operation cancelled before commit")
            self.committing = True

    def committed(self):
        with self.lock:
            self.state = "committed"


def before_commit():
    op = current.get()
    if op:
        op.begin_commit()

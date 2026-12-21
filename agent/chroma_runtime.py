"""Shared initialization for the local Chroma store, including offline tools."""
import os
import sys
import threading

_lock = threading.Lock()


def require_ready(path):
    if os.path.exists(os.path.abspath(path) + ".restore-pending"):
        raise RuntimeError("Restore pending. Stop the backend and run python backup.py recover.")


def prepare_chroma():
    """Size the Windows CRT stream table before Chroma constructs its Rust cache.

    Chroma 1.5.9 derives HNSW cache capacity from msvcrt._getmaxstdio() // 5.
    The Windows default (512) reproducibly evicts a small, unflushed segment
    when alternating collections on the audit snapshot. 2048 is process-local.
    Never decrease a limit supplied by the host or modify persisted indexes.
    """
    if sys.platform != "win32":
        return
    import ctypes
    crt = ctypes.CDLL("msvcrt")
    with _lock:
        if crt._getmaxstdio() < 2048 and crt._setmaxstdio(2048) < 2048:
            raise RuntimeError("Insufficient Windows stream capacity for Chroma")

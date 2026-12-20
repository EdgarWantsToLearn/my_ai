"""
Backup and restore your AI's ChromaDB database.

Usage:
  python backup.py            <- create a backup now
  python backup.py list       <- list all backups
  python backup.py restore    <- restore the latest backup
  python backup.py restore 2  <- restore a specific backup by number
"""

import sys
import os
import shutil
import time
import sqlite3
import uuid
import hashlib
import json
import subprocess
from contextlib import closing
from datetime import datetime
from rich.console import Console
from rich.table import Table

console = Console(highlight=False)

_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH     = os.path.join(_DATA_DIR, "chroma_db")
BACKUP_DIR  = os.path.join(_DATA_DIR, "backups")
MAX_BACKUPS = 5
_MANIFEST = "backup_manifest.json"


def _file_state(root: str) -> dict[str, tuple[int, int]]:
    state = {}
    for folder, _, filenames in os.walk(root):
        for filename in filenames:
            path = os.path.join(folder, filename)
            stat = os.stat(path)
            state[os.path.relpath(path, root)] = (stat.st_size, stat.st_mtime_ns)
    return state


def _write_manifest(root: str) -> None:
    files = {}
    for relative in _file_state(root):
        if relative == _MANIFEST:
            continue
        digest = hashlib.sha256()
        with open(os.path.join(root, relative), "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        files[relative] = digest.hexdigest()
    with open(os.path.join(root, _MANIFEST), "w", encoding="utf-8") as stream:
        json.dump({"files": files}, stream, sort_keys=True)


# ── Backup ─────────────────────────────────────────────────────────────────────

def create_backup():
    started = time.monotonic()
    if not os.path.exists(DB_PATH):
        console.print("[red]ERR[/red] No database found at data/chroma_db/")
        return

    os.makedirs(BACKUP_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_path = os.path.join(BACKUP_DIR, f"backup_{timestamp}")

    staging = backup_path + ".staging-" + uuid.uuid4().hex
    try:
        before = _file_state(DB_PATH)
        shutil.copytree(DB_PATH, staging)
        copied = _file_state(staging)
        if before != _file_state(DB_PATH) or {
            name: size for name, (size, _) in before.items()
        } != {name: size for name, (size, _) in copied.items()}:
            raise RuntimeError("Database changed while the backup was copied; stop the backend and retry")
        if not _validate_database(staging):
            raise ValueError("Copied database failed validation")
        _write_manifest(staging)
        os.replace(staging, backup_path)
    finally:
        if os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)
    console.print(f"[green]OK[/green] Backup created: {backup_path}")

    _cleanup_old_backups()
    return {"seconds": time.monotonic()-started, "bytes": sum(s for s, _ in _file_state(backup_path).values())}


def _cleanup_old_backups():
    """Keep only the last MAX_BACKUPS backups."""
    backups = _list_backups()
    if len(backups) > MAX_BACKUPS:
        to_delete = backups[MAX_BACKUPS:]
        for path in to_delete:
            shutil.rmtree(path)
            console.print(f"[dim]Removed old backup: {os.path.basename(path)}[/dim]")


# ── List ───────────────────────────────────────────────────────────────────────

def _list_backups() -> list[str]:
    """Return backup paths sorted newest first."""
    if not os.path.exists(BACKUP_DIR):
        return []
    entries = [
        os.path.join(BACKUP_DIR, d)
        for d in os.listdir(BACKUP_DIR)
        if d.startswith("backup_") and ".staging-" not in d
    ]
    return sorted(entries, reverse=True)


def list_backups():
    backups = _list_backups()
    if not backups:
        console.print("[yellow]No backups found.[/yellow]")
        return

    table = Table(title="Available Backups", show_lines=True)
    table.add_column("#",    style="dim", width=4)
    table.add_column("Name", style="cyan")
    table.add_column("Size", justify="right")

    for i, path in enumerate(backups, 1):
        size_mb = _folder_size_mb(path)
        label = "[green]latest[/green]" if i == 1 else ""
        table.add_row(str(i), f"{os.path.basename(path)} {label}", f"{size_mb:.1f} MB")

    console.print(table)


def _folder_size_mb(path: str) -> float:
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for f in filenames:
            total += os.path.getsize(os.path.join(dirpath, f))
    return total / (1024 * 1024)


# ── Restore ────────────────────────────────────────────────────────────────────

def _validate_database(path: str) -> bool:
    """Reject partial copies before they can replace the active Chroma store."""
    sqlite_path = os.path.join(path, "chroma.sqlite3")
    if not os.path.isfile(sqlite_path):
        return False
    try:
        manifest_path = os.path.join(path, _MANIFEST)
        if os.path.isfile(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as stream:
                expected = json.load(stream)["files"]
            if set(expected) != set(_file_state(path)) - {_MANIFEST}:
                return False
            for relative, expected_hash in expected.items():
                digest = hashlib.sha256()
                with open(os.path.join(path, relative), "rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                if digest.hexdigest() != expected_hash:
                    return False
        uri = "file:" + sqlite_path.replace("\\", "/") + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False
            connection.execute("SELECT 1 FROM collections LIMIT 1").fetchall()
        probe = subprocess.run([sys.executable, "-c", _CHROMA_PROBE, path],
                               capture_output=True, timeout=45)
        if probe.returncode:
            return False
        return True
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        return False


_CHROMA_PROBE = """
import chromadb, sys, json, pathlib
from chromadb.config import Settings
client = chromadb.PersistentClient(path=sys.argv[1], settings=Settings(anonymized_telemetry=False))
collections = {c.name: c for c in client.list_collections()}
versions = pathlib.Path(sys.argv[1]) / "document_versions.json"
if versions.exists():
    if not {"knowledge", "corrections", "conversations"} <= collections.keys():
        raise ValueError("Missing Gnosis collection")
    store = collections["knowledge"]
    for source, record in json.loads(versions.read_text(encoding="utf-8")).items():
        generation = record["generation"]
        for start in range(0, record["count"], 500):
            ids = [f"doc-{generation}-{i}" for i in range(start, min(record["count"], start+500))]
            rows = store.get(ids=ids, include=["metadatas"])
            if set(ids) != set(rows["ids"]) or any(m["source"] != source or m["generation"] != generation for m in rows["metadatas"]):
                raise ValueError("Incomplete document version")
for collection in collections.values():
    count = collection.count()
    if count:
        row = collection.get(limit=1, include=['embeddings'])
        vector = row['embeddings'][0]
        match = collection.query(query_embeddings=[vector], n_results=1)
        if not match['ids'][0]:
            raise ValueError("Index query failed")
"""

def restore_backup(index: int = 1):
    backups = _list_backups()
    if not backups:
        console.print("[red]ERR[/red] No backups found.")
        return

    if index < 1 or index > len(backups):
        console.print(f"[red]ERR[/red] Invalid backup number. Use 1-{len(backups)}.")
        return

    backup_path = backups[index - 1]

    staging = DB_PATH + ".restore-" + uuid.uuid4().hex
    safety = DB_PATH + "_before_restore_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    try:
        shutil.copytree(backup_path, staging)
        if not _validate_database(staging):
            console.print("[red]ERR[/red] Backup validation failed; active database was preserved.")
            return False
        manifest_path = os.path.join(staging, _MANIFEST)
        if os.path.exists(manifest_path):
            os.remove(manifest_path)
        had_active = os.path.exists(DB_PATH)
        if had_active:
            try:
                os.replace(DB_PATH, safety)
            except PermissionError:
                console.print("[red]ERR[/red] Active database locked. Close the backend and retry.")
                return False
        try:
            os.replace(staging, DB_PATH)
        except Exception:
            if had_active:
                os.replace(safety, DB_PATH)
            raise
    finally:
        if os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)
    if had_active:
        console.print(f"[dim]Current DB saved to {safety}[/dim]")
    console.print(f"[green]OK[/green] Restored from: {os.path.basename(backup_path)}")
    return True


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backup"

    if cmd == "backup" or cmd == "":
        create_backup()

    elif cmd == "list":
        list_backups()

    elif cmd == "restore":
        index = int(sys.argv[2]) if len(sys.argv) > 2 else 1
        if not restore_backup(index):
            sys.exit(1)

    else:
        console.print(
            "[yellow]Usage:[/yellow]\n"
            "  python backup.py            create a backup\n"
            "  python backup.py list       list all backups\n"
            "  python backup.py restore    restore latest\n"
            "  python backup.py restore 2  restore backup #2"
        )


if __name__ == "__main__":
    main()

"""
Backup and restore your AI's ChromaDB database.

Usage:
  python backup.py            <- create a backup now
  python backup.py list       <- list all backups
  python backup.py restore    <- restore the latest backup
  python backup.py restore 2  <- restore a specific backup by number
"""

import sys
import re
import argparse
from agent.chroma_runtime import require_ready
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
    require_ready(DB_PATH)
    started = time.monotonic()
    if not os.path.exists(DB_PATH):
        console.print("[red]ERR[/red] No database found at data/chroma_db/")
        return False

    os.makedirs(BACKUP_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_path = os.path.join(BACKUP_DIR, f"backup_{timestamp}")

    _check_space(DB_PATH, BACKUP_DIR)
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
        probe = subprocess.run([sys.executable, "-m", "agent.restore_probe", os.path.abspath(path)],
                               capture_output=True, timeout=45, cwd=os.path.dirname(os.path.abspath(__file__)))
        if probe.returncode:
            return False
        return True
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        return False


def _check_space(source, destination):
    required = sum(size for size, _ in _file_state(source).values())
    if shutil.disk_usage(destination).free < required:
        raise OSError("Insufficient space for database copy")


def _journal():
    return DB_PATH + ".restore-pending"


def _begin_switch(token, had_active):
    # Exclusive creation also prevents two restores from starting a switch.
    stream = open(_journal(), "x", encoding="ascii")
    try:
        with stream:
            json.dump({"token": token, "had_active": had_active}, stream)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        os.remove(_journal())
        raise


def recover():
    """Offline only. An unfinished switch always prefers the previous database."""
    if not os.path.exists(_journal()):
        console.print("No pending restore.")
        return True
    with open(_journal(), encoding="ascii") as stream:
        state = json.load(stream)
    token, previous = state["token"], state["had_active"]
    if not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[a-f0-9]{32}", token) or type(previous) is not bool:
        raise ValueError("Invalid restore journal. Preserve all copies for manual review.")
    safety = DB_PATH + "_before_restore_" + token
    if previous and os.path.exists(safety):
        _rollback(safety, True)
    elif not previous and not os.path.exists(DB_PATH):
        staging = DB_PATH + ".restore-" + token
        if not _validate_database(staging):
            raise RuntimeError("No previous database or valid staged copy. Preserve the journal.")
        os.replace(staging, DB_PATH)
        if not _validate_database(DB_PATH):
            raise RuntimeError("Recovered database failed final verification.")
    elif not _validate_database(DB_PATH):
        raise RuntimeError("No verified active database. Keep backend stopped and inspect copies.")
    os.remove(_journal())
    return True


def _rollback(safety, had_active):
    if os.path.exists(DB_PATH):
        failed = DB_PATH + ".failed-" + uuid.uuid4().hex
        os.replace(DB_PATH, failed)
        console.print(f"Rejected database retained at {failed}")
    if had_active:
        os.replace(safety, DB_PATH)
        if not _validate_database(DB_PATH):
            raise RuntimeError("Previous database reinstated but unreadable. Keep backend stopped.")
        console.print("Previous database reopened and verified.")


def restore_backup(index: int = 1):
    require_ready(DB_PATH)
    backups = _list_backups()
    if not backups:
        console.print("[red]ERR[/red] No backups found.")
        return

    if index < 1 or index > len(backups):
        console.print(f"[red]ERR[/red] Invalid backup number. Use 1-{len(backups)}.")
        return

    backup_path = backups[index - 1]

    _check_space(backup_path, os.path.dirname(os.path.abspath(DB_PATH)))
    token = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex
    staging = DB_PATH + ".restore-" + token
    safety = DB_PATH + "_before_restore_" + token
    try:
        shutil.copytree(backup_path, staging)
        if not _validate_database(staging):
            console.print("[red]ERR[/red] Backup validation failed. Active database preserved.")
            return False
        manifest_path = os.path.join(staging, _MANIFEST)
        if os.path.exists(manifest_path):
            os.remove(manifest_path)
        had_active = os.path.exists(DB_PATH)
        _begin_switch(token, had_active)
        if had_active:
            try:
                os.replace(DB_PATH, safety)
            except OSError as exc:
                os.remove(_journal())
                if isinstance(exc, PermissionError):
                    console.print("[red]ERR[/red] Active database locked. Close the backend and retry.")
                    return False
                raise
        try:
            os.replace(staging, DB_PATH)
            valid = _validate_database(DB_PATH)
        except Exception:
            _rollback(safety, had_active)
            os.remove(_journal())
            raise
        if not valid:
            _rollback(safety, had_active)
            os.remove(_journal())
            console.print("[red]ERR[/red] Final database verification failed.")
            return False
        os.remove(_journal())
    finally:
        if os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)
    if had_active:
        console.print(f"[dim]Current DB saved to {safety}[/dim]")
    console.print(f"[green]OK[/green] Restored from: {os.path.basename(backup_path)}")
    return True


# ── Main ───────────────────────────────────────────────────────────────────────

def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline Chroma maintenance")
    commands = parser.add_subparsers(dest="command")
    for name in ("backup", "list", "recover"):
        commands.add_parser(name)
    commands.add_parser("restore").add_argument("index", type=int, nargs="?", default=1)
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            list_backups()
            return 0
        if args.command == "restore":
            console.print("Warning: restoring can bring back forgotten facts and conversations.")
            ok = restore_backup(args.index)
        elif args.command == "recover":
            ok = recover()
        else:
            ok = create_backup()
        return 0 if ok else 1
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, shutil.Error) as exc:
        console.print(f"Maintenance failed ({type(exc).__name__}): {exc}", markup=False)
        return 1


if __name__ == "__main__":
    sys.exit(main())

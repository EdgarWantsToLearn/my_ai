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
from datetime import datetime
from rich.console import Console
from rich.table import Table

console = Console(highlight=False)

DB_PATH     = "data/chroma_db"
BACKUP_DIR  = "data/backups"
MAX_BACKUPS = 5


# ── Backup ─────────────────────────────────────────────────────────────────────

def create_backup():
    if not os.path.exists(DB_PATH):
        console.print("[red]ERR[/red] No database found at data/chroma_db/")
        return

    os.makedirs(BACKUP_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_path = os.path.join(BACKUP_DIR, f"backup_{timestamp}")

    shutil.copytree(DB_PATH, backup_path)
    console.print(f"[green]OK[/green] Backup created: {backup_path}")

    _cleanup_old_backups()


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
        if d.startswith("backup_")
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

def restore_backup(index: int = 1):
    backups = _list_backups()
    if not backups:
        console.print("[red]ERR[/red] No backups found.")
        return

    if index < 1 or index > len(backups):
        console.print(f"[red]ERR[/red] Invalid backup number. Use 1-{len(backups)}.")
        return

    backup_path = backups[index - 1]

    # Safety: archive current DB before overwriting
    if os.path.exists(DB_PATH):
        safety = DB_PATH + "_before_restore"
        if os.path.exists(safety):
            shutil.rmtree(safety)
        shutil.copytree(DB_PATH, safety)
        console.print(f"[dim]Current DB saved to {safety}[/dim]")
        shutil.rmtree(DB_PATH)

    shutil.copytree(backup_path, DB_PATH)
    console.print(f"[green]OK[/green] Restored from: {os.path.basename(backup_path)}")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backup"

    if cmd == "backup" or cmd == "":
        create_backup()

    elif cmd == "list":
        list_backups()

    elif cmd == "restore":
        index = int(sys.argv[2]) if len(sys.argv) > 2 else 1
        restore_backup(index)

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

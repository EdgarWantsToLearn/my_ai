"""
clear_memory.py – Wipe poisoned RAG memory from ChromaDB.

Usage:
    python clear_memory.py              # wipe conversations only (safe default)
    python clear_memory.py --all        # also wipe knowledge summaries and corrections
    python clear_memory.py --nuclear    # delete the entire data/chroma_db folder

The bad exchanges that make the AI copy its own JSON-leak mistakes live in
the 'conversations' collection.  Summaries of those exchanges may also have
leaked into 'knowledge' (source='summary'), so --all cleans those too.
"""

import argparse
import os
import shutil
import sys

CHROMA_DIR = os.path.join(os.path.dirname(__file__), "data", "chroma_db")


def get_client():
    try:
        import chromadb
    except ImportError:
        print("ERROR: chromadb is not installed. Run: pip install chromadb")
        sys.exit(1)
    from agent.chroma_runtime import prepare_chroma, require_ready
    require_ready(CHROMA_DIR)
    prepare_chroma()
    return chromadb.PersistentClient(path=CHROMA_DIR)


def _clear(client, name, where=None, *, preview=False):
    col = client.get_or_create_collection(name)
    total = 0
    while ids := col.get(where=where, include=[], limit=500, offset=total if preview else 0)["ids"]:
        if not preview:
            col.delete(ids=ids)
            if col.get(ids=ids, include=[])["ids"]:
                raise RuntimeError(f"Incomplete cleanup of {name}")
        total += len(ids)
    print(f"  {name} — {total} {'matched' if preview else 'deleted'}")
    return total


def clear_conversations(client, *, preview=False):
    return _clear(client, "conversations", preview=preview)


def clear_summaries(client, *, preview=False):
    return _clear(client, "knowledge", {"source": {"$in": ["summary", "user_validated"]}}, preview=preview)


def clear_corrections(client, *, preview=False):
    return _clear(client, "corrections", preview=preview)


def print_stats(client, label="Current memory"):
    convs  = client.get_or_create_collection("conversations").count()
    know   = client.get_or_create_collection("knowledge").count()
    corr   = client.get_or_create_collection("corrections").count()
    print(f"\n{label}:")
    print(f"  conversations : {convs}")
    print(f"  knowledge     : {know}")
    print(f"  corrections   : {corr}")


def main():
    from agent.chroma_runtime import require_ready
    require_ready(CHROMA_DIR)
    parser = argparse.ArgumentParser(description="Clear ChromaDB RAG memory.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--all",
        action="store_true",
        help="Also wipe knowledge summaries and corrections (deeper clean).",
    )
    group.add_argument(
        "--nuclear",
        action="store_true",
        help="Delete the entire data/chroma_db folder and start from scratch.",
    )
    parser.add_argument("--preview", action="store_true", help="Count matches without deleting records.")
    args = parser.parse_args()
    if args.preview and args.nuclear:
        parser.error("--preview cannot be combined with --nuclear")

    if args.nuclear:
        if not os.path.exists(CHROMA_DIR):
            print(f"Nothing to delete — '{CHROMA_DIR}' does not exist.")
            return
        shutil.rmtree(CHROMA_DIR)
        print(f"Deleted '{CHROMA_DIR}' entirely. Fresh start on next run. OK")
        return

    if not os.path.exists(CHROMA_DIR):
        print(f"ChromaDB folder not found at '{CHROMA_DIR}'. Nothing to clear.")
        return

    client = get_client()
    print_stats(client, "Before")

    print("\nClearing:")
    clear_conversations(client, preview=args.preview)
    if args.all:
        clear_summaries(client, preview=args.preview)
        clear_corrections(client, preview=args.preview)

    print_stats(client, "After")
    print("\nDone. Restart the backend server so the in-memory cache is flushed.")


if __name__ == "__main__":
    main()

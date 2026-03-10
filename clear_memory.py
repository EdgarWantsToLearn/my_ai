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
    return chromadb.PersistentClient(path=CHROMA_DIR)


def clear_conversations(client):
    col = client.get_or_create_collection("conversations")
    count = col.count()
    if count == 0:
        print("  conversations — already empty, nothing to do.")
        return
    ids = col.get()["ids"]
    col.delete(ids=ids)
    print(f"  conversations — deleted {count} exchange(s). OK")


def clear_summaries(client):
    """Delete only knowledge chunks that were auto-generated from conversations."""
    col = client.get_or_create_collection("knowledge")
    result = col.get(where={"source": {"$in": ["summary", "user_validated"]}})
    ids = result["ids"]
    if not ids:
        print("  knowledge    — no summaries/feedback found, nothing to do.")
        return
    col.delete(ids=ids)
    print(f"  knowledge    — deleted {len(ids)} summary/feedback chunk(s). OK")


def clear_corrections(client):
    col = client.get_or_create_collection("corrections")
    count = col.count()
    if count == 0:
        print("  corrections  — already empty, nothing to do.")
        return
    ids = col.get()["ids"]
    col.delete(ids=ids)
    print(f"  corrections  — deleted {count} correction(s). OK")


def print_stats(client, label="Current memory"):
    convs  = client.get_or_create_collection("conversations").count()
    know   = client.get_or_create_collection("knowledge").count()
    corr   = client.get_or_create_collection("corrections").count()
    print(f"\n{label}:")
    print(f"  conversations : {convs}")
    print(f"  knowledge     : {know}")
    print(f"  corrections   : {corr}")


def main():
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
    args = parser.parse_args()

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
    clear_conversations(client)
    if args.all:
        clear_summaries(client)
        clear_corrections(client)

    print_stats(client, "After")
    print("\nDone. Restart the backend server so the in-memory cache is flushed.")


if __name__ == "__main__":
    main()

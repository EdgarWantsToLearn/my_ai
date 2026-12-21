"""Offline Chroma maintenance. Preview by default, delete only with --apply."""
import argparse
import os
import shutil
import tempfile
import sys

CHROMA_DIR = os.path.join(os.path.dirname(__file__), "data", "chroma_db")


def get_client(path):
    try:
        import chromadb
    except ImportError:
        print("ERROR: chromadb is not installed. Run: pip install chromadb")
        sys.exit(1)
    from agent.chroma_runtime import prepare_chroma, require_ready
    require_ready(path)
    prepare_chroma()
    return chromadb.PersistentClient(path=path)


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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Preview only (default).")
    mode.add_argument("--apply", action="store_true", help="Apply the selected deletion offline.")
    args = parser.parse_args()
    if not os.path.isdir(CHROMA_DIR):
        print("No database to clear.")
        return
    if args.nuclear:
        if args.apply:
            shutil.rmtree(CHROMA_DIR)
            print("Database removed.")
        else:
            sizes = [os.path.getsize(os.path.join(root, f))
                     for root, _, files in os.walk(CHROMA_DIR) for f in files]
            print(f"Preview entire database: {len(sizes)} files, {sum(sizes)} bytes")
        return
    with tempfile.TemporaryDirectory() as temp:
        path = CHROMA_DIR if args.apply else shutil.copytree(CHROMA_DIR, os.path.join(temp, "db"))
        client = get_client(path)
        try:
            clear_conversations(client, preview=not args.apply)
            if args.all:
                clear_summaries(client, preview=not args.apply)
                clear_corrections(client, preview=not args.apply)
        finally:
            client.close()


if __name__ == "__main__":
    main()

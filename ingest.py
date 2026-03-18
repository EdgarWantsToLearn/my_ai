"""
Feed documents into your AI's long-term knowledge base.

Usage:
  python ingest.py data/knowledge/file.txt       <- single text file
  python ingest.py data/knowledge/file.pdf       <- single PDF
  python ingest.py data/knowledge/file.py        <- Python source file
  python ingest.py data/knowledge/file.md        <- Markdown file
  python ingest.py data/knowledge/file.json      <- JSON file
  python ingest.py data/knowledge/file.csv       <- CSV file
  python ingest.py data/knowledge/file.html      <- HTML file
  python ingest.py https://example.com/page      <- web page URL
  python ingest.py data/knowledge/               <- entire folder (all supported formats)
"""

import sys
import os
import re
import csv
import requests
from concurrent.futures import ThreadPoolExecutor
from pypdf import PdfReader
from bs4 import BeautifulSoup
from agent.memory import Memory
from rich.console import Console

try:
    from llama_index.core.node_parser import SentenceSplitter
    from llama_index.core.schema import Document as _LIDocument
    _LI_SPLITTER_AVAILABLE = True
except ImportError:
    _LI_SPLITTER_AVAILABLE = False

try:
    from llama_index.core import SimpleDirectoryReader
    _LI_READER_AVAILABLE = True
except ImportError:
    _LI_READER_AVAILABLE = False

_SUPPORTED_EXTS = (".txt", ".pdf", ".py", ".md", ".json", ".csv", ".html")

console = Console(highlight=False)


# ── Readers ────────────────────────────────────────────────────────────────────

def read_txt(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def read_pdf(path: str) -> str:
    reader = PdfReader(path)
    pages = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            pages.append(text.strip())
    return "\n\n".join(pages)


def read_py(path: str) -> str:
    return read_txt(path)


def read_md(path: str) -> str:
    return read_txt(path)


def read_json(path: str) -> str:
    return read_txt(path)


def read_csv(path: str) -> str:
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = [row for row in csv.reader(f) if row]

    if not reader:
        return ""

    first_row = [cell.strip() for cell in reader[0]]
    looks_like_header = len(reader) >= 2 and (
        all(cell == cell.lower() for cell in first_row)
        or all(cell == cell.title() for cell in first_row)
    )

    if looks_like_header:
        headers = first_row
        for raw_row in reader[1:]:
            row = [cell.strip() for cell in raw_row]
            padded = row + [""] * max(0, len(headers) - len(row))
            rows.append(" | ".join(f"{header}: {value}" for header, value in zip(headers, padded)))
    else:
        for raw_row in reader:
            row = [cell.strip() for cell in raw_row]
            rows.append(" | ".join(f"col{index}: {value}" for index, value in enumerate(row, 1)))
    return "\n".join(rows)


def read_html(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def read_url(url: str) -> tuple[str, str]:
    """Fetch a web page and return (clean_text, page_title)."""
    headers = {"User-Agent": "Mozilla/5.0"}
    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    # Get page title for source label
    title = soup.title.string.strip() if soup.title else url

    # Remove noise: scripts, styles, nav, footer
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()

    # Extract clean text
    text = soup.get_text(separator="\n")
    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    return text, title


def _read_supported_file(path: str) -> tuple[str, str]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return path, read_pdf(path)
    if ext in (".txt", ".py", ".md", ".json"):
        return path, read_txt(path)
    if ext == ".csv":
        return path, read_csv(path)
    if ext == ".html":
        return path, read_html(path)
    raise ValueError(f"Unsupported format: {path}")


def _read_supported_files_parallel(paths: list[str]) -> list[tuple[str, str]]:
    if not paths:
        return []
    if len(paths) == 1:
        return [_read_supported_file(paths[0])]
    max_workers = min(8, len(paths))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        return list(executor.map(_read_supported_file, paths))


# ── Chunking ───────────────────────────────────────────────────────────────────

def _chunk_text(text: str) -> list[str]:
    """
    Split text into chunks using LlamaIndex SentenceSplitter when available
    (sentence-aware, ~512-token chunks with 64-token overlap), otherwise fall
    back to the word-based splitter (500-word chunks, 100-word overlap).
    """
    if _LI_SPLITTER_AVAILABLE:
        splitter = SentenceSplitter(chunk_size=512, chunk_overlap=64)
        nodes = splitter.get_nodes_from_documents([_LIDocument(text=text)])
        chunks = [n.get_content() for n in nodes]
        return chunks if chunks else [text]
    # Fallback: word-based splitter matching memory._split_text defaults
    words = text.split()
    chunk_size, overlap = 500, 100
    result, i = [], 0
    while i < len(words):
        result.append(" ".join(words[i : i + chunk_size]))
        i += chunk_size - overlap
    return result if result else [text]


# ── Chunk-level deduplication (vector similarity) ──────────────────────────────

def _ingest_chunks(chunks: list[str], source: str, memory: Memory) -> tuple[int, int]:
    """
    Store each chunk only if no semantically near-identical chunk already exists
    in the knowledge collection (cosine similarity < 95%).

    Near-duplicate found  → update the existing chunk's timestamp and skip insertion.
    No near-duplicate     → insert as a new chunk.

    This approach handles minor edits (comment changes, whitespace tweaks) without
    duplicating content, unlike MD5 which would treat any edit as a new chunk.

    Returns (added, skipped) counts.
    """
    if not chunks:
        return 0, 0

    if hasattr(memory, "find_similar_chunks"):
        existing_ids = memory.find_similar_chunks(chunks)
    else:
        existing_ids = [memory.find_similar_chunk(chunk) for chunk in chunks]

    added = skipped = 0
    new_chunks: list[str] = []
    new_indices: list[int] = []
    duplicate_ids: list[str] = []

    for i, (chunk, existing_id) in enumerate(zip(chunks, existing_ids)):
        if existing_id is not None:
            duplicate_ids.append(existing_id)
            skipped += 1
        else:
            new_chunks.append(chunk)
            new_indices.append(i)
            added += 1

    if duplicate_ids:
        if hasattr(memory, "update_chunk_timestamps"):
            memory.update_chunk_timestamps(duplicate_ids)
        else:
            for chunk_id in dict.fromkeys(duplicate_ids):
                memory.update_chunk_timestamp(chunk_id)

    if new_chunks:
        if hasattr(memory, "add_chunks"):
            memory.add_chunks(new_chunks, source=source, chunk_indices=new_indices)
        else:
            for chunk, chunk_index in zip(new_chunks, new_indices):
                memory.add_chunk(chunk, source=source, chunk_index=chunk_index)
    return added, skipped


def _iter_supported_files(folder: str, recursive: bool = False) -> list[str]:
    if recursive:
        found: list[str] = []
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(root, name)
                if os.path.splitext(name)[1].lower() in _SUPPORTED_EXTS:
                    found.append(path)
        return found
    return sorted(
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.splitext(name)[1].lower() in _SUPPORTED_EXTS
        and os.path.isfile(os.path.join(folder, name))
    )


def _report(label: str, added: int, skipped: int):
    """Print a consistent status line after ingestion."""
    total = added + skipped
    if added == 0:
        console.print(f"[yellow]DUP[/yellow]  {label} (all {total} chunks already known)")
    elif skipped > 0:
        console.print(f"[green]OK[/green]   {label} — {added} new, {skipped} unchanged chunks")
    else:
        console.print(f"[green]OK[/green]   {label} — {added} chunks stored")


# ── Ingest functions ───────────────────────────────────────────────────────────

def ingest_file(path: str, memory: Memory):
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)

    try:
        if ext == ".pdf":
            text = read_pdf(path)
        elif ext in (".txt", ".py", ".md", ".json"):
            text = read_txt(path)
        elif ext == ".csv":
            text = read_csv(path)
        elif ext == ".html":
            text = read_html(path)
        else:
            console.print(f"[yellow]SKIP[/yellow] {name} (unsupported format)")
            return

        if not text.strip():
            console.print(f"[yellow]SKIP[/yellow] {name} (empty content)")
            return

        chunks = _chunk_text(text)
        added, skipped = _ingest_chunks(chunks, source=name, memory=memory)
        _report(name, added, skipped)
        return True

    except Exception as e:
        console.print(f"[red]ERR[/red]  {name}: {e}")
        return False


def ingest_url(url: str, memory: Memory):
    try:
        text, title = read_url(url)

        if not text.strip():
            console.print(f"[yellow]SKIP[/yellow] {url} (empty content)")
            return

        chunks = _chunk_text(text)
        added, skipped = _ingest_chunks(chunks, source=title, memory=memory)
        _report(title, added, skipped)
        return True

    except requests.exceptions.ConnectionError:
        console.print(f"[red]ERR[/red]  Cannot connect to {url}")
        return False
    except requests.exceptions.HTTPError as e:
        console.print(f"[red]ERR[/red]  HTTP error {e}")
        return False
    except Exception as e:
        console.print(f"[red]ERR[/red]  {url}: {e}")
        return False


# ── Folder ingestion via LlamaIndex SimpleDirectoryReader ─────────────────────

def _ingest_folder_with_reader(folder: str, memory: Memory):
    """
    Ingest a folder using the local readers + SentenceSplitter.
    Files are read in parallel, then chunked and ingested source-by-source.
    """
    from collections import defaultdict

    all_files = _iter_supported_files(folder, recursive=True)
    if not all_files:
        console.print(f"[yellow]No supported files found in {folder}[/yellow]")
        return 0

    docs = []
    for path, text in _read_supported_files_parallel(all_files):
        if not text.strip():
            continue
        docs.append(
            _LIDocument(
                text=text,
                extra_info={
                    "file_path": path,
                    "file_name": os.path.relpath(path, folder),
                },
            )
        )

    if docs:
        splitter = SentenceSplitter(chunk_size=512, chunk_overlap=64)
        nodes = splitter.get_nodes_from_documents(docs)
        by_source: dict[str, list[str]] = defaultdict(list)
        for node in nodes:
            src = node.metadata.get("file_path") or node.metadata.get("file_name") or "unknown"
            src = os.path.relpath(src, folder) if os.path.isabs(src) else src
            by_source[src].append(node.get_content())
        for src, chunks in by_source.items():
            added, skipped = _ingest_chunks(chunks, source=src, memory=memory)
            _report(src, added, skipped)
    return 0


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        console.print(
            "[yellow]Usage:[/yellow]\n"
            "  python ingest.py file.txt / .pdf / .py / .md / .json / .csv / .html\n"
            "  python ingest.py https://example.com\n"
            "  python ingest.py data/knowledge/"
        )
        sys.exit(1)

    target = sys.argv[1]
    memory = Memory()
    failures = 0

    # URL
    if target.startswith("http://") or target.startswith("https://"):
        if not ingest_url(target, memory):
            failures += 1

    # Folder
    elif os.path.isdir(target):
        if _LI_READER_AVAILABLE:
            failures += _ingest_folder_with_reader(target, memory)
        else:
            files = _iter_supported_files(target, recursive=True)
            if not files:
                console.print(f"[yellow]No supported files found in {target}[/yellow]")
                return
            for path in sorted(files):
                if not ingest_file(path, memory):
                    failures += 1

    # Single file
    elif os.path.isfile(target):
        if not ingest_file(target, memory):
            failures += 1

    else:
        console.print(f"[red]Not found:[/red] {target}")
        sys.exit(1)

    stats = memory.stats()
    console.print(
        f"\n[dim]Memory: {stats['conversations']} conversations | "
        f"{stats['knowledge_chunks']} knowledge chunks | "
        f"{stats['corrections']} corrections[/dim]"
    )
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()

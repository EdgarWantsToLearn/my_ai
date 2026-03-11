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
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(" | ".join(f"{k}: {v}" for k, v in row.items()))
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
    added = skipped = 0
    for i, chunk in enumerate(chunks):
        existing_id = memory.find_similar_chunk(chunk)
        if existing_id is not None:
            memory.update_chunk_timestamp(existing_id)
            skipped += 1
        else:
            memory.add_chunk(chunk, source=source, chunk_index=i)
            added += 1
    return added, skipped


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

    except Exception as e:
        console.print(f"[red]ERR[/red]  {name}: {e}")


def ingest_url(url: str, memory: Memory):
    try:
        text, title = read_url(url)

        if not text.strip():
            console.print(f"[yellow]SKIP[/yellow] {url} (empty content)")
            return

        chunks = _chunk_text(text)
        added, skipped = _ingest_chunks(chunks, source=title, memory=memory)
        _report(title, added, skipped)

    except requests.exceptions.ConnectionError:
        console.print(f"[red]ERR[/red]  Cannot connect to {url}")
    except requests.exceptions.HTTPError as e:
        console.print(f"[red]ERR[/red]  HTTP error {e}")
    except Exception as e:
        console.print(f"[red]ERR[/red]  {url}: {e}")


# ── Folder ingestion via LlamaIndex SimpleDirectoryReader ─────────────────────

def _ingest_folder_with_reader(folder: str, memory: Memory):
    """
    Ingest a folder using LlamaIndex SimpleDirectoryReader + SentenceSplitter.
    CSV files are handled separately with the custom dict-style reader so that
    row-level key:value formatting is preserved for semantic search.
    """
    from collections import defaultdict

    li_exts = [".txt", ".pdf", ".py", ".md", ".json", ".html"]
    csv_files = sorted(
        os.path.join(folder, f)
        for f in os.listdir(folder)
        if os.path.splitext(f)[1].lower() == ".csv"
    )

    # Load all non-CSV files through SimpleDirectoryReader
    try:
        reader = SimpleDirectoryReader(
            input_dir=folder,
            required_exts=li_exts,
            recursive=False,
        )
        docs = reader.load_data()
    except ValueError:
        docs = []  # no files matching extensions found

    if docs:
        splitter = SentenceSplitter(chunk_size=512, chunk_overlap=64)
        nodes = splitter.get_nodes_from_documents(docs)
        by_source: dict[str, list[str]] = defaultdict(list)
        for node in nodes:
            src = node.metadata.get("file_name", "unknown")
            by_source[src].append(node.get_content())
        for src, chunks in by_source.items():
            added, skipped = _ingest_chunks(chunks, source=src, memory=memory)
            _report(src, added, skipped)

    # Process CSV files with the custom reader
    for csv_path in csv_files:
        ingest_file(csv_path, memory)

    if not docs and not csv_files:
        console.print(f"[yellow]No supported files found in {folder}[/yellow]")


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

    # URL
    if target.startswith("http://") or target.startswith("https://"):
        ingest_url(target, memory)

    # Folder
    elif os.path.isdir(target):
        if _LI_READER_AVAILABLE:
            _ingest_folder_with_reader(target, memory)
        else:
            files = [
                os.path.join(target, f)
                for f in os.listdir(target)
                if os.path.splitext(f)[1].lower() in _SUPPORTED_EXTS
            ]
            if not files:
                console.print(f"[yellow]No supported files found in {target}[/yellow]")
                return
            for path in sorted(files):
                ingest_file(path, memory)

    # Single file
    elif os.path.isfile(target):
        ingest_file(target, memory)

    else:
        console.print(f"[red]Not found:[/red] {target}")
        sys.exit(1)

    stats = memory.stats()
    console.print(
        f"\n[dim]Memory: {stats['conversations']} conversations | "
        f"{stats['knowledge_chunks']} knowledge chunks | "
        f"{stats['corrections']} corrections[/dim]"
    )


if __name__ == "__main__":
    main()

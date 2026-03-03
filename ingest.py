"""
Feed documents into your AI's long-term knowledge base.

Usage:
  python ingest.py data/knowledge/file.txt       <- single text file
  python ingest.py data/knowledge/file.pdf       <- single PDF
  python ingest.py https://example.com/page      <- web page URL
  python ingest.py data/knowledge/               <- entire folder (.txt + .pdf)
"""

import sys
import os
import re
import requests
from pypdf import PdfReader
from bs4 import BeautifulSoup
from agent.memory import Memory
from rich.console import Console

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
        elif ext == ".txt":
            text = read_txt(path)
        else:
            console.print(f"[yellow]SKIP[/yellow] {name} (unsupported format, use .txt or .pdf)")
            return

        if not text.strip():
            console.print(f"[yellow]SKIP[/yellow] {name} (empty content)")
            return

        chunks = memory.chunk_text(text)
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

        chunks = memory.chunk_text(text)
        added, skipped = _ingest_chunks(chunks, source=title, memory=memory)
        _report(title, added, skipped)

    except requests.exceptions.ConnectionError:
        console.print(f"[red]ERR[/red]  Cannot connect to {url}")
    except requests.exceptions.HTTPError as e:
        console.print(f"[red]ERR[/red]  HTTP error {e}")
    except Exception as e:
        console.print(f"[red]ERR[/red]  {url}: {e}")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        console.print(
            "[yellow]Usage:[/yellow]\n"
            "  python ingest.py file.txt\n"
            "  python ingest.py file.pdf\n"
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
        files = [
            os.path.join(target, f)
            for f in os.listdir(target)
            if f.endswith(".txt") or f.endswith(".pdf")
        ]
        if not files:
            console.print(f"[yellow]No .txt or .pdf files found in {target}[/yellow]")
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

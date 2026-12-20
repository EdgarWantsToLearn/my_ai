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
import json
import hashlib
import itertools
import requests
from datetime import datetime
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
# Keep JSON import batches small so Chroma similarity queries stay bounded even
# on very large datasets.
_JSON_INGEST_BATCH_SIZE = 1
_JSON_FAST_INGEST_THRESHOLD = 1000
# Large JSON datasets are written in smaller chunk batches so embedding writes
# stay under the Ollama/Chroma request limits.
_JSON_WRITE_BATCH_SIZE = 1
_JSON_CHECKPOINT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "ingest_state")
_JSON_WRITE_RETRIES = 2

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


def _json_ingest_payloads(path: str) -> list[str]:
    """
    Return ingest-friendly JSON payloads.

    Top-level arrays are split into one record per item so large datasets can be
    chunked and deduplicated incrementally instead of being treated as one huge
    blob.
    """
    try:
        # PowerShell-generated JSON files may include a UTF-8 BOM. Use
        # utf-8-sig so those files parse as normal JSON instead of falling back
        # to a single giant text payload.
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        return [read_txt(path)]

    if isinstance(data, list):
        payloads = [json.dumps(item, indent=2, ensure_ascii=False) for item in data]
    else:
        payloads = [json.dumps(data, indent=2, ensure_ascii=False)]
    return [payload for payload in payloads if payload.strip()]


def _iter_json_ingest_payloads(path: str):
    """Stream top-level array records without loading the complete dataset."""
    with open(path, "r", encoding="utf-8-sig") as stream:
        buffer = stream.read(65536)
        first = buffer.lstrip()
        if not first.startswith("["):
            yield from _json_ingest_payloads(path)
            return
        position = len(buffer) - len(first) + 1
        decoder = json.JSONDecoder()
        while True:
            while True:
                if position >= len(buffer):
                    more = stream.read(65536)
                    if not more:
                        raise ValueError("Unclosed JSON array")
                    buffer = buffer[position:] + more
                    position = 0
                if buffer[position].isspace() or buffer[position] == ",":
                    position += 1
                    continue
                break
            if buffer[position] == "]":
                return
            while True:
                try:
                    item, end = decoder.raw_decode(buffer, position)
                    break
                except json.JSONDecodeError:
                    more = stream.read(65536)
                    if not more:
                        raise
                    buffer = buffer[position:] + more
                    position = 0
            yield json.dumps(item, indent=2, ensure_ascii=False)
            position = end
            if position > 65536:
                buffer = buffer[position:]
                position = 0


def _json_checkpoint_path(path: str) -> str:
    digest = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()
    return os.path.join(_JSON_CHECKPOINT_DIR, f"{digest}.json")


def _load_json_checkpoint(path: str) -> tuple[int, int]:
    checkpoint_path = _json_checkpoint_path(path)
    try:
        with open(checkpoint_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        stat = os.stat(path)
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError, TypeError):
        return 0, 0

    if data.get("source_path") != os.path.abspath(path):
        return 0, 0
    if data.get("source_size") != stat.st_size or data.get("source_mtime_ns") != stat.st_mtime_ns:
        return 0, 0
    return max(0, int(data.get("payload_index", 0))), max(0, int(data.get("chunk_offset", 0)))


def _save_json_checkpoint(path: str, payload_index: int, chunk_offset: int):
    os.makedirs(_JSON_CHECKPOINT_DIR, exist_ok=True)
    checkpoint_path = _json_checkpoint_path(path)
    tmp_path = checkpoint_path + ".tmp"
    stat = os.stat(path)
    data = {
        "source_path": os.path.abspath(path),
        "source_size": stat.st_size,
        "source_mtime_ns": stat.st_mtime_ns,
        "payload_index": max(0, int(payload_index)),
        "chunk_offset": max(0, int(chunk_offset)),
        "updated_at": datetime.now().isoformat(),
    }
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, checkpoint_path)


def _clear_json_checkpoint(path: str):
    checkpoint_path = _json_checkpoint_path(path)
    try:
        os.remove(checkpoint_path)
    except FileNotFoundError:
        pass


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
    if ext == ".json":
        return path, "\n\n".join(_json_ingest_payloads(path))
    if ext in (".txt", ".py", ".md"):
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

def _ingest_chunks(chunks: list[str], source: str, memory: Memory, start_index: int = 0) -> tuple[int, int]:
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

    if isinstance(memory, Memory) and hasattr(memory, "documents"):
        if start_index:
            raise ValueError("Versioned imports require a complete source")
        before = memory.documents.active().get(source)
        memory.documents.publish(source, chunks)
        if before == memory.documents.active()[source]:
            return 0, len(chunks)
        return len(chunks), 0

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
            new_indices.append(start_index + i)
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


def _write_chunks_in_batches(
    chunks: list[str],
    source: str,
    memory: Memory,
    start_index: int = 0,
    batch_size: int = _JSON_WRITE_BATCH_SIZE,
):
    """Write chunks in smaller batches to keep add calls short and reliable."""
    if not chunks:
        return
    for offset in range(0, len(chunks), batch_size):
        batch = chunks[offset:offset + batch_size]
        batch_start = start_index + offset
        if hasattr(memory, "add_chunks"):
            memory.add_chunks(
                batch,
                source=source,
                chunk_indices=list(range(batch_start, batch_start + len(batch))),
            )
        else:
            for chunk_index, chunk in enumerate(batch, start=batch_start):
                memory.add_chunk(chunk, source=source, chunk_index=chunk_index)


def _write_chunks_with_retry(
    chunks: list[str],
    source: str,
    memory: Memory,
    start_index: int = 0,
    batch_size: int = _JSON_WRITE_BATCH_SIZE,
    retries: int = _JSON_WRITE_RETRIES,
):
    """Write batches with a small retry/backoff for transient add failures."""
    delay = 0.5
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            _write_chunks_in_batches(
                chunks,
                source=source,
                memory=memory,
                start_index=start_index,
                batch_size=batch_size,
            )
            return
        except Exception as exc:
            last_error = exc
            if attempt >= retries:
                raise
            console.print(
                f"[dim]RETRY[/dim] {source} batch starting at {start_index} after {exc}"
            )
            import time
            time.sleep(delay)
            delay = min(delay * 2, 4.0)
    if last_error is not None:
        raise last_error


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

def _publish(memory, source, chunks, previous=None, initial=None):
    def validate():
        if initial and not os.path.samestat(initial, os.stat(source)):
            raise RuntimeError("Source replaced during ingestion")
        if initial and (initial.st_size, initial.st_mtime_ns) != (os.stat(source).st_size, os.stat(source).st_mtime_ns):
            raise RuntimeError("Source changed during ingestion")
    splitter = "sentence-512-64-v1" if _LI_SPLITTER_AVAILABLE else "words-500-100-v1"
    count = memory.documents.publish(source, chunks, previous=previous, validate=validate, splitter=splitter)
    _report(source, count, 0)
    return True


def ingest_file(path: str, memory: Memory, *, previous=None):
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    source_identity = os.path.abspath(path) if isinstance(memory, Memory) else name

    try:
        managed = isinstance(memory, Memory) and hasattr(memory, "documents")
        initial = os.stat(path) if managed else None
        if ext == ".pdf":
            text = read_pdf(path)
        elif ext in (".txt", ".py", ".md"):
            text = read_txt(path)
        elif ext == ".json":
            if managed:
                chunks = (chunk for record in _iter_json_ingest_payloads(path) for chunk in _chunk_text(record))
                return _publish(memory, source_identity, chunks, previous, initial)
            initial_stat = os.stat(path)
            payload_count = sum(1 for _ in _iter_json_ingest_payloads(path))
            source_stat = os.stat(path)
            if (initial_stat.st_size, initial_stat.st_mtime_ns) != (source_stat.st_size, source_stat.st_mtime_ns):
                raise RuntimeError("Source JSON changed while counting records")
            source_signature = (source_stat.st_size, source_stat.st_mtime_ns)
            if not payload_count:
                console.print(f"[yellow]SKIP[/yellow] {name} (empty content)")
                return
            start_payload, chunk_offset = _load_json_checkpoint(path)
            if start_payload >= payload_count:
                start_payload = 0
                chunk_offset = 0
            if start_payload > 0:
                console.print(
                    f"[dim]RESUME[/dim] {name} from payload {start_payload + 1}/{payload_count}"
                )
            total_added = total_skipped = 0
            use_fast_path = payload_count > _JSON_FAST_INGEST_THRESHOLD
            payload_iter = iter(_iter_json_ingest_payloads(path))
            for _ in itertools.islice(payload_iter, start_payload):
                pass
            for start in range(start_payload, payload_count, _JSON_INGEST_BATCH_SIZE):
                current_stat = os.stat(path)
                if (current_stat.st_size, current_stat.st_mtime_ns) != source_signature:
                    raise RuntimeError("Source JSON changed during ingestion")
                batch_payloads = list(itertools.islice(payload_iter, _JSON_INGEST_BATCH_SIZE))
                chunks: list[str] = []
                for payload in batch_payloads:
                    chunks.extend(_chunk_text(payload))
                if not chunks:
                    continue
                if use_fast_path:
                    console.print(
                        f"[dim]JSON[/dim] {name}: payloads {start + 1}-{start + len(batch_payloads)} "
                        f"of {payload_count} -> {len(chunks)} chunks"
                    )
                    _save_json_checkpoint(path, start, chunk_offset)
                    _write_chunks_with_retry(
                        chunks,
                        source=source_identity,
                        memory=memory,
                        start_index=chunk_offset,
                    )
                    total_added += len(chunks)
                else:
                    console.print(
                        f"[dim]JSON[/dim] {name}: payloads {start + 1}-{start + len(batch_payloads)} "
                        f"of {payload_count} -> {len(chunks)} chunks"
                    )
                    _save_json_checkpoint(path, start, chunk_offset)
                    batch_added, batch_skipped = _ingest_chunks(
                        chunks, source=source_identity, memory=memory, start_index=chunk_offset,
                    )
                    total_added += batch_added
                    total_skipped += batch_skipped
                chunk_offset += len(chunks)
                _save_json_checkpoint(path, start + len(batch_payloads), chunk_offset)
            _report(name, total_added, total_skipped)
            _clear_json_checkpoint(path)
            return True
        elif ext == ".csv":
            text = read_csv(path)
        elif ext == ".html":
            text = read_html(path)
        else:
            console.print(f"[yellow]SKIP[/yellow] {name} (unsupported format)")
            return

        if managed:
            return _publish(memory, source_identity, _chunk_text(text) if text.strip() else [], previous, initial)
        if not text.strip():
            console.print(f"[yellow]SKIP[/yellow] {name} (empty content)")
            return

        chunks = _chunk_text(text)
        added, skipped = _ingest_chunks(chunks, source=source_identity, memory=memory)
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
        if isinstance(memory, Memory) and hasattr(memory, "documents"):
            return _publish(memory, url, chunks)
        added, skipped = _ingest_chunks(chunks, source=url, memory=memory)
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
            if isinstance(memory, Memory):
                src = os.path.realpath(src if os.path.isabs(src) else os.path.join(folder, src))
            else:
                src = os.path.relpath(src, folder) if os.path.isabs(src) else src
            by_source[src].append(node.get_content())
        for src, chunks in by_source.items():
            if isinstance(memory, Memory) and hasattr(memory, "documents"):
                _publish(memory, src, chunks)
                continue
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
    if target == "--remove-source" and len(sys.argv) == 3:
        memory.documents.remove(os.path.abspath(sys.argv[2]))
        return
    if target == "--move-source" and len(sys.argv) == 4:
        if not ingest_file(sys.argv[3], memory, previous=os.path.abspath(sys.argv[2])):
            sys.exit(1)
        return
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

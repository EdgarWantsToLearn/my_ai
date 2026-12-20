import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field

import httpx
from config import OLLAMA_KEEP_ALIVE
from agent.runtime import generate, mark, remaining
from agent.tools import TOOL_SCHEMAS

# Exponential backoff delays in seconds (3 retries -> 4 total attempts max).
_RETRY_DELAYS = (1, 2, 4)

@dataclass
class TextBlock:
    type: str
    text: str


@dataclass
class ToolUseBlock:
    type: str
    id: str
    name: str
    input: dict


@dataclass
class ModelResponse:
    content: list
    stop_reason: str
    usage: dict[str, int] = field(default_factory=dict)


class OllamaClient:
    def __init__(self, base_url: str):
        normalized = base_url.rstrip("/")
        for suffix in ("/api/chat", "/api", "/v1/chat/completions", "/v1"):
            if normalized.endswith(suffix):
                normalized = normalized[: -len(suffix)]
                break
        self.base_url = normalized


def _to_ollama_tools(tool_schemas: list[dict]) -> list[dict]:
    converted = []
    for schema in tool_schemas:
        converted.append(
            {
                "type": "function",
                "function": {
                    "name": schema.get("name", ""),
                    "description": schema.get("description", ""),
                    "parameters": schema.get("input_schema", {"type": "object", "properties": {}}),
                },
            }
        )
    return converted


def _history_to_ollama_messages(history: list[dict]) -> list[dict]:
    messages: list[dict] = []

    for turn in history:
        role = turn.get("role", "user")
        content = turn.get("content", "")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            messages.append({"role": role, "content": str(content)})
            continue

        if role == "assistant":
            text_parts = []
            tool_calls = []
            for block in content:
                block_type = getattr(block, "type", block.get("type") if isinstance(block, dict) else None)
                if block_type == "text":
                    text_value = getattr(block, "text", None)
                    if text_value is None and isinstance(block, dict):
                        text_value = block.get("text", "")
                    if text_value:
                        text_parts.append(text_value)
                elif block_type == "tool_use":
                    tool_name = getattr(block, "name", None)
                    if tool_name is None and isinstance(block, dict):
                        tool_name = block.get("name", "")
                    tool_input = getattr(block, "input", None)
                    if tool_input is None and isinstance(block, dict):
                        tool_input = block.get("input", {})
                    tool_id = getattr(block, "id", None)
                    if tool_id is None and isinstance(block, dict):
                        tool_id = block.get("id", f"tool_{uuid.uuid4().hex[:8]}")
                    tool_calls.append(
                        {
                            "id": tool_id,
                            "type": "function",
                            "function": {"name": tool_name, "arguments": tool_input or {}},
                        }
                    )

            assistant_msg = {"role": "assistant", "content": "\n".join(text_parts).strip()}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)
            continue

        # role == user with tool_result + optional human text.
        user_text_parts = []
        for block in content:
            if not isinstance(block, dict):
                user_text_parts.append(str(block))
                continue

            block_type = block.get("type")
            if block_type == "tool_result":
                messages.append(
                    {
                        "role": "tool",
                        "content": block.get("content", ""),
                        "tool_call_id": block.get("tool_use_id"),
                        "tool_name": block.get("tool_name", ""),
                    }
                )
            elif block_type == "text":
                user_text_parts.append(block.get("text", ""))
            else:
                user_text_parts.append(json.dumps(block, ensure_ascii=False))

        if user_text_parts:
            messages.append({"role": "user", "content": "\n".join(p for p in user_text_parts if p).strip()})

    return messages


# Matches the start of a raw JSON tool-call block (object or array-wrapped) that
# the model may emit in plain text instead of using the native tool-calling API.
# This regex searches for '{"name":' or '{"function":' with generous spacing.
_JSON_START_RE = re.compile(r'(?:\[\s*)?\{\s*"(?:name|function)"\s*:')
_JSON_DECODER = json.JSONDecoder()

# Set of tool names actually registered in the schema — used to distinguish real
# tool calls from code dicts or hallucinated tool names like write_function.
_VALID_TOOL_NAMES: frozenset[str] = frozenset(
    s["name"] for s in TOOL_SCHEMAS if s.get("name")
)


# Parameter keys to try when extracting displayable content from a hallucinated call.
_CONTENT_KEYS = ("message", "code", "content", "text", "response", "result", "output")

# ── XML block stripping ────────────────────────────────────────────────────────
# The model may emit <thinking> and <plan> blocks as regular text.  We strip
# them before they reach the user — both in the final response and in the stream.
_THINKING_RE = re.compile(r"<thinking>.*?</thinking>", re.DOTALL | re.IGNORECASE)
_PLAN_RE      = re.compile(r"<plan>.*?</plan>",        re.DOTALL | re.IGNORECASE)


def _strip_xml_blocks(text: str) -> str:
    """Remove <thinking>…</thinking> and <plan>…</plan> blocks from text."""
    text = _THINKING_RE.sub("", text)
    text = _PLAN_RE.sub("", text)
    return text.strip()


# Lines matching any of these phrases are pure tool-call meta-commentary and
# should never reach the user.  The phrases are specific enough that they
# cannot appear in a legitimate answer.
_TOOL_NARRATION_RE = re.compile(
    r"(?m)^[ \t]*[^\n]*(?:"
    r"i[\u2019']?ll\s+follow\s+the\s+protocol|"
    r"json\s+function\s+call|"
    r"here[\u2019']?s\s+(?:the\s+)?json\b|"
    r"providing\s+a\s+json|"
    r"the\s+protocol\s+requires|"
    r"not\s+strictly\s+necessary\s+in\s+this\s+case|"
    r"output\s+(?:the\s+)?(?:raw\s+)?json|"
    # Patterns for the "Since the user's message is a simple greeting..." family
    r"since\s+the\s+user.{0,80}(?:greeting|simple|casual|direct\s+answer)|"
    r"i\s+can\s+provide\s+a\s+direct\s+answer\s+without\s+any\s+additional\s+steps|"
    r"this\s+is\s+because\s+the\s+protocol|"
    r"even\s+though\s+it.{0,30}not\s+strictly\s+necessary"
    r")[^\n]*\n?",
    re.IGNORECASE,
)


def _strip_tool_narration(text: str) -> str:
    """Remove lines that are pure meta-commentary about JSON tool calls.

    Local LLMs often preface raw JSON output with sentences like
    "I'll follow the protocol by providing a JSON function call…".
    After the JSON block is extracted, these sentences become noise.
    """
    if not text:
        return text
    cleaned = _TOOL_NARRATION_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


class _ThinkingBlockFilter:
    """
    Stateful streaming filter that suppresses <thinking> and <plan> blocks.

    Feed incoming stream chunks via feed(); call flush() after the stream ends
    to emit any buffered trailing text.  The real on_text_chunk callback is
    only called with content that is outside a suppressed block.
    """
    _OPEN_TAGS  = ("<thinking>", "<plan>")
    _CLOSE_TAGS = {"<thinking>": "</thinking>", "<plan>": "</plan>"}
    _MAX_TAG_LEN = max(len(t) for t in _OPEN_TAGS)

    def __init__(self, callback):
        self._callback = callback
        self._buf: str = ""
        self._suppressed: str | None = None  # currently open suppressed tag

    def feed(self, chunk: str) -> None:
        self._buf += chunk
        while True:
            if self._suppressed:
                close = self._CLOSE_TAGS[self._suppressed]
                idx = self._buf.find(close)
                if idx == -1:
                    # Still inside block — keep only a tail large enough to
                    # detect a split closing tag on the next chunk.
                    keep = len(close) - 1
                    self._buf = self._buf[-keep:] if len(self._buf) > keep else self._buf
                    break
                # Closing tag found — resume after it.
                self._buf = self._buf[idx + len(close):]
                self._suppressed = None
                # Loop: there may be more content (or another open tag) after.
            else:
                # Search for the earliest opening tag.
                earliest_idx = len(self._buf) + 1
                earliest_tag = None
                for tag in self._OPEN_TAGS:
                    i = self._buf.find(tag)
                    if 0 <= i < earliest_idx:
                        earliest_idx = i
                        earliest_tag = tag

                if earliest_tag is None:
                    # No opening tag found — flush everything except a short tail
                    # in case the next chunk completes a tag that started here.
                    safe_len = max(0, len(self._buf) - self._MAX_TAG_LEN)
                    if safe_len > 0:
                        self._callback(self._buf[:safe_len])
                        self._buf = self._buf[safe_len:]
                    break
                else:
                    # Flush text before the opening tag, then suppress.
                    if earliest_idx > 0:
                        self._callback(self._buf[:earliest_idx])
                    self._buf = self._buf[earliest_idx + len(earliest_tag):]
                    self._suppressed = earliest_tag
                    # Loop: consume the suppressed block.

    def flush(self) -> None:
        """Emit any remaining buffered text (only if not inside a suppressed block)."""
        if not self._suppressed and self._buf:
            self._callback(self._buf)
        self._buf = ""
        self._suppressed = None


def _content_from_obj(obj: dict) -> str:
    """Return the most meaningful string buried in a hallucinated tool call's params."""
    params = obj.get("parameters") or obj.get("arguments") or {}
    if not isinstance(params, dict):
        return ""
    for key in _CONTENT_KEYS:
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    # Fall back to the single string value when there is exactly one.
    str_vals = [v for v in params.values() if isinstance(v, str) and v.strip()]
    if len(str_vals) == 1:
        return str_vals[0].strip()
    return ""


def _sanitize_json(s: str) -> str:
    """Fix the most common Llama 3 JSON encoding mistakes before a second parse attempt.

    Llama often forgets to escape literal newlines / tabs inside string values,
    and sometimes adds trailing commas.  Neither is valid JSON; this fixes both.
    """
    s = s.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    s = re.sub(r',(\s*[}\]])', r'\1', s)   # trailing commas before } or ]
    return s


def _find_json_end(text: str, start: int) -> int:
    """Return the index just past the balanced closing brace/bracket of a JSON
    value that begins at *start*.  Returns -1 when no balanced close is found.

    Works even when the JSON content is malformed — only counts braces/brackets
    that are outside of string literals.
    """
    depth = 0
    in_str = False
    i = start
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == '\\':
                i += 2          # skip the escaped character
                continue
            if ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in '{[':
                depth += 1
            elif ch in '}]':
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1


def _extract_json_tool_calls(text: str) -> tuple[list[dict], str]:
    """Scan *text* for raw JSON tool-call blocks and extract them.

    Handles:
    - Single objects:  {"name": "...", "parameters": {...}}
    - Array-wrapped:   [{"name": "...", "parameters": {...}}, ...]
    - Both "parameters" and "arguments" key variants
    - Multiple consecutive tool calls anywhere in the text

    Uses json.JSONDecoder.raw_decode for correct nested-brace handling.
    Returns (tool_call_dicts, cleaned_text) where cleaned_text has every
    matched JSON block removed so nothing leaks into the UI.
    """
    # valid_spans   → real tool calls to execute:   (start, end, [parsed_obj, ...])
    # unknown_spans → hallucinated tools to replace: (start, end, extracted_content)
    # delete_spans  → malformed but tool-shaped:     (start, end)  — silently dropped
    valid_spans:   list[tuple[int, int, list[dict]]] = []
    unknown_spans: list[tuple[int, int, str]]        = []
    delete_spans:  list[tuple[int, int]]             = []

    pos = 0
    while pos < len(text):
        m = _JSON_START_RE.search(text, pos)
        if m is None:
            break

        obj: dict | list | None = None
        end: int = -1

        # ── Strategy 1: strict JSON parsing ──────────────────────────────────
        try:
            obj, end = _JSON_DECODER.raw_decode(text, m.start())
        except json.JSONDecodeError:
            pass

        # ── Strategy 2: sanitized parsing (fixes Llama encoding mistakes) ────
        if obj is None:
            end = _find_json_end(text, m.start())
            if end != -1:
                try:
                    obj = json.loads(_sanitize_json(text[m.start():end]))
                except json.JSONDecodeError:
                    pass

        # ── Strategy 3: shape-based deletion (looks like a call, can't parse) ─
        if obj is None:
            if end != -1:
                candidate = text[m.start():end]
                if re.search(r'"(?:parameters|arguments)"\s*:', candidate):
                    delete_spans.append((m.start(), end))
                    pos = end
                    continue
            pos = m.end()
            continue

        # ── Classify the parsed object ────────────────────────────────────────
        if isinstance(obj, list):
            valid_objs   = [o for o in obj if isinstance(o, dict)
                            and o.get("name") in _VALID_TOOL_NAMES]
            invalid_objs = [o for o in obj if isinstance(o, dict)
                            and "name" in o and o.get("name") not in _VALID_TOOL_NAMES]
            if valid_objs:
                valid_spans.append((m.start(), end, valid_objs))
            elif invalid_objs:
                unknown_spans.append((m.start(), end, _content_from_obj(invalid_objs[0])))
        elif isinstance(obj, dict):
            name = obj.get("name")
            if name in _VALID_TOOL_NAMES:
                valid_spans.append((m.start(), end, [obj]))
            elif "name" in obj:
                unknown_spans.append((m.start(), end, _content_from_obj(obj)))
        pos = end

    tc_dicts: list[dict] = []
    clean = text

    # Merge all span types and process in reverse order so slicing stays valid.
    all_spans: list[tuple[int, int, str, object]] = (
        [(s, e, "valid",   objs)    for s, e, objs    in valid_spans]   +
        [(s, e, "unknown", content) for s, e, content in unknown_spans] +
        [(s, e, "delete",  None)    for s, e          in delete_spans]
    )
    all_spans.sort(key=lambda x: x[0], reverse=True)

    for start, end, kind, data in all_spans:
        if kind == "valid":
            group = []
            for obj in data:  # type: ignore[union-attr]
                args = obj.get("parameters") or obj.get("arguments") or {}
                group.append({
                    "id": f"tool_{uuid.uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": obj.get("name"), "arguments": args},
                })
            tc_dicts = group + tc_dicts
            clean = clean[:start] + clean[end:]
        elif kind == "unknown":
            replacement = ("\n" + data + "\n") if data else ""  # type: ignore[operator]
            clean = clean[:start] + replacement + clean[end:]
        else:  # "delete" — malformed tool-call-shaped block, silently removed
            clean = clean[:start] + clean[end:]

    return tc_dicts, clean.strip()


async def request(client: OllamaClient, http_factory, fit_messages, count_tokens, defaults, on_text_chunk=None, **kwargs) -> ModelResponse:
    retry_statuses = {429, 500, 502, 503, 504}

    published = False

    def emit(chunk):
        nonlocal published
        published = True
        on_text_chunk(chunk)

    async def _one_attempt() -> ModelResponse:
        complete = False
        model = kwargs["model"]
        system = kwargs.get("system", "")
        history = kwargs.get("messages", [])
        tools = kwargs.get("tools", [])

        options = {**defaults, **(kwargs.get("options") or {})}
        mark("attempt", model=model, context=options.get("num_ctx"))
        first = True
        ollama_tools = _to_ollama_tools(tools)
        candidate_messages = [{"role": "system", "content": system}] + _history_to_ollama_messages(history)
        ollama_messages = fit_messages(
            candidate_messages,
            ollama_tools,
            int(options.get("num_ctx", 4096)),
        )
        client.last_request_metrics = {
            "estimated_prompt_tokens": count_tokens(json.dumps(
                ollama_messages, ensure_ascii=False,
            )) + count_tokens(json.dumps(ollama_tools, ensure_ascii=False)),
            "truncated_messages": len(candidate_messages) - len(ollama_messages),
        }
        payload = {
            "model": model,
            "messages": ollama_messages,
            "tools": ollama_tools,
            "stream": bool(on_text_chunk),
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": options,
        }

        if "format" in kwargs:
            payload["format"] = kwargs["format"]

        text_parts: list[str] = []
        tool_calls: list[ToolUseBlock] = []
        usage: dict[str, int] = {}

        endpoint = f"{client.base_url}/api/chat"
        http_client = http_factory()
        if on_text_chunk is not None:
            _tf = _ThinkingBlockFilter(emit)
            stream_buf = ""  # holds text that might be the start of a JSON tool call
            # Text before a JSON candidate is held here instead of being flushed
            # immediately.  When we confirm the candidate is a real tool call we
            # strip any narration sentences and flush the remainder; when it turns
            # out to be a hallucinated call we flush the held text unchanged.
            pending_safe = ""
            async with http_client.stream("POST", endpoint, json=payload) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise httpx.HTTPStatusError(
                        f"Ollama request failed ({response.status_code}) at {endpoint}: {body.decode(errors='replace')}",
                        request=response.request,
                        response=response,
                    )
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    packet = json.loads(line)
                    if first:
                        mark("first_packet")
                        first = False
                    if packet.get("error"):
                        raise RuntimeError("Model error")
                    if packet.get("done") is True:
                        complete = packet.get("done_reason") in (None, "stop")
                        usage = {key: int(packet[key]) for key in ("prompt_eval_count", "eval_count")
                                 if isinstance(packet.get(key), int)}
                    message = packet.get("message") or {}

                    delta = message.get("content") or ""
                    if delta and not tools:
                        text_parts.append(delta)
                        _tf.feed(delta)
                        delta = ""
                    if delta:
                        stream_buf += delta
                        # Flush everything up to the first potential JSON tool-call start.
                        m = _JSON_START_RE.search(stream_buf)
                        if m is None:
                            to_flush = pending_safe + stream_buf
                            pending_safe = ""
                            if to_flush:
                                text_parts.append(to_flush)
                                _tf.feed(to_flush)
                            stream_buf = ""
                        else:
                            # Accumulate pre-JSON text in pending_safe instead of
                            # flushing it immediately — we need to decide whether
                            # it is a preamble for a real tool call first.
                            pending_safe += stream_buf[:m.start()]
                            stream_buf = stream_buf[m.start():]  # hold back candidate

                            # Try to parse the candidate right now so we can decide
                            # whether it is a real tool call or just a code dict.
                            try:
                                cand, cand_end = _JSON_DECODER.raw_decode(stream_buf)
                                cand_objs = cand if isinstance(cand, list) else [cand]
                                is_real = any(
                                    isinstance(o, dict) and o.get("name") in _VALID_TOOL_NAMES
                                    for o in cand_objs
                                )
                                if not is_real:
                                    # Hallucinated tool or code dict — flush pending_safe
                                    # unchanged, then the extracted content.
                                    if pending_safe:
                                        text_parts.append(pending_safe)
                                        _tf.feed(pending_safe)
                                    pending_safe = ""
                                    content_parts = [
                                        _content_from_obj(o) for o in cand_objs
                                        if isinstance(o, dict) and "name" in o
                                    ]
                                    chunk = "\n\n".join(p for p in content_parts if p)
                                    if chunk:
                                        text_parts.append(chunk)
                                        _tf.feed(chunk)
                                    stream_buf = stream_buf[cand_end:]
                                else:
                                    # Real tool call — strip any tool-call narration from
                                    # the held-back text and flush only the clean remainder.
                                    clean_pre = _strip_tool_narration(pending_safe)
                                    if clean_pre:
                                        text_parts.append(clean_pre)
                                        _tf.feed(clean_pre)
                                    pending_safe = ""
                                    # JSON stays in stream_buf; drain handles it.
                            except json.JSONDecodeError:
                                # Strict parse failed — try sanitized version in case
                                # Llama emitted unescaped newlines or trailing commas.
                                san_end = _find_json_end(stream_buf, 0)
                                if san_end != -1:
                                    try:
                                        san_obj = json.loads(_sanitize_json(stream_buf[:san_end]))
                                        san_objs = san_obj if isinstance(san_obj, list) else [san_obj]
                                        if any(isinstance(o, dict) and o.get("name") in _VALID_TOOL_NAMES
                                               for o in san_objs):
                                            # Dirty but real — strip narration and keep JSON buffered.
                                            clean_pre = _strip_tool_narration(pending_safe)
                                            if clean_pre:
                                                text_parts.append(clean_pre)
                                                _tf.feed(clean_pre)
                                            pending_safe = ""
                                        else:
                                            if pending_safe:
                                                text_parts.append(pending_safe)
                                                _tf.feed(pending_safe)
                                            pending_safe = ""
                                            parts = [_content_from_obj(o) for o in san_objs
                                                     if isinstance(o, dict) and "name" in o]
                                            chunk = "\n\n".join(p for p in parts if p)
                                            if chunk:
                                                text_parts.append(chunk)
                                                _tf.feed(chunk)
                                            stream_buf = stream_buf[san_end:]
                                    except json.JSONDecodeError:
                                        pass  # genuinely incomplete — fall through to cap

                                # Buffer cap: 16 KB covers the largest realistic tool calls
                                # (write_file with a full source file).  When exceeded,
                                # run the full extractor so we never dump raw JSON.
                                if len(stream_buf) > 16384:
                                    extra_tcs, clean_buf = _extract_json_tool_calls(pending_safe + stream_buf)
                                    pending_safe = ""
                                    for tc_dict in extra_tcs:
                                        fn = tc_dict.get("function") or {}
                                        args = fn.get("arguments") or {}
                                        tool_calls.append(ToolUseBlock(
                                            type="tool_use",
                                            id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                                            name=fn.get("name", ""),
                                            input=args if isinstance(args, dict) else {},
                                        ))
                                    if clean_buf:
                                        text_parts.append(clean_buf)
                                        _tf.feed(clean_buf)
                                    stream_buf = ""

                    for tc in message.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        tool_calls.append(
                            ToolUseBlock(
                                type="tool_use",
                                id=tc.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                                name=fn.get("name", ""),
                                input=args if isinstance(args, dict) else {},
                            )
                        )

                        schema = next((schema for schema in tools if schema["name"] == fn.get("name")), None)
                        if schema and isinstance(args, dict) and all(
                            key in args for key in schema["input_schema"].get("required", [])
                        ):
                            # Ollama emitted a complete action. Close this generation before
                            # the model guesses subsequent actions without the tool result.
                            return ModelResponse(content=[tool_calls[-1]], stop_reason="tool_use", usage=usage)

            # Drain pending_safe + stream_buf: extract tool calls, flush the rest.
            to_drain = pending_safe + stream_buf
            if to_drain:
                extra_tcs, clean_buf = _extract_json_tool_calls(to_drain)
                for tc_dict in extra_tcs:
                    fn = tc_dict.get("function") or {}
                    args = fn.get("arguments") or {}
                    tool_calls.append(ToolUseBlock(
                        type="tool_use",
                        id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    ))
                if extra_tcs:
                    clean_buf = _strip_tool_narration(clean_buf)
                if clean_buf:
                    text_parts.append(clean_buf)
                    _tf.feed(clean_buf)
            _tf.flush()
        else:
            response = await http_client.post(endpoint, json=payload)
            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"Ollama request failed ({response.status_code}) at {endpoint}: {response.text}",
                    request=response.request,
                    response=response,
                )
            packet = response.json()
            complete = packet.get("done") is True and not packet.get("error") and packet.get("done_reason") in (None, "stop")
            usage = {key: int(packet[key]) for key in ("prompt_eval_count", "eval_count")
                     if isinstance(packet.get(key), int)}
            message = packet.get("message") or {}

            content = message.get("content") or ""

            # Fallback parser: extract all raw JSON tool calls the model may have emitted
            # as plain text (common with local models like Llama 3.1).
            if content and not tools:
                text_parts.append(content)
            if content and tools:
                extra_tcs, content = _extract_json_tool_calls(content)
                if extra_tcs:
                    content = _strip_tool_narration(content)
                for tc_dict in extra_tcs:
                    fn = tc_dict.get("function") or {}
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    tool_calls.append(ToolUseBlock(
                        type="tool_use",
                        id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    ))
                if content:
                    text_parts.append(content)

            for tc in message.get("tool_calls") or []:
                fn = tc.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                tool_calls.append(
                    ToolUseBlock(
                        type="tool_use",
                        id=tc.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    )
                )

        blocks: list = []
        text = "".join(text_parts).strip()
        if text:
            blocks.append(TextBlock(type="text", text=text))
        if not tool_calls and (not complete or not text):
            raise RuntimeError("Incomplete model response")
        blocks.extend(tool_calls)

        return ModelResponse(content=blocks, stop_reason="tool_use" if tool_calls else "end_turn", usage=usage)

    retry_ms = 0.0
    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            result = await generate(_one_attempt)
            client.last_request_metrics["retry_ms"] = retry_ms
            client.last_request_metrics.update(result.usage)
            return result
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code not in retry_statuses:
                raise
            print(f"[retry] Attempt {attempt} failed - HTTP {code}. Retrying in {delay}s...", flush=True)
            if remaining(delay) < delay:
                raise
            await asyncio.sleep(delay)
            retry_ms += delay * 1000
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            if published:
                raise
            print(f"[retry] Attempt {attempt} failed - {type(exc).__name__}. Retrying in {delay}s...", flush=True)
            if remaining(delay) < delay:
                raise
            await asyncio.sleep(delay)
            retry_ms += delay * 1000

    result = await generate(_one_attempt)
    client.last_request_metrics["retry_ms"] = retry_ms
    client.last_request_metrics.update(result.usage)
    return result

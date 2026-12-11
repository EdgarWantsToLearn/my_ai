"""Interpret explicit memory requests without storing their surrounding instructions."""
from dataclasses import dataclass
import re

@dataclass(frozen=True)
class MemoryIntent:
    action: str
    content: str
    scope: str

_PRIVATE = re.compile(r"\b(?:this conversation only|this session only|for this conversation only|dans cette conversation uniquement|pour cette conversation seulement|pour cette conversation uniquement|dans cette session uniquement)\b", re.I)
_REMEMBER = re.compile(r"^\s*(?:please\s+)?(?:remember|memorize|save|keep in mind|souviens-toi(?: de| que)?|garde en mémoire|note que|n'oublie pas que|retiens|mémorise|enregistre)\b[\s,:-]*(?:this|that|ceci|cela|ce fait|que|this fact|this information|cette information)?[\s,:-]*", re.I)
_CORRECT = re.compile(r"^\s*(?:correction(?:\s+to\s+remember)?|correct(?:ion)?\s+this|rectification|je corrige|en fait|corrige|correction\s+à\s+mémoriser)\b[\s,:-]*", re.I)
_TRAILING = re.compile(r"(?:\s+(?:acknowledge briefly|do not share (?:it|this) with another conversation|ne le partage pas avec une autre conversation)\.?)+$", re.I)

def parse_memory_intent(message: str) -> MemoryIntent | None:
    text = (message or "").strip()
    private = bool(_PRIVATE.search(text))
    text = _PRIVATE.sub("", text).strip(" ,:;-")
    correction = _CORRECT.match(text)
    remember = None if correction else _REMEMBER.match(text)
    if not correction and not remember:
        return None
    content = text[(correction or remember).end():].strip(" .,:;-\n")
    if ":" in content and len(content.split(":", 1)[0].split()) <= 7:
        content = content.split(":", 1)[1].strip()
    content = _PRIVATE.sub("", content)
    content = _TRAILING.sub("", content).strip(" .,:;-\n")
    if not content:
        return None
    return MemoryIntent("correct" if correction else "remember", content, "session" if private else "project")

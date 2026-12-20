"""Interpret explicit memory requests without storing their surrounding instructions."""
from dataclasses import dataclass
import re

@dataclass(frozen=True)
class MemoryIntent:
    action: str
    content: str
    scope: str

_PRIVATE = re.compile(r"\b(?:(?:for|in)\s+this\s+(?:conversation|session)\s+only|(?:seulement|uniquement)\s+(?:dans|pour)\s+cette\s+(?:conversation|session)|(?:dans|pour)\s+cette\s+(?:conversation|session)\s+(?:seulement|uniquement))\b", re.I)
_REMEMBER = re.compile(r"^\s*(?:please\s+)?(?:remember|memorize|save|keep in mind|souviens-toi(?: de| que)?|garde en mémoire|note que|n'oublie pas que|retiens|mémorise|enregistre)\b[\s,:-]*(?:this|that|ceci|cela|ce fait|que|this fact|this information|cette information)?[\s,:-]*", re.I)
_CORRECT = re.compile(r"^\s*(?:correction(?:\s+to\s+remember)?|correct(?:ion)?\s+this|rectification|je corrige|en fait|corrige|correction\s+à\s+mémoriser)\b[\s,:-]*", re.I)
_TRAILING = re.compile(r"(?:\s+(?:acknowledge briefly|do not share (?:it|this) with another conversation|ne le partage pas avec une autre conversation)\.?)+$", re.I)

def parse_memory_intent(message: str) -> MemoryIntent | None:
    text = (message or "").strip()
    if not text or text.endswith("?"):
        return None
    if re.match(r"^(?:save|enregistre)\s+(?:(?:this|the|ce|le|la)\s+)?(?:file|fichier)\b", text, re.I):
        return None
    # A named destination or source belongs to the file workflow.
    if re.match(r"^(?:please\s+)?(?:save|enregistre|corrige|correct)\b", text, re.I) and re.search(
        r"\b[\w.-]+\.[a-z][\w-]{0,11}\b", text, re.I
    ):
        return None
    private = bool(_PRIVATE.search(text))
    text = _PRIVATE.sub("", text).strip(" ,:;-")
    correction = _CORRECT.match(text)
    remember = None if correction else _REMEMBER.match(text)
    if not correction and not remember:
        return None
    content = text[(correction or remember).end():].strip(" .,:;-\n")
    content = re.sub(r"^(?:(?:this\s+)?fictional project fact|fact|ce fait du projet)\s*:\s*", "", content, flags=re.I)
    content = _PRIVATE.sub("", content)
    content = _TRAILING.sub("", content).strip(" .,:;-\n")
    if not content:
        return None
    if re.match(r"^(?:this|the|ce|le|la|un|une)\s+(?:file|fichier)\b", content, re.I):
        return None
    if correction and not re.search(r"\b(?:is now|is|uses|utilise|est maintenant|est désormais|est|vaut)\b", content, re.I):
        return None
    return MemoryIntent("correct" if correction else "remember", content, "session" if private else "project")

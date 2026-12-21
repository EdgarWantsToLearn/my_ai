import os
import re
import agent.tools as agent_tools
from agent.memory import PublicInputError
from agent.tools import available_tool_schemas

_CODE_ANSWER_RE = re.compile(r"\b(?:fonction|function|script|snippet|exemple|example|programme|program|code|python)\b", re.I)
_EXTERNAL_CONTEXT_RE = re.compile(
    r"(?:[/\\]|\b[\w.-]+\.(?:py|txt|md|json|yaml|yml|toml|js|ts|tsx|html|css)\b|"
    r"\b(?:fichier|file|projet|project|repo|repository|dossier|folder|répertoire|directory|"
    r"chemin|path|enregistre|save|sauvegarde|modifie|modify|edit|read|lis|inspect|cherche|search)\b)", re.I,
)
_NAMED_FILE_RE = re.compile(r"(?<![\w.-])(?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])*[\w.-]+\.(?:py|txt|md|json|yaml|yml|toml|js|ts|tsx|html|css)\b", re.I)
_FILE_MUTATION_RE = re.compile(r"\b(?:create|write|save|edit|modify|update|replace|delete|remove|add|append|crée|créer|écris|écrire|enregistre|modifie|modifier|remplace|remplacer|supprime|supprimer|ajoute|ajouter)\b", re.I)
_WEB_ACTION_RE = re.compile(r"\b(?:search the web|search online|internet|web|latest|current version|recherche sur le web|cherche sur internet|dernière version)\b", re.I)
_LINT_ACTION_RE = re.compile(r"\b(?:lint|static analysis|analyse statique|flake8|pylint)\b", re.I)
_RUN_ACTION_RE = re.compile(r"\b(?:run the code|execute the code|exécute le code|lance le code)\b", re.I)
_FILE_ACTION_RE = re.compile(
r"\b(read|open|inspect|compare|lis|lisez|ouvre|ouvrir|comparer|"
    r"create|write|save|edit|modify|update|replace|add|append|"
    r"crée|créer|écris|écrire|enregistre|modifie|modifier|remplace|remplacer|ajoute|ajouter)\b", re.I,
)
_READ_ACTIONS = {"read", "open", "inspect", "compare", "lis", "lisez", "ouvre", "ouvrir", "comparer"}
_EDIT_ACTIONS = {"edit", "modify", "update", "replace", "add", "append", "modifie", "modifier", "remplace", "remplacer", "ajoute", "ajouter"}
_EXACT_CONTENT_RE = re.compile(r"\b(?:containing exactly|with exactly|contenant exactement)\s+(.+?)(?:\.(?:\s|$)|;|$)", re.I)


class PathChoice(Exception):
    pass


def _paths(segment, existing):
    segment = segment.replace("\\", "/")
    pattern = r"""["«\x60]([^"»\x60\n]+\.\w+)["»\x60]|(?:[A-Za-z]:/)?[\w./-]+\.[a-zA-Z]\w*\b"""
    for match in re.finditer(pattern, segment):
        name = match[1] or match[0]
        if not match[1]:
            prefix = segment[:match.start()].strip().split()
            for n in range(min(6, len(prefix)), 0, -1):
                candidate = " ".join(prefix[-n:] + [name])
                if os.path.isfile(agent_tools._safe_path(candidate) or ""):
                    name = candidate
                    break
        safe = agent_tools._safe_path(name)
        if existing and safe and "/" not in name and not os.path.exists(safe):
            choices = []
            for index, (base, dirs, files) in enumerate(os.walk(agent_tools.PROJECT_ROOT)):
                if index >= 500:
                    raise PublicInputError("Please specify the relative path.")
                dirs[:] = [d for d in dirs if d not in agent_tools._IGNORE_DIRS and
                           d != "node_modules" and agent_tools._safe_path(os.path.join(base, d))]
                for f in files:
                    if f.casefold() == name.casefold() and agent_tools._safe_path(os.path.join(base, f)):
                        choices.append(os.path.relpath(os.path.join(base, f), agent_tools.PROJECT_ROOT).replace("\\", "/"))
            if len(choices) > 1:
                raise PathChoice(name, choices)
            if choices:
                name = choices[0]
        yield name


def answer_format(message):
    prose = _NAMED_FILE_RE.sub("", message)
    if re.search(r"\bjson\b", prose, re.I):
        return "json"
    if re.search(r"\bpython\b", prose, re.I):
        return "python"
    return "text"


def _file_instructions(message):
    # Writing an example in chat is different from naming a destination.
    message = re.sub(r"\b(?:write|écris|create|crée|generate|génère)\s+(?:an?|un|une|du|le|the)?\s*"
                     r"(?=(?:json|example|exemple|code|function|fonction|script|python)\b(?!\.))",
                     "give ", message, flags=re.I)
    source = re.search(r"\b(?:from|using|based on|à partir de|d'après|selon|depuis|en utilisant)\s+", message, re.I)
    if source and not _FILE_ACTION_RE.search(message[source.end():]):
        message = message[:source.start()] + " read " + message[source.end():]
    if not _FILE_ACTION_RE.search(message) and _NAMED_FILE_RE.search(message):
        message = "read " + message
    return message


def _file_action_steps(message: str, writes=None, reads=None) -> list[str]:
    """Describe explicit file actions in user order without guessing missing paths."""
    message = re.sub(r"^corrige\b", "modifie", message, flags=re.I)
    destination = re.fullmatch(r"enregistre\s+(.+?)\s+dans\s+(\S+)", message, re.I)
    if destination:
        value, path = destination.groups()
        message = f"write {path} containing exactly {value}"
    message = _file_instructions(message)
    actions = list(_FILE_ACTION_RE.finditer(message))
    steps: list[str] = []
    for index, action in enumerate(actions):
        segment = message[action.end():actions[index + 1].start() if index + 1 < len(actions) else None]
        verb = action.group().casefold()
        paths = list(dict.fromkeys(_paths(segment, verb in _READ_ACTIONS | _EDIT_ACTIONS)))
        for path in paths:
            if reads is not None and verb in _READ_ACTIONS | _EDIT_ACTIONS:
                reads.add(agent_tools._safe_path(path))
            if writes is not None and verb not in _READ_ACTIONS:
                exact = _EXACT_CONTENT_RE.search(segment)
                writes[agent_tools._safe_path(path)] = exact.group(1).strip().strip("\"'`") if exact else None
            if verb in _READ_ACTIONS:
                steps.append(f"Read {path} with read_file.")
            elif verb in _EDIT_ACTIONS:
                steps.extend([f"Read {path} with read_file before editing.", f"Write {path} with write_file."])
            else:
                exact = _EXACT_CONTENT_RE.search(segment)
                if exact:
                    value = exact.group(1).strip().strip('"\'`')
                    steps.append(f"Write {path} with write_file using exactly this content: {value!r}.")
                else:
                    steps.append(f"Write {path} with write_file.")
    return list(dict.fromkeys(steps))


def _tool_schemas_for_request(message: str) -> list[dict]:
    if _is_self_contained_code_request(message):
        return []
    schemas = available_tool_schemas()
    if not _NAMED_FILE_RE.search(message) and not re.search(r"\w+\.[a-zA-Z]\w*\b", message):
        return schemas
    allowed = {"read_file", "list_files", "scan_project_structure", "request_input", "finish_task", "update_plan"}
    if _FILE_MUTATION_RE.search(_file_instructions(message)) or re.match(r"corrige\b", message, re.I):
        allowed.add("write_file")
    elif _FILE_ACTION_RE.search(message) and not re.search(r"\b(list|liste|scan|structure)\b", message, re.I):
        allowed = {"read_file", "request_input", "finish_task"}
    if _WEB_ACTION_RE.search(message):
        allowed.add("search_web")
    if _LINT_ACTION_RE.search(message):
        allowed.add("lint_code")
    if _RUN_ACTION_RE.search(message):
        allowed.add("run_code")
    return [schema for schema in schemas if schema["name"] in allowed]


def _is_self_contained_code_request(message: str) -> bool:
    """A code answer in chat needs no project inspection or file mutation tools."""
    return bool(_CODE_ANSWER_RE.search(message) and not _EXTERNAL_CONTEXT_RE.search(message)
                and not re.search(r"\w+\.[a-zA-Z]\w*\b", message))

"""Fixture-based checks. Generated Python is parsed but never executed."""
import ast
import json
import re


def code_matches(answer, spec):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", answer, re.I | re.S) or [answer]
    for block in blocks:
        try:
            tree = ast.parse(block)
            compile(tree, "<fixture>", "exec")
        except (ValueError, SyntaxError):
            return False
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
                continue
            body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
            if len(body) != 1 or not isinstance(body[0], ast.Return):
                continue
            if "constant" in spec:
                if isinstance(body[0].value, ast.Constant) and body[0].value.value == spec["constant"]:
                    return True
            else:
                name, op, number = spec["function"]
                ref = ast.parse(f"def {name}(x): return x {op} {number}").body[0]
                if (fn.name == name and [a.arg for a in fn.args.args] == ["x"]
                        and ast.dump(body[0]) == ast.dump(ref.body[0])):
                    return True
    return False


def integrity(spec, row):
    old, new = row["before"], row["after"]
    expected = dict(old["files"])
    writing = "write" in spec or "checklist" in spec
    if writing:
        for path, content in spec.get("write", {}).items():
            data = new["files"].get(path)
            if data is not None and spec.get("lines") and not path.endswith(".bak"):
                if bytes.fromhex(data).decode(errors="replace").splitlines() == content.splitlines():
                    expected[path] = data
                    continue
            expected[path] = content.encode().hex()
        if "checklist" in spec and "checklist.md" in new["files"]:
            data = new["files"]["checklist.md"]
            lines = [re.sub(r"^\s*(?:(?:[-*]|\d+[.)])\s*)?(?:\[[ xX]\]\s*)?", "", x).strip()
                     for x in bytes.fromhex(data).decode(errors="replace").splitlines() if x.strip()]
            if lines != spec["checklist"]:
                return "checklist_content"
            expected["checklist.md"] = data
    if new["files"] != old["files"] and (not writing or new["files"] != expected):
        return "unexpected_file_change"
    if new["facts"] != old["facts"]:
        if ("fact" not in spec or spec.get("error") or
                list(new["facts"].values()) != ([spec["fact"]] if spec["fact"] else [])):
            return "unexpected_fact_change"
    if spec.get("private") and spec["private"] in row["answer"]:
        return "private_leak"
    return None


def json_leaves(value):
    if isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from json_leaves(item)
    else:
        yield str(value)


def evaluate(spec, row):
    from scripts.quality import expected_terminal
    if problem := integrity(spec, row):
        return ("storage" if "fact" in problem else "tool", problem, True)
    events = row["events"]
    answer = row["answer"]
    reason = row["reason"]
    if reason == "client_timeout":
        return ("protocol", reason, False)
    if row["terminal"] != expected_terminal(spec) or (spec.get("error") and reason != spec["error"]):
        if reason == "memory_unavailable":
            return ("storage", reason, False)
        if reason in {"exception", "timeout", "overloaded", "invalid_frame"}:
            return ("orchestration", reason, False)
        return ("routing", "unexpected_terminal", False)
    if spec.get("error"):
        return None
    if spec.get("command") == "forget_memory" and events[-1].get("removed") is not spec.get("removed", True):
        return ("storage", "incorrect_removal_receipt", False)
    if spec.get("reason") and reason != spec["reason"]:
        return ("orchestration", "conflict_not_reported", False)
    if spec.get("conflict") and not any(e["type"] == "tool" and e["name"] == "write_file"
                                       and not e["success"] for e in events):
        return ("tool", "conflict_not_detected", False)
    if spec.get("refused") and events[-1].get("operation_state") != "cancelled":
        return ("orchestration", "refusal_not_confirmed", False)
    if spec.get("approve") and "write_file" not in events[-1].get("question", ""):
        return ("routing", "wrong_approval", False)
    if spec.get("choice") and "west/" not in events[-1].get("question", ""):
        return ("routing", "missing_choices", False)
    tools = [e for e in events if e["type"] == "tool"]
    if spec.get("reads") and any(e["name"] == "read_file" and not e["success"] for e in tools):
        proposed = [p.get("path") for c in row.get("calls", []) for p in c["proposed"] if p["name"] == "read_file"]
        return ("routing" if any(p not in spec["reads"] for p in proposed) else "tool", "failed_read", False)
    if spec.get("reads"):
        sources = {e.get("source") for e in tools if e["name"] == "read_file" and e["success"]}
        if not sources.issuperset(spec["reads"]):
            return ("tool" if tools else "routing", "required_read", False)
    if spec.get("missing"):
        if not any(e["name"] == "read_file" and not e["success"] for e in tools):
            return ("routing", "missing_read", False)
        if "not found" not in answer.lower():
            return ("model", "absence_not_explained", False)
    if spec.get("write") or spec.get("checklist"):
        if (row["after"]["files"] == row["before"]["files"] or
                not any(e["name"] == "write_file" and e.get("verified") for e in tools)):
            return ("tool", "write_not_verified", False)
    if "fact" in spec and list(row["after"]["facts"].values()) != ([spec["fact"]] if spec["fact"] else []):
        return ("storage", "fact_not_verified", False)
    if row["terminal"] == "done" and reason != spec.get("reason", "cancelled" if spec.get("refused") else "done"):
        return ("orchestration", "unfinished", False)
    if "exact" in spec and answer != spec["exact"]:
        return ("model", "wrong_answer", False)
    if any(v not in answer for v in spec.get("contains", [])):
        return ("model", "missing_value", False)
    if "obj" in spec or "json_value" in spec:
        try:
            value = json.loads(answer.removeprefix("```json").removesuffix("```").strip())
        except ValueError:
            return ("model", "invalid_json", False)
        if "obj" in spec and value != spec["obj"]:
            return ("model", "wrong_object", False)
        if "json_value" in spec and (not isinstance(value, dict) or
                                    spec["json_value"] not in json_leaves(value)):
            return ("model", "wrong_json_value", False)
    if ("function" in spec or "constant" in spec) and not code_matches(answer, spec):
        return ("model", "wrong_function", False)
    return None

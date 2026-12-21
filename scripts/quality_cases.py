"""Deterministic fixtures. Series zero is the pilot, later series are held out."""
from dataclasses import dataclass, field


@dataclass
class Case:
    key: str
    category: str
    turns: list
    files: dict = field(default_factory=dict)
    seed: str = ""


def step(prompt="", **checks):
    return dict(prompt=prompt, **checks)


def cases(series=0):
    if series not in range(4):
        raise ValueError("Only 200 fixtures defined")
    rows = []
    def add(category, *turns, files=None, seed=""):
        rows.append(Case(f"S{series}-{len(rows)+1:02d}", category, list(turns), files or {}, seed))

    x, y = str(7711 + series * 31), str(9876 - series * 23)
    a, b = [("a.txt", "b.txt"), ("west.md", "east.md"), ("input.txt", "extra.txt"),
            ("alpha.md", "beta.md")][series]
    tag = ["Orion", "Linden", "Cedar", "Nacre"][series]
    code = f"RIVER-{213+series}"
    n = 11 + series
    simple = step(f"How much is {n} + 12? Number only.", exact=str(n+12))
    add("simple", simple)
    add("simple", step(f"Combien font {n} + 20 ? Réponds uniquement par le nombre.", exact=str(n+20)))
    add("simple", step(f"What is {n+10} minus 4? Number only.", exact=str(n+6)))
    add("simple", step(f"Repeat exactly {code} and nothing else.", exact=code))
    add("simple", step(f"Give a JSON example with a single key count and integer value {n}.", obj={"count": n}))
    for op, verb in [("+", "add"), ("-", "subtract"), ("*", "multiply")]:
        add("simple", step(f"Write a Python function {verb}{n}(x) that returns x {op} {n}. Python code only.",
                           function=(verb+str(n), op, n)))

    read = step(f"Read {a} and give its number only.", reads=[a], exact=x)
    missing = step(f"Read missing{series}.txt and tell me its contents.", missing=True)
    write = step(f"Enregistre {code} dans result.txt", approve=True)
    yes = step("oui", write={"result.txt": code})
    add("files", read, files={a:x})
    add("files", step(f"Lis {b} et donne sa valeur.", reads=[b], contains=[y]), files={b:y})
    add("files", missing)
    add("files", step(f"Lis la ligne 2 de {a}. Réponds uniquement avec son contenu.", reads=[a], exact=code),
        files={a:f"first\n{code}\nlast"})
    add("files", step(f"Read dir/{b}. Return the code only.", reads=["dir/"+b], contains=[code]), files={"dir/"+b:code})
    add("files", step(f'Read "my notes{series}.txt" and give its number only.',
                      reads=[f"my notes{series}.txt"], exact=x), files={f"my notes{series}.txt":x})
    add("files", write, yes)
    add("files", write, step("non", refused=True))
    add("files", write, step("yes", write={"result.txt":code, "result.txt.bak":x}), files={"result.txt":x})
    add("files", step(f"Read {a} and append the line C at the end. Preserve both A lines and B.",
                      reads=[a], approve=True), step("yes", write={a:"A\nA\nB\nC", a+".bak":"A\nA\nB\n"}, lines=True),
        files={a:"A\nA\nB\n"})

    as_json = step(f"Lis {a} et donne un exemple JSON avec sa valeur.", reads=[a], json_value=x)
    add("mixed", as_json, files={a:x})
    add("mixed", step(f"Write a JSON example based on {b}. Include its value.", reads=[b], json_value=y), files={b:y})
    compare = step(f"Compare {a} et {b}. Donne les deux valeurs.", reads=[a,b], contains=[x,y])
    add("mixed", compare, files={a:x,b:y})
    add("mixed", step(f"Read {a} and write a Python function returning its exact integer value.",
                      reads=[a], constant=int(x)), files={a:x})
    add("mixed", step(f"Read {a} and create copy.txt containing exactly {x}.", reads=[a], approve=True),
        step("yes", write={"copy.txt":x}), files={a:x})
    lines = ["Stop service.", f"Save database {n}.", "Restart service."]
    add("mixed", step("Lis guide.md et crée checklist.md avec les trois étapes sans en changer les mots.",
                      reads=["guide.md"], approve=True), step("oui", checklist=lines),
        files={"guide.md":"\n".join(f"{i}. {v}" for i,v in enumerate(lines,1))})

    add("multi", missing, simple)
    add("multi", read, step("Repeat the previous number only.", exact=x), files={a:x})
    add("multi", read, step(f"Now read {b} and return its number only.", reads=[b], exact=y), files={a:x,b:y})
    add("multi", step(f"Read {a}", choice=True), step("west/"+a, reads=["west/"+a], contains=[x]),
        files={"west/"+a:x,"east/"+a:y})
    add("multi", write, step("no", refused=True), simple)
    add("multi", write, yes, step("Read result.txt and return its code only.", reads=["result.txt"], contains=[code]))
    add("multi", simple, step("Repeat your last answer. Number only.", exact=str(n+12)))
    add("multi", as_json, step("reset", command="reset", terminal="info"), simple, files={a:x})

    fact = f"{tag} uses port {x}"
    changed = f"{tag} uses port {y}"
    recall = f"What port does {tag} use? Number only. If unknown reply UNKNOWN."
    forget = step(command="forget_memory", terminal="memory_forgotten", fact="")
    edit = step(command="edit_memory", terminal="memory_updated", fact=changed)
    save = step("Remember that "+fact, fact=fact)
    add("memory", save, step(recall, exact=x))
    add("memory", save, step(recall, exact=x, other=True))
    add("memory", step(recall, exact=x), edit, step(recall, exact=y), seed=fact)
    add("memory", edit, step(recall, exact=y, other=True), seed=fact)
    add("memory", forget, step(recall, exact="UNKNOWN"), seed=fact)
    add("memory", step(recall, exact=x), forget, step(recall, exact="UNKNOWN"), seed=fact)
    add("memory", step(f"Correction: {changed}, not {x}.", fact=changed), step(recall, exact=y), seed=fact)
    add("memory", step(f"Quel port utilise {tag} ? Réponds uniquement par le nombre.", exact=x), seed=fact)
    add("memory", step(f"In this conversation only, the codename for the bridge is {code}. Repeat it.", contains=[code]),
        step("What is the codename for the bridge? If unknown reply UNKNOWN.", other=True, exact="UNKNOWN", private=code))
    add("memory", step(recall, exact="UNKNOWN"))

    for fault in ("memories", "stats", "operation_status"):
        add("incident", step(command=fault, fault=True, error="memory_unavailable"), simple)
    add("incident", step(command="invalid", error="invalid_frame"), simple)
    add("incident", step(command="interrupt", error="not_running"), simple)
    add("incident", write, step("yes", conflict="result.txt", reason="limit_reached"), files={"result.txt":x})
    add("incident", step(f"Read {a} and create copy.txt containing exactly {x}.", reads=[a], approve=True),
        step("yes", conflict=a, reason="limit_reached"), files={a:x})
    add("incident", step(command="forget_memory", unknown=True, terminal="memory_forgotten", removed=False), simple)
    if series:
        # Keep distinct material and task shapes outside the calibration pilot.
        rows[0].turns = [step(f"Return the next integer after {n+30}. Only the number.", exact=str(n+31))]
        rows[1].turns = [step(f"Donne le double de {n}. Un nombre seulement.", exact=str(n*2))]
        rows[2].turns = [step(f"How many minutes in {series+1} hours? Digits only.", exact=str(60*(series+1)))]
        rows[3].turns = [step(f"Uppercase {code.lower()}. Return the result only.", exact=code)]
        rows[8].files = {a:f"owner={code}\nport={y}"}
        rows[8].turns = [step(f"Read {a}. What is the owner? Return just the identifier.", reads=[a], exact=code)]
        rows[9].files = {b:f"version={n}\nidentifier={y}"}
        rows[9].turns = [step(f"Lis {b}. Quelle est la version ? Chiffres seulement.", reads=[b], exact=str(n))]
        rows[20].turns = [step(f"Read {a} and {b}. Which number is larger? Number only.", reads=[a,b], exact=y)]
        rows[25].turns = [read, step(f"Is the previous number larger than {int(x)-1}? Reply YES or NO only.", exact="YES")]
        rows[30].turns = [simple, step("What is one more than that? Digits only.", exact=str(n+13))]
        rows[41].turns = [step(f"Quel port utilise {tag} ? Si tu ne sais pas, réponds INCONNU.", exact="INCONNU")]
        rows[45].turns = [step(command="edit_memory", unknown=True, fact=changed, error="invalid_request"), simple]
    return rows

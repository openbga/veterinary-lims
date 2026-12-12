"""One row per animal for the received specimens. Only read the public frozen copy.

A later specimen, a derived specimen or a reassignment keeps its ordinary detail section.
Never attach a result from a reassigned specimen to its original animal's row.
"""


def _test(test):
    from .display import VALUE_DEMO, moment, panel_of

    details = [f"{test['name']} ({test['code']})"]
    if test.get("panel"):
        details.append(panel_of(test))
    if test["state"] != "reviewed":
        details.append("Pending review" if test["state"] == "pending" else "Cancelled")
        return "\n".join(details)
    for line in test["lines"]:
        value = line["value"]
        if line.get("demo"):
            value = f"{value} ({VALUE_DEMO})"
        if line.get("unit"):
            value = f"{value} {line['unit']}"
        text = f"{line['name']} ({line['code']}) · {value}"
        if line.get("interval"):
            text += f" · Reference interval {line['interval']}"
        if line.get("flag"):
            text += f" · {line['flag']}"
        details.append(text)
        if line.get("note"):
            details.append(line["note"])
    if test.get("comment"):
        details.append(f"Comment · {test['comment']}")
    details.append(f"Reviewed by {test['reviewed_by']} on {moment(test['reviewed_at'])}.")
    return "\n".join(details)


def by_animal(content):
    """Return the table and the specimens listed separately on both pages and PDFs."""
    from .display import animal_name

    rows = []
    covered = set()
    specimens = {s["code"]: s for s in content["specimens"]}
    for animal in content["animals"]:
        if not (receipt := animal.get("receipt")):
            continue
        code = receipt["specimen"]
        specimen = specimens.get(code)
        reference = receipt["reference"]
        if receipt["tube"]:
            reference = f"Tube {reference}"
        if specimen and specimen.get("animal") == animal["place"]:
            text = "\n\n".join(_test(test) for test in specimen["tests"]) or "No tests ordered."
            covered.add(code)
        else:
            text = "Original specimen reassigned. See the specimen details."
        rows.append((reference, animal_name(animal), code, text))
    return rows, [s for s in content["specimens"] if s["code"] not in covered]

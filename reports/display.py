"""How a version's frozen copy reads on the pages: one wording shared by the release page (the
copy a version would hold) and a version's page (the copy it holds), drawn from the copy alone.
The PDF (reports.pdf) prints the same copy with the same wording of times."""

import datetime

from .models import Kind

KIND_TITLES = {Kind.PRELIMINARY: "Preliminary report", Kind.FINAL: "Final report"}
VALUE_DEMO = "demonstration value"
NUMBERS_DEMO = "demonstration values"


def moment(value):
    """An ISO instant of the copy as a report prints it: the laboratory's date and time to the
    second with the offset it was kept with (`2026-12-05 09:12:05 -05:00`), so that two instants
    of a repeated daylight-saving hour never read the same; "" for none."""
    if not value:
        return ""
    parsed = datetime.datetime.fromisoformat(value)
    offset = parsed.strftime("%z")
    return f"{parsed:%Y-%m-%d %H:%M:%S} {offset[:3]}:{offset[3:]}"


def animal_name(animal):
    if animal is None:
        return ""
    return " ".join(part for part in (animal["number"], animal["name"]) if part)


def tests_in(content, state):
    """(specimen code, test) of every test of the copy in `state`, in the report's order."""
    return [
        (specimen["code"], test)
        for specimen in content["specimens"]
        for test in specimen["tests"]
        if test["state"] == state
    ]


def replaces_text(kind, replaced, kinds=None):
    """What a version of `kind` says of the versions it replaces (`replaced`, their codes oldest
    first, and `kinds`, theirs)."""
    if not replaced:
        return "This is the first version of this report."
    kinds = list(kinds or [])
    title = "This final report" if kind == Kind.FINAL else "This version"
    if len(kinds) == len(replaced) and len(set(kinds)) == 1:
        noun = "version" if len(replaced) == 1 else "versions"
        return f"{title} replaces the {kinds[0]} {noun} {', '.join(replaced)}."
    if len(kinds) == len(replaced):
        named = ", ".join(f"{code} ({found})" for code, found in zip(replaced, kinds, strict=True))
        return f"{title} replaces {named}."
    return f"{title} replaces {', '.join(replaced)}."


def shown(content):
    """The copy shaped for a page: times worded, each specimen with its animal's name, each line
    with its demonstration mark, and the rejected specimens, deviation statements and pending
    tests listed apart."""
    animals = {animal["place"]: animal for animal in content["animals"]}
    specimens = []
    for specimen in content["specimens"]:
        tests = []
        for test in specimen["tests"]:
            lines = [{**line, "shown": _value(line)} for line in test.get("lines", [])]
            tests.append({**test, "lines": lines, "reviewed": moment(test.get("reviewed_at"))})
        specimens.append(
            {
                **specimen,
                "animal_name": animal_name(animals.get(specimen["animal"])),
                "received": moment(specimen["received_at"]),
                "tests": tests,
            }
        )
    accession = content["accession"]
    return {
        **content,
        "accession": {**accession, "received": moment(accession["received_at"])},
        "specimens": specimens,
        "rejected": [s for s in specimens if s["decision"] == "rejected"],
        "deviations": [s for s in specimens if s["statement"]],
        "pending": tests_in(content, "pending"),
        "counts": {
            state: len(tests_in(content, state)) for state in ("reviewed", "pending", "cancelled")
        },
        "has_tests": any(specimen["tests"] for specimen in specimens),
    }


def _value(line):
    value = line.get("value", "")
    return f"{value} ({VALUE_DEMO})" if line.get("demo") else value

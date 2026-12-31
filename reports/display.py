"""How a version's frozen copy reads on the pages: one wording shared by the release page (the
copy a version would hold) and a version's page (the copy it holds), drawn from the copy alone.
The PDF (reports.pdf) prints the same copy with the same wording of times."""

import datetime

from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from results.display import NO_INTERVAL_NOTES

from .bulk import by_animal
from .models import DeliveryMethod, Kind

KIND_TITLES = {Kind.PRELIMINARY: "Preliminary report", Kind.FINAL: "Final report"}
# A version's kind as a translated page names it, by its kind and whether it is an amendment: in
# English, the words of ReportVersion.kind_label.
KIND_NAMES = {
    (Kind.PRELIMINARY, False): pgettext_lazy("report kind", "Preliminary"),
    (Kind.FINAL, False): pgettext_lazy("report kind", "Final"),
    (Kind.PRELIMINARY, True): _("Amended (preliminary)"),
    (Kind.FINAL, True): _("Amended (final)"),
}
# The same names by the English words a value of a released copy keeps (reports.earlier).
COPIED_KINDS = {
    f"Amended ({kind.label.lower()})" if amended else kind.label: name
    for (kind, amended), name in KIND_NAMES.items()
}
# How a copy goes to a recipient, as a translated page names it (in English, its own label).
METHOD_NAMES = {
    DeliveryMethod.PORTAL: _("Portal"),
    DeliveryMethod.MAIL: pgettext_lazy("delivery method", "Mail"),
    DeliveryMethod.FAX: pgettext_lazy("delivery method", "Fax"),
}
VALUE_DEMO = "demonstration value"
NUMBERS_DEMO = "demonstration values"
PENDING_NAMED = 3  # how many pending tests a preliminary version's release line names


def kind_name(version):
    """A version's kind as a translated page names it (KIND_NAMES)."""
    return KIND_NAMES[version.kind, bool(version.amendment_id)]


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


def subjects_by_place(content):
    """All copy layouts use places on the accession, never database ids."""
    return {
        row["place"]: row
        for row in (*content["animals"], *content.get("groups", []), *content.get("pools", []))
    }


def specimen_subject(subjects, specimen):
    if "pool" in specimen:
        return f"Pool {subjects[specimen['pool']]['number']}"
    return animal_name(subjects.get(specimen.get("group", specimen.get("animal"))))


def made_from(specimen):
    """What a derived specimen of the copy is and what it was made from (`Aliquot of
    26-000123-1, made 2026-12-09`); "" for a received specimen."""
    if not specimen.get("derived"):
        return ""
    text = f"{specimen['derived']} of {specimen['parent']}"
    return f"{text}, made {specimen['made_on']}" if specimen.get("made_on") else text


def received_deviation(specimen):
    """The deviation statement of a derived specimen's received specimen, as its results print
    it; "" when that specimen was accepted without one."""
    if not specimen.get("received_statement"):
        return ""
    return (
        f"Made from {specimen['received']}, accepted with a deviation: "
        f"{specimen['received_statement']}"
    )


def panel_of(test):
    """The panel a test of the copy was ordered from, as the order shows it; "" for none."""
    if not test.get("panel"):
        return ""
    return f"Panel: {test['panel_name']} ({test['panel']})"


def tests_in(content, state):
    """(specimen code, test) of every test of the copy in `state`, in the report's order."""
    return [
        (specimen["code"], test)
        for specimen in content["specimens"]
        for test in specimen["tests"]
        if test["state"] == state
    ]


def earlier_values(test):
    """The selected values in line order, with no reading of live records."""
    return [value for line in test.get("lines", ()) for value in line.get("earlier", ())]


def pending_summary(content):
    """Explain the pending facts in this copy, including older copies without finding flags."""
    reasons = []
    if tests_in(content, "pending"):
        reasons.append("At least one test is awaiting review.")
    if any(s["decision"] == "pending" for s in content["specimens"]):
        reasons.append("A specimen decision is pending.")
    if any(
        line.get("identification_pending")
        for _, test in tests_in(content, "reviewed")
        for line in test.get("lines", ())
    ):
        reasons.append("A reviewed finding has a pending identification.")
    if any(
        "case" in test and not test["case"]["summary"] for _, test in tests_in(content, "reviewed")
    ):
        reasons.append("A case summary is awaiting pathologist sign-out.")
    return " ".join(reasons)


def subjects(content):
    """(kind, row) of each subject the copy reports on, in place order: "animal", "group" or
    "pool" with its row of the copy. An animal whose specimens were pooled is a pool's member,
    not a subject of its own here: the pool is what was tested. A member that also has a specimen
    of its own with tests is a subject as well, since its own results are reported too."""
    tested_alone = {
        specimen.get("animal")
        for specimen in content["specimens"]
        if "pool" not in specimen and specimen.get("tests")
    }
    pooled = {
        member["animal"] for pool in content.get("pools", ()) for member in pool["members"]
    } - tested_alone
    found = [
        *(("animal", row) for row in content["animals"] if row["place"] not in pooled),
        *(("group", row) for row in content.get("groups", ())),
        *(("pool", row) for row in content.get("pools", ())),
    ]
    return sorted(found, key=lambda pair: pair[1]["place"])


def headline(content):
    """Whom the version reports on, as its page's header names it: {"kind", "row"} for one
    subject; {"count", "noun", "anchor"} for several, the anchor the heading id (on the version's
    page) of the table that lists them; None for none."""
    found = subjects(content)
    if not found:
        return None
    if len(found) == 1:
        kind, row = found[0]
        return {"kind": kind, "row": row}
    kinds = {kind for kind, _row in found}
    if kinds == {"animal"}:
        return {"count": len(found), "noun": "animals", "anchor": "version-animals-heading"}
    noun = "pools" if kinds == {"pool"} else "subjects"
    return {"count": len(found), "noun": noun, "anchor": "version-specimens-heading"}


def _reviewed_lines(content):
    """(specimen code, test, line) of every line of a reviewed test, in the report's order."""
    return [
        (code, test, line)
        for code, test in tests_in(content, "reviewed")
        for line in test.get("lines", ())
    ]


def flagged(content):
    """How many lines of the copy's reviewed tests carry a flag."""
    return sum(1 for _code, _test, line in _reviewed_lines(content) if line.get("flag"))


def without_interval(content):
    """The lines no reference interval applied to for their animal, group or pool, by the note
    the copy kept with them (results.display.judgement_note): one {"specimen", "test", "lines"}
    for each test with any, its lines' names in order."""
    found = []
    for code, test, line in _reviewed_lines(content):
        if line.get("note") not in NO_INTERVAL_NOTES:
            continue
        if not found or found[-1]["test"] is not test:
            found.append({"specimen": code, "test": test, "lines": []})
        found[-1]["lines"].append(line["name"])
    return [{**entry, "test": entry["test"]["name"]} for entry in found]


def pending_text(pending):
    """What a preliminary version's release line says is pending, from the copy's (specimen
    code, test) pairs (tests_in(content, "pending")): the count, then up to PENDING_NAMED test
    names and how many more (`5 tests pending: Fecal flotation, Bile acids, Urinalysis and 2
    more`); "" for none."""
    if not pending:
        return ""
    names = [test["name"] for _code, test in pending[:PENDING_NAMED]]
    count = len(pending)
    text = f"{count} {'test' if count == 1 else 'tests'} pending: {', '.join(names)}"
    if count > PENDING_NAMED:
        text += f" and {count - PENDING_NAMED} more"
    return text


def glance(content):
    """What the version's page sums up before the copy: tests reviewed and pending, lines
    flagged, the lines without a reference interval and what is pending, all from the copy."""
    pending = tests_in(content, "pending")
    return {
        "reviewed": len(tests_in(content, "reviewed")),
        "pending": len(pending),
        "flagged": flagged(content),
        "without_interval": without_interval(content),
        "pending_text": pending_text(pending),
    }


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
    """The copy shaped for a page: times worded, each specimen with its subject's name, each line
    with its demonstration mark, and the rejected specimens, deviation statements and pending
    tests listed apart."""
    subjects = subjects_by_place(content)
    specimens = []
    for specimen in content["specimens"]:
        tests = []
        for test in specimen["tests"]:
            lines = [{**line, "shown": _value(line)} for line in test.get("lines", [])]
            tests.append(
                {
                    **test,
                    "lines": lines,
                    "earlier": earlier_values(test),
                    "reviewed": moment(test.get("reviewed_at")),
                    "summary_signed": moment(
                        (test.get("case", {}).get("summary") or {}).get("signed_at")
                    ),
                    "first_recorded": moment(test.get("case", {}).get("first_recorded_at")),
                    "panel_shown": panel_of(test),
                }
            )
        specimens.append(
            {
                **specimen,
                "animal_name": specimen_subject(subjects, specimen),
                "received_shown": moment(specimen["received_at"]),
                "made_from": made_from(specimen),
                "received_deviation": received_deviation(specimen),
                "tests": tests,
            }
        )
    accession = content["accession"]
    animal_rows, details = by_animal({**content, "specimens": specimens})
    if amendment := content.get("amendment"):
        content = {**content, "amendment": {**amendment, "opened": moment(amendment["opened_at"])}}
    return {
        **content,
        "accession": {**accession, "received": moment(accession["received_at"])},
        "specimens": specimens,
        "animal_rows": animal_rows,
        "detail_specimens": details,
        "rejected": [s for s in specimens if s["decision"] == "rejected"],
        "deviations": [s for s in specimens if s["statement"]],
        "pending": tests_in(content, "pending"),
        "pending_summary": pending_summary(content),
        "counts": {
            state: len(tests_in(content, state)) for state in ("reviewed", "pending", "cancelled")
        },
        "has_tests": any(specimen["tests"] for specimen in specimens),
    }


def _value(line):
    value = line.get("value", "")
    return f"{value} ({VALUE_DEMO})" if line.get("demo") else value

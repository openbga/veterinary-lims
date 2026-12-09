"""Independent review (2026-12-08): the CSV import as untrusted input, and the import's lock order
against single saves under load.

Synthetic data only: invented codes (EX-...) in an invented system ("Example terms").
"""

import csv
import io
import itertools
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError, connections

from terminology import importing, services
from terminology.models import CodeMap

pytestmark = pytest.mark.django_db

SYSTEM = "Example terms"


def file_of(rows, header=importing.NAMES):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode()


# --- Header: bounded work and bounded messages for any file under the size limit ---------------


def test_a_wide_header_under_the_size_limit_is_answered_in_bounded_time():
    """40,000 header cells is an 80 KB file, a 13th of the 1024 KiB limit. Reading it must not
    take seconds: a 1 MiB header of 524,288 cells would otherwise hold a worker for about an hour
    (the duplicate-column check counts every name against every other name)."""
    data = (",".join(["x"] * 40000) + "\r\n").encode()
    started = time.perf_counter()
    preview = importing.parse(data)
    elapsed = time.perf_counter() - started
    assert preview.file_errors
    assert elapsed < 2.0, f"parse took {elapsed:.1f} s for an {len(data) // 1024} KB file"


def test_the_refusal_of_a_wide_header_is_an_ordinary_message():
    """Every refusal is an ordinary message: a header of 20,000 unknown names (a 150 KB file) is
    refused with a message of reasonable length, not one that repeats every name."""
    data = (",".join(f"c{n}" for n in range(20000)) + "\r\n").encode()
    preview = importing.parse(data)
    assert preview.file_errors
    assert sum(len(message) for message in preview.file_errors) < 5000, sum(
        len(message) for message in preview.file_errors
    )


# --- Random and malformed files: messages, never exceptions, nothing written --------------------

PIECES = [
    b",",
    b'"',
    b'""',
    b"\r\n",
    b"\n",
    b"\r",
    b"\x00",
    b"\xff\xfe",
    b"\xfe\xff",
    b"\xef\xbb\xbf",
    "é".encode(),
    b"\xc3",
    b"\xed\xa0\x80",  # an encoded surrogate: not UTF-8
    b"=1+1",
    b"+SUM(A1)",
    b"-2",
    b"@cmd",
    b"\t=x",
    b"species",
    b"breed",
    b"DOG",
    b"DOG/BEAGLE",
    b"Example terms",
    b"EX-1",
    b"2026-01-01",
    b"2026-02-30",
    b"<script>alert(1)</script>",
    ",".join(importing.NAMES).encode(),
]


@pytest.mark.parametrize("seed", range(4))
def test_random_files_are_answered_with_a_preview_never_an_exception(keeper, seed):
    rng = random.Random(seed)
    for _ in range(30):
        data = b"".join(rng.choice(PIECES) for _ in range(rng.randint(0, 80)))
        if rng.random() < 0.5:
            data = ",".join(importing.NAMES).encode() + b"\r\n" + data
        preview = importing.preview_file(actor=keeper, data=data)
        assert isinstance(preview, importing.Preview)
        if preview.token:
            try:
                importing.commit_file(actor=keeper, data=data, token=preview.token)
            except ValidationError:
                pass
    # Whatever was imported is consistent with the rules; nothing half-written.
    for a, b in itertools.combinations(CodeMap.objects.all(), 2):
        if (a.local_kind, a.local_code, a.system.lower()) == (
            b.local_kind,
            b.local_code,
            b.system.lower(),
        ):
            assert not services.overlaps(a, b)


@pytest.mark.parametrize(
    "data",
    [
        b"\xff\xfe" + "kind".encode("utf-16-le") + b"\x00",  # odd length
        b"\xff\xfe" + b"\x00\xd8" + "kind".encode("utf-16-le"),  # a lone surrogate
        b"\xfe\xff\x00k\x00i\x00n",  # odd length, big-endian
        b"\xff\xfe\x00\x00k\x00\x00\x00",  # a UTF-32 byte-order mark
    ],
    ids=["odd-length", "lone-surrogate", "odd-length-be", "utf-32"],
)
def test_broken_utf16_is_a_message(keeper, data):
    preview = importing.preview_file(actor=keeper, data=data)
    assert preview.file_errors and not preview.token


# --- Stress: imports of many keys, single saves, ends and corrections, two sessions of one account


@pytest.mark.django_db(transaction=True)
def test_imports_of_many_keys_and_single_saves_never_deadlock(make_user, day):
    """Four sessions for eight seconds; two of them act for the same account (two tabs). Imports
    name three to six keys each, in random order, so their lock order is the import's own."""
    shared = make_user("keeper-shared", "supervisor")
    actors = [shared, shared, make_user("keeper-b", "supervisor"), make_user("admin-c", "admin")]
    keys = [("species", code, SYSTEM) for code in ("DOG", "CAT", "PIG", "OWL", "EMU", "YAK")]
    keys += [("species", "DOG", "EXAMPLE TERMS"), ("test", "CBC", SYSTEM)]
    deadlocks, unexpected = [], []
    counts = Counter()
    guard = threading.Lock()
    sequence = itertools.count(1)
    stop = time.monotonic() + 8

    def create(actor, rng):
        kind, code, system = rng.choice(keys)
        start = day + timedelta(days=rng.randint(-15, 15))
        services.create_map(
            actor=actor,
            local_kind=kind,
            local_code=code,
            system=system,
            code=f"EX-{next(sequence)}",
            valid_from=start,
            valid_to=start + timedelta(days=rng.randint(1, 6)),
        )

    def change(actor, rng):
        found = list(CodeMap.objects.values_list("pk", "revision"))
        if not found:
            return create(actor, rng)
        pk, revision = rng.choice(found)
        extra = (
            {"valid_to": day + timedelta(days=rng.randint(2, 30))}
            if rng.random() < 0.5
            else {"display": f"Display {next(sequence)}"}
        )
        services.update_map(
            actor=actor, map_id=pk, expected_revision=revision, reason="Review", **extra
        )

    def import_many(actor, rng):
        rows = []
        for kind, code, system in rng.sample(keys, rng.randint(3, 6)):
            start = day + timedelta(days=rng.randint(-15, 15))
            rows.append(
                [
                    kind,
                    code,
                    system,
                    f"EX-{next(sequence)}",
                    "",
                    "",
                    start.isoformat(),
                    (start + timedelta(days=rng.randint(1, 6))).isoformat(),
                    "",
                ]
            )
        data = file_of(rows)
        preview = importing.preview_file(actor=actor, data=data)
        if not preview.token:
            raise ValidationError("no token")
        importing.commit_file(actor=actor, data=data, token=preview.token)

    operations = [create, create, change, import_many, import_many]

    def worker(n):
        rng = random.Random(7000 + n)
        try:
            while time.monotonic() < stop:
                operation = rng.choice(operations)
                try:
                    operation(actors[n], rng)
                except ValidationError:
                    counts["refused"] += 1
                except OperationalError as error:
                    cause = getattr(error, "__cause__", None)
                    with guard:
                        if getattr(cause, "sqlstate", None) == "40P01":
                            deadlocks.append(repr(error))
                        else:
                            unexpected.append(repr(error))
                except Exception as error:  # noqa: BLE001
                    with guard:
                        unexpected.append(f"{operation.__name__}: {error!r}")
                else:
                    with guard:
                        counts[operation.__name__] += 1
        finally:
            connections.close_all()

    with ThreadPoolExecutor(4) as pool:
        for future in [pool.submit(worker, n) for n in range(4)]:
            future.result(120)
    print(f"stress: {dict(counts)}")
    assert not deadlocks, deadlocks[:3]
    assert not unexpected, unexpected[:3]
    assert counts["import_many"] > 0 and counts["create"] > 0, counts
    by_key = {}
    for code_map in CodeMap.objects.all():
        key = (code_map.local_kind, code_map.local_code, code_map.system.lower())
        by_key.setdefault(key, []).append(code_map)
    for found in by_key.values():
        for a, b in itertools.combinations(found, 2):
            assert not services.overlaps(a, b), (a.pk, b.pk)

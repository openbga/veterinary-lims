"""Independent review of species and breeds (candidate 0d848b9), kept as regression tests:
attempts to break authorization, concurrent changes, history, upgrade paths, the moved save_unique
helper and the list page. The review found no defect; its four questions were resolved, and their
tests now assert the resolved behaviour.

Synthetic data only. Each test states what it tries.
"""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import User
from animals.models import Breed, Species
from animals.selectors import offered_breeds, offered_species
from animals.services import (
    BREED_CHANGED,
    SPECIES_CHANGED,
    SPECIES_RETIRED,
    add_breed,
    create_species,
    update_breed,
    update_species,
)
from animals.starter import STARTER_SPECIES
from core.models import AuditEvent

from .conftest import KEEPERS, READERS

SHARED = "synthetic-review-password-only"
ADMIN_ONLY = "separate-review-admin-password"
SETUP_PASSWORD = "a-long-unique-review-passphrase-71"


def urls(species, breed):
    return {
        "list": reverse("animals:species-list"),
        "create": reverse("animals:species-create"),
        "detail": reverse("animals:species-detail", args=[species.pk]),
        "edit": reverse("animals:species-edit", args=[species.pk]),
        "breed-create": reverse("animals:breed-create", args=[species.pk]),
        "breed-edit": reverse("animals:breed-edit", args=[species.pk, breed.pk]),
    }


CHANGE_PAGES = ("create", "edit", "breed-create", "breed-edit")


def posted(species, breed, **changes):
    """A post that every change page would accept from a keeper."""
    return {
        "common_name": "Changed",
        "code": "CHG",
        "scientific_name": "",
        "group": species.group,
        "neutered_sex_values": "on",
        "is_active": "on",
        "name": "Changed breed",
        "expected_revision": 1,
        "reason": "Review",
        **changes,
    }


# 1. Authorization ------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_inactive_supervisor_is_sent_to_sign_in_on_every_page_and_changes_nothing(
    client, make_user, beagle
):
    """An account deactivated after signing in: every direct address, GET and POST, sends it to
    sign in; nothing is written."""
    former = make_user("former-keeper", "supervisor")
    client.force_login(former)
    former.is_active = False
    former.save()
    page = urls(beagle.species, beagle)
    for name, url in page.items():
        response = client.get(url)
        assert response.status_code == 302, name
        assert reverse("account_login") in response["Location"], name
    for name in CHANGE_PAGES:
        assert client.post(page[name], posted(beagle.species, beagle)).status_code == 302, name
    beagle.refresh_from_db()
    assert (beagle.name, beagle.species.common_name) == ("Beagle", "Dog")
    assert Species.objects.count() == 1 and not AuditEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("role", READERS)
def test_each_role_on_each_address(client, make_user, beagle, role):
    """The full matrix: every staff role reads list and page; only keepers open and save the four
    change pages (each POST below is one a keeper's would be accepted)."""
    client.force_login(make_user(f"m-{role}", role))
    page = urls(beagle.species, beagle)
    assert client.get(page["list"]).status_code == 200
    assert client.get(page["detail"]).status_code == 200
    for name in CHANGE_PAGES:
        expected = 200 if role in KEEPERS else 403
        assert client.get(page[name]).status_code == expected, name
    if role in KEEPERS:
        return
    for name in CHANGE_PAGES:
        response = client.post(page[name], posted(beagle.species, beagle))
        assert response.status_code == 403, name
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_a_group_that_is_not_a_role_and_a_staff_flag_give_nothing(client, make_user, beagle):
    odd = make_user("odd", "species_keepers", is_staff=True)  # a group named like a role set
    client.force_login(odd)
    for url in urls(beagle.species, beagle).values():
        assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_a_role_removed_after_the_form_was_drawn_refuses_the_save(client, make_user, beagle):
    keeper = make_user("leaving", "supervisor")
    client.force_login(keeper)
    url = reverse("animals:species-edit", args=[beagle.species.pk])
    assert client.get(url).status_code == 200
    keeper.groups.clear()
    response = client.post(
        url,
        {
            "common_name": "Domestic dog",
            "group": "canine",
            "neutered_sex_values": "on",
            "is_active": "on",
            "expected_revision": 1,
            "reason": "x",
        },
    )
    assert response.status_code == 403
    assert Species.objects.get().common_name == "Dog" and not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_a_breed_cannot_be_reached_or_created_through_an_unknown_species(client, keeper, beagle):
    client.force_login(keeper)
    assert client.get(reverse("animals:breed-create", args=[999999])).status_code == 404
    assert (
        client.post(reverse("animals:breed-create", args=[999999]), {"name": "X"}).status_code
        == 404
    )
    assert client.get(reverse("animals:breed-edit", args=[999999, beagle.pk])).status_code == 404
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_a_post_naming_another_species_does_not_move_or_misplace_a_breed(
    client, keeper, beagle, chicken
):
    """Extra fields in the post (species, species_id) are not read: the URL's species is used and
    a breed stays with its species."""
    client.force_login(keeper)
    dog = beagle.species
    client.post(
        reverse("animals:breed-create", args=[dog.pk]),
        {"name": "Pug", "code": "", "species": chicken.pk, "species_id": chicken.pk},
    )
    assert Breed.objects.get(name="Pug").species == dog
    client.post(
        reverse("animals:breed-edit", args=[dog.pk, beagle.pk]),
        {
            "name": "Beagle",
            "code": "BEA",
            "is_active": "on",
            "expected_revision": 1,
            "reason": "Code",
            "species": chicken.pk,
        },
    )
    beagle.refresh_from_db()
    assert (beagle.species_id, beagle.code) == (dog.pk, "BEA")


@pytest.mark.django_db
def test_services_ignore_species_and_revision_given_as_data(keeper, beagle, chicken):
    """A direct caller cannot move a breed or set a revision through **data."""
    update_breed(
        actor=keeper,
        breed_id=beagle.pk,
        expected_revision=1,
        reason="x",
        name="Beagle Harrier",
        species=chicken,
        species_id=chicken.pk,
        revision=99,
    )
    beagle.refresh_from_db()
    assert (beagle.species.code, beagle.revision) == ("DOG", 2)


@pytest.mark.django_db
def test_a_refused_account_is_refused_before_the_reason_is_checked(make_user, dog, beagle):
    """Review question Q1, resolved: update_species and update_breed check the role before the
    reason, as clients.services does, so a refused account sending a blank reason is refused."""
    tech = make_user("tech", "technologist")
    for actor in (tech, AnonymousUser()):
        with pytest.raises(PermissionDenied):
            update_species(
                actor=actor, species_id=dog.pk, expected_revision=1, reason="", group="other"
            )
        with pytest.raises(PermissionDenied):
            update_breed(actor=actor, breed_id=beagle.pk, expected_revision=1, reason="", name="X")
    assert not AuditEvent.objects.exists()


# 2. State changed between drawing a form and saving it -------------------------------------------


def breed_post(breed, **changes):
    return {
        "name": breed.name,
        "code": breed.code,
        "is_active": "on" if breed.is_active else "",
        "expected_revision": breed.revision,
        "reason": "Review",
        **changes,
    }


@pytest.mark.django_db
def test_a_breed_code_given_meanwhile_refuses_the_older_form_and_keeps_the_given_code(
    client, make_user, keeper, beagle
):
    other = make_user("other-keeper", "supervisor")
    client.force_login(keeper)
    url = reverse("animals:breed-edit", args=[beagle.species.pk, beagle.pk])
    drawn = client.get(url)
    assert not drawn.context["form"].fields["code"].disabled
    stale = breed_post(beagle, code="MINE")
    update_breed(actor=other, breed_id=beagle.pk, expected_revision=1, reason="x", code="THEIRS")
    response = client.post(url, stale)
    assert response.status_code == 200
    assert BREED_CHANGED in response.content.decode()
    beagle.refresh_from_db()
    assert (beagle.code, beagle.revision) == ("THEIRS", 2)


@pytest.mark.django_db
def test_a_species_form_drawn_before_retirement_and_a_new_same_name_species_says_it_changed(
    client, make_user, keeper, dog
):
    other = make_user("other-keeper", "supervisor")
    client.force_login(keeper)
    url = reverse("animals:species-edit", args=[dog.pk])
    client.get(url)
    stale = {
        "common_name": "Dog",
        "scientific_name": "Canis familiaris",
        "group": "canine",
        "neutered_sex_values": "on",
        "is_active": "on",
        "expected_revision": 1,
        "reason": "Spelling",
    }
    update_species(
        actor=other, species_id=dog.pk, expected_revision=1, reason="Merge", is_active=False
    )
    create_species(actor=other, code="K9", common_name="Dog", group="canine")
    body = client.post(url, stale).content.decode()
    assert SPECIES_CHANGED in body
    dog.refresh_from_db()
    assert not dog.is_active and dog.scientific_name == "Canis lupus familiaris"


@pytest.mark.django_db
def test_a_breed_form_drawn_before_its_species_was_retired_cannot_add_or_reactivate(
    client, make_user, keeper, beagle
):
    other = make_user("other-keeper", "supervisor")
    dog = beagle.species
    update_breed(actor=keeper, breed_id=beagle.pk, expected_revision=1, reason="x", is_active=False)
    beagle.refresh_from_db()
    client.force_login(keeper)
    client.get(reverse("animals:breed-create", args=[dog.pk]))
    client.get(reverse("animals:breed-edit", args=[dog.pk, beagle.pk]))
    update_species(actor=other, species_id=dog.pk, expected_revision=1, reason="x", is_active=False)
    added = client.post(reverse("animals:breed-create", args=[dog.pk]), {"name": "Pug", "code": ""})
    assert SPECIES_RETIRED in added.content.decode()
    back = client.post(
        reverse("animals:breed-edit", args=[dog.pk, beagle.pk]), breed_post(beagle, is_active="on")
    )
    assert SPECIES_RETIRED in back.content.decode()
    assert not Breed.objects.filter(name="Pug").exists()
    beagle.refresh_from_db()
    assert not beagle.is_active
    assert list(offered_breeds(dog)) == [] and dog not in offered_species()


def other_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def blocked(future, seconds=0.6):
    time.sleep(seconds)
    return not future.done()


@pytest.mark.django_db(transaction=True)
def test_a_breed_added_while_its_species_is_being_retired_waits_and_is_then_refused(make_user):
    keeper = make_user("keeper-a", "supervisor")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    locked, release = threading.Event(), threading.Event()

    def retire():
        with transaction.atomic():
            update_species(
                actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", is_active=False
            )
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, retire)
        assert locked.wait(15)
        second = other_thread(pool, lambda: add_breed(actor=keeper, species_id=dog.pk, name="Pug"))
        assert blocked(second)
        release.set()
        first.result(15)
        with pytest.raises(ValidationError, match=SPECIES_RETIRED):
            second.result(15)
    assert not Breed.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_retiring_waits_for_a_breed_being_added_and_the_breed_is_then_not_offered(make_user):
    keeper = make_user("keeper-b", "supervisor")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    locked, release = threading.Event(), threading.Event()

    def add():
        with transaction.atomic():
            add_breed(actor=keeper, species_id=dog.pk, name="Pug")
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, add)
        assert locked.wait(15)
        second = other_thread(
            pool,
            lambda: update_species(
                actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", is_active=False
            ),
        )
        assert blocked(second)
        release.set()
        first.result(15)
        second.result(15)
    dog.refresh_from_db()
    assert not dog.is_active and Breed.objects.get().is_active
    assert list(offered_breeds(dog)) == []


@pytest.mark.django_db(transaction=True)
def test_a_breed_reactivated_while_its_species_is_being_retired_waits_and_is_refused(make_user):
    keeper = make_user("keeper-c", "supervisor")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    pug = Breed.objects.create(species=dog, name="Pug", is_active=False)
    locked, release = threading.Event(), threading.Event()

    def retire():
        with transaction.atomic():
            update_species(
                actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", is_active=False
            )
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, retire)
        assert locked.wait(15)
        second = other_thread(
            pool,
            lambda: update_breed(
                actor=keeper, breed_id=pug.pk, expected_revision=1, reason="x", is_active=True
            ),
        )
        assert blocked(second)
        release.set()
        first.result(15)
        with pytest.raises(ValidationError, match=SPECIES_RETIRED):
            second.result(15)
    pug.refresh_from_db()
    assert not pug.is_active


@pytest.mark.django_db(transaction=True)
def test_a_breed_code_given_twice_at_once_keeps_the_first_and_refuses_the_second(make_user):
    keeper = make_user("keeper-d", "supervisor")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    pug = Breed.objects.create(species=dog, name="Pug")
    locked, release = threading.Event(), threading.Event()

    def give(code, hold):
        with transaction.atomic():
            update_breed(actor=keeper, breed_id=pug.pk, expected_revision=1, reason="x", code=code)
            if hold:
                locked.set()
                assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, lambda: give("PG1", True))
        assert locked.wait(15)
        second = other_thread(pool, lambda: give("PG2", False))
        assert blocked(second)
        release.set()
        first.result(15)
        with pytest.raises(ValidationError, match=BREED_CHANGED):
            second.result(15)
    pug.refresh_from_db()
    assert pug.code == "PG1"


@pytest.mark.django_db(transaction=True)
def test_concurrent_species_and_breed_changes_never_deadlock(make_user):
    """Six workers change one species and its breeds at once (renames, retire and reactivate,
    breeds added, renamed, retired and reactivated) for a few seconds. A refusal for a stale
    revision, a retired species or a taken name is expected; a deadlock (40P01) or any other
    database error is not."""
    keepers = [make_user(f"stress-{n}", "supervisor") for n in range(3)]
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    breeds = [Breed.objects.create(species=dog, name=f"Breed {n}") for n in range(4)]
    errors, counts = [], {"ok": 0, "refused": 0}
    lock = threading.Lock()
    stop = time.monotonic() + 6

    def work(seed):
        rng = random.Random(seed)
        actor = keepers[seed % len(keepers)]
        while time.monotonic() < stop:
            choice = rng.randrange(4)
            try:
                if choice == 0:
                    current = Species.objects.get(pk=dog.pk)
                    update_species(
                        actor=actor,
                        species_id=dog.pk,
                        expected_revision=current.revision,
                        reason="x",
                        is_active=not current.is_active,
                    )
                elif choice == 1:
                    add_breed(actor=actor, species_id=dog.pk, name=f"New {seed}-{rng.random()}")
                else:
                    breed = Breed.objects.get(pk=rng.choice(breeds).pk)
                    change = (
                        {"is_active": not breed.is_active}
                        if choice == 2
                        else {"name": f"Breed {breed.pk} {rng.random():.6f}"}
                    )
                    update_breed(
                        actor=actor,
                        breed_id=breed.pk,
                        expected_revision=breed.revision,
                        reason="x",
                        **change,
                    )
                with lock:
                    counts["ok"] += 1
            except ValidationError:
                with lock:
                    counts["refused"] += 1
            except Exception as exc:  # a deadlock or anything unexpected
                with lock:
                    errors.append(repr(exc))
        connections.close_all()

    with ThreadPoolExecutor(max_workers=6) as pool:
        for future in [pool.submit(work, n) for n in range(6)]:
            future.result(60)
    assert errors == []
    assert counts["ok"] > 20
    # Every successful change left one audit event.
    changes = AuditEvent.objects.filter(action__in=["species.updated", "breed.updated"]).count()
    added = AuditEvent.objects.filter(action="breed.created").count()
    assert changes + added == counts["ok"]
    assert added == Breed.objects.count() - len(breeds)


# 3. History and the database rules ---------------------------------------------------------------


@pytest.mark.django_db
def test_raw_sql_merge_and_upsert_cannot_change_a_species_code(dog):
    statements = [
        ("UPDATE animals_species SET code = 'CANINE' WHERE id = %s", [dog.pk]),
        ("UPDATE animals_species SET (code, common_name) = ('K9', 'Dog') WHERE id = %s", [dog.pk]),
        (
            "MERGE INTO animals_species s USING (SELECT %s::bigint AS id) v ON s.id = v.id "
            "WHEN MATCHED THEN UPDATE SET code = 'MERGED'",
            [dog.pk],
        ),
        (
            'INSERT INTO animals_species (code, common_name, scientific_name, "group", '
            "neutered_sex_values, is_active, revision) VALUES ('DOG', 'Hound', '', 'canine', "
            "true, true, 1) ON CONFLICT (code) DO UPDATE SET code = 'UPSERT'",
            [],
        ),
    ]
    for sql, params in statements:
        with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
    dog.refresh_from_db()
    assert dog.code == "DOG"


@pytest.mark.django_db
def test_raw_sql_and_merge_cannot_move_a_breed_or_change_its_given_code(beagle, chicken):
    Breed.objects.filter(pk=beagle.pk).update(code="BEA")
    statements = [
        ("UPDATE animals_breed SET species_id = %s WHERE id = %s", [chicken.pk, beagle.pk]),
        (
            "MERGE INTO animals_breed b USING (SELECT %s::bigint AS id) v ON b.id = v.id "
            "WHEN MATCHED THEN UPDATE SET species_id = %s",
            [beagle.pk, chicken.pk],
        ),
        ("UPDATE animals_breed SET code = lower(code) WHERE id = %s", [beagle.pk]),
    ]
    for sql, params in statements:
        with pytest.raises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
    beagle.refresh_from_db()
    assert (beagle.species_id, beagle.code) == (beagle.species_id, "BEA")
    assert Breed.objects.get(pk=beagle.pk).species.code == "DOG"


@pytest.mark.django_db
def test_a_species_or_breed_cannot_be_deleted_so_its_id_is_never_reused(dog, chicken, beagle):
    """Review question Q2, resolved: the database refuses deleting a species or a breed, by the
    ORM or SQL, so an id and the audit events recorded under it keep naming one record."""
    with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM animals_breed WHERE id = %s", [beagle.pk])
    with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
        Species.objects.filter(pk=chicken.pk).delete()  # no breeds: PROTECT does not apply
    assert Breed.objects.get(pk=beagle.pk).species == dog
    assert Species.objects.filter(pk=chicken.pk).exists()


@pytest.mark.django_db
def test_every_service_change_records_one_attributed_event_with_before_after_and_reason(keeper):
    dog = create_species(actor=keeper, code="dog", common_name="Dog", group="canine")
    pug = add_breed(actor=keeper, species_id=dog.pk, name="Pug")
    update_species(actor=keeper, species_id=dog.pk, expected_revision=1, reason="R1", group="other")
    update_breed(actor=keeper, breed_id=pug.pk, expected_revision=1, reason="R2", code="PG")
    events = list(AuditEvent.objects.order_by("occurred_at"))
    assert [(e.action, e.object_type, e.actor_id) for e in events] == [
        ("species.created", "animals.species", keeper.pk),
        ("breed.created", "animals.breed", keeper.pk),
        ("species.updated", "animals.species", keeper.pk),
        ("breed.updated", "animals.breed", keeper.pk),
    ]
    assert events[2].before["group"] == "canine" and events[2].after["group"] == "other"
    assert events[2].before["revision"] == 1 and events[2].after["revision"] == 2
    assert events[3].before["code"] == "" and events[3].after["code"] == "PG"
    assert [e.reason for e in events[2:]] == ["R1", "R2"]
    # Nothing sensitive: the payloads hold the record's own fields only.
    keys = set().union(*(set(e.after) | set(e.before) for e in events))
    assert keys <= {
        "id", "code", "common_name", "scientific_name", "group", "neutered_sex_values",
        "is_active", "revision", "species", "name",
    }  # fmt: skip


@pytest.mark.django_db
def test_a_failed_audit_write_leaves_no_change(keeper, dog, monkeypatch):
    import animals.services as services

    def broken(**kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(services, "record_event", broken)
    with pytest.raises(RuntimeError):
        update_species(
            actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", group="other"
        )
    with pytest.raises(RuntimeError):
        add_breed(actor=keeper, species_id=dog.pk, name="Pug")
    dog.refresh_from_db()
    assert (dog.group, dog.revision) == ("canine", 1) and not Breed.objects.exists()


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", ADMIN_ONLY)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def animal_state():
    return {
        "species": sorted(
            Species.objects.values_list("code", "common_name", "is_active", "revision")
        ),
        "breeds": sorted(
            Breed.objects.values_list("species__code", "name", "code", "is_active", "revision")
        ),
        "events": sorted(
            AuditEvent.objects.filter(object_type__startswith="animals.").values_list(
                "action", "actor__username", "reason"
            )
        ),
    }


@pytest.mark.django_db
def test_the_seed_on_an_empty_and_on_a_seeded_database_and_reset_demo_with_species(demo_env):
    call_command("seed_demo", verbosity=0)
    seeded = animal_state()
    assert len(seeded["species"]) == len(STARTER_SPECIES) == 17
    # Species and breeds are kept by the supervisor; the demonstration's animals are recorded by
    # client services (animals.seed.ANIMAL_SEED_ACTOR).
    by_kind = {
        action.split(".")[0]: {
            actor
            for kind, actor, _r in seeded["events"]
            if kind.split(".")[0] == action.split(".")[0]
        }
        for action, _actor, _r in seeded["events"]
    }
    assert by_kind["species"] == by_kind["breed"] == {"demo_supervisor"}
    assert by_kind["animal"] == by_kind["animal_identifier"] == {"demo_client_services"}
    retired = [b for b in seeded["breeds"] if not b[3]]
    assert [(b[0], b[1]) for b in retired] == [("DOG", "Lab")]

    call_command("seed_demo", verbosity=0)  # a seeded database: nothing added or changed
    assert animal_state() == seeded

    # A visitor's day: a species retired, a breed given a code, a species added.
    keeper = User.objects.get(username="demo_supervisor")
    dog = Species.objects.get(code="DOG")
    update_species(
        actor=keeper, species_id=dog.pk, expected_revision=1, reason="v", is_active=False
    )
    beagle = Breed.objects.get(species=dog, name="Beagle")
    update_breed(actor=keeper, breed_id=beagle.pk, expected_revision=1, reason="v", code="BGL")
    create_species(actor=keeper, code="YAK", common_name="Yak", group="bovine")

    call_command("reset_demo", interactive=False, verbosity=0)  # TRUNCATE passes the triggers
    assert animal_state() == seeded
    assert Species.objects.order_by("pk").first().pk == 1


# 4. Upgrade paths --------------------------------------------------------------------------------


def first_run_before_this_release(monkeypatch):
    """An installation set up by the previous release: lab, groups, administrator, no species."""
    from accounts import setup as setup_module

    monkeypatch.setattr(setup_module, "SETUP_APPS", ())
    setup_module.setup_lab(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password=SETUP_PASSWORD,
    )
    monkeypatch.undo()


@pytest.mark.django_db
def test_setup_lab_on_an_existing_installation_needs_and_attributes_to_the_administrator(
    monkeypatch,
):
    from accounts.setup import setup_lab

    first_run_before_this_release(monkeypatch)
    assert not Species.objects.exists()
    with pytest.raises(ValidationError, match="--admin-username"):
        setup_lab()
    assert not Species.objects.exists()
    result = setup_lab(username="owner")
    owner = User.objects.get(username="owner")
    assert Species.objects.count() == 17
    events = AuditEvent.objects.filter(action="species.created")
    assert events.count() == 17
    assert {(e.actor_id, e.reason) for e in events} == {(owner.pk, "setup_lab command")}
    assert result.changed
    assert any(line.startswith("Added 17 starter species") for line in result.messages)
    count = AuditEvent.objects.count()
    again = setup_lab()  # nothing pending: no administrator needed, nothing written
    assert not again.changed and AuditEvent.objects.count() == count


@pytest.mark.django_db
def test_setup_lab_never_changes_a_renamed_or_retired_starter_or_one_kept_under_own_code(
    monkeypatch,
):
    from accounts.setup import setup_lab

    first_run_before_this_release(monkeypatch)
    owner = User.objects.get(username="owner")
    keeper = owner  # admin does the supervisor's work
    create_species(actor=keeper, code="K9", common_name="dog", group="canine")
    setup_lab(username="owner")
    assert not Species.objects.filter(code="DOG").exists()  # kept under the lab's own code
    cat = Species.objects.get(code="CAT")
    update_species(
        actor=keeper, species_id=cat.pk, expected_revision=1, reason="x", common_name="Domestic cat"
    )
    horse = Species.objects.get(code="HORSE")
    update_species(
        actor=keeper, species_id=horse.pk, expected_revision=1, reason="x", is_active=False
    )
    before = sorted(Species.objects.values_list("code", "common_name", "is_active", "revision"))
    setup_lab(username="owner")
    setup_lab()
    assert (
        sorted(Species.objects.values_list("code", "common_name", "is_active", "revision"))
        == before
    )


@pytest.mark.django_db
def test_setup_lab_does_not_add_a_starter_whose_name_the_lab_retired_under_its_own_code(
    monkeypatch,
):
    """Review question Q3, resolved: a laboratory that keeps 'Dog' under its own code K9 and has
    retired it gets no new 'Dog' from setup_lab: a kept name, active or retired, blocks a
    starter."""
    from accounts.setup import setup_lab

    first_run_before_this_release(monkeypatch)
    owner = User.objects.get(username="owner")
    k9 = create_species(actor=owner, code="K9", common_name="Dog", group="canine")
    update_species(
        actor=owner, species_id=k9.pk, expected_revision=1, reason="Not received", is_active=False
    )
    setup_lab(username="owner")
    assert not Species.objects.filter(code="DOG").exists()
    assert not Species.objects.get(code="K9").is_active


@pytest.mark.django_db
def test_setup_lab_skips_a_starter_taken_meanwhile_with_a_warning(monkeypatch):
    """A starter whose code another change takes between setup's reading and its insert is skipped
    with a warning, and setup's transaction goes on."""
    import animals.setup as services
    from accounts.setup import setup_lab

    first_run_before_this_release(monkeypatch)
    original = services.new_species

    def racing(**row):
        if row["code"] == "CAT":
            Species.objects.create(code="CAT", common_name="Kitty", group="feline")
        return original(**row)

    monkeypatch.setattr(services, "new_species", racing)
    result = setup_lab(username="owner")
    assert Species.objects.count() == 17
    assert Species.objects.get(code="CAT").common_name == "Kitty"
    assert any("Cat was not added" in warning for warning in result.warnings)


# 5. The moved save_unique helper -----------------------------------------------------------------


def old_save_unique(obj):
    """clients/services.py _save_unique as it was at 1fc9579."""
    try:
        with transaction.atomic():
            obj.save()
    except IntegrityError as error:
        name = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
        for constraint in type(obj)._meta.constraints:
            if name is not None and constraint.name == name:
                raise ValidationError(constraint.get_violation_error_message()) from error
        raise


def outcome(function, obj):
    try:
        function(obj)
    except ValidationError as exc:
        return ("ValidationError", exc.messages)
    except IntegrityError as exc:
        return ("IntegrityError", type(exc.__cause__).__name__)
    obj.delete()
    return ("saved", None)


@pytest.mark.django_db
def test_save_unique_behaves_for_client_records_exactly_as_before():
    from clients.models import Client, ClientSite
    from core.constraints import save_unique

    taken = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    ClientSite.objects.create(client=taken, name="Main", code="MAIN")
    cases = [
        lambda: Client(name="Twin", account_number="EXCLIN"),  # partial unique constraint
        lambda: Client(name="Fresh", account_number="FRESH"),  # saves
        lambda: ClientSite(client=taken, name="Other", code="main"),  # expression constraint
        lambda: Client(name=None, account_number="NULLNAME"),  # NOT NULL: not a constraint
    ]
    for make in cases:
        assert outcome(old_save_unique, make()) == outcome(save_unique, make())
    # An organization made its own parent: the check constraint's message, as before.
    for function in (old_save_unique, save_unique):
        taken.parent_id = taken.pk
        assert outcome(function, taken)[0] == "ValidationError"
        taken.refresh_from_db()


# 7. The list page --------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_breed_search_lists_each_species_once_with_a_true_count_in_every_sort(client, keeper):
    for code, name, breeds in (
        ("DOG", "Dog", ("Basset Hound", "Bloodhound", "Afghan Hound")),
        ("FOX", "Fox", ("Hound fox",)),
        ("CAT", "Cat", ("Siamese",)),
    ):
        species = Species.objects.create(code=code, common_name=name, group="other")
        for breed in breeds:
            Breed.objects.create(species=species, name=breed)
    client.force_login(keeper)
    url = reverse("animals:species-list")
    for sort in ("common_name", "code", "scientific_name", "group", "neutered_sex_values",
                 "breeds", "is_active"):  # fmt: skip
        for direction in ("", "-"):
            response = client.get(url, {"q": "hound", "sort": direction + sort})
            assert response.status_code == 200, sort
            page = response.context["page_obj"]
            codes = [species.code for species in page]
            assert sorted(codes) == ["DOG", "FOX"], (sort, codes)
            assert page.paginator.count == 2, sort
            counts = {species.code: species.active_breeds for species in page}
            assert counts == {"DOG": 3, "FOX": 1}, sort


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params", [{"group": "dragons"}, {"active": "maybe"}, {"group": "canine", "active": "x"}]
)
def test_an_invalid_filter_shows_no_rows(client, keeper, dog, chicken, params):
    client.force_login(keeper)
    response = client.get(reverse("animals:species-list"), params)
    assert response.status_code == 200
    assert list(response.context["page_obj"]) == []
    assert response.context["filter_form"].errors


@pytest.mark.django_db
def test_a_breed_search_keeps_its_query_count_with_many_matching_species(client, keeper):
    def make(start, stop):
        for number in range(start, stop):
            species = Species.objects.create(
                code=f"S{number}", common_name=f"Species {number}", group="other"
            )
            Breed.objects.create(species=species, name="Example hound")
            Breed.objects.create(species=species, name="Other hound")

    client.force_login(keeper)
    url = reverse("animals:species-list")
    make(0, 3)
    client.get(url, {"per_page": 50, "q": "hound"})
    with CaptureQueriesContext(connection) as few:
        client.get(url, {"per_page": 50, "q": "hound"})
    make(3, 60)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 50, "q": "hound"})
    assert len(response.context["page_obj"]) == 50
    assert response.context["page_obj"].paginator.count == 60
    assert len(many) == len(few)


@pytest.mark.django_db
def test_the_species_page_keeps_its_query_count_with_many_breeds_and_changes(client, keeper, dog):
    client.force_login(keeper)
    url = reverse("animals:species-detail", args=[dog.pk])
    add_breed(actor=keeper, species_id=dog.pk, name="Breed 0")
    client.get(url)
    with CaptureQueriesContext(connection) as few:
        client.get(url)
    for number in range(1, 40):
        breed = add_breed(actor=keeper, species_id=dog.pk, name=f"Breed {number}")
        update_breed(
            actor=keeper, breed_id=breed.pk, expected_revision=1, reason="x", code=f"B{number}"
        )
    for number in range(10):
        update_species(
            actor=keeper,
            species_id=dog.pk,
            expected_revision=number + 1,
            reason=f"r{number}",
            scientific_name=f"Name {number}",
        )
    with CaptureQueriesContext(connection) as many:
        assert client.get(url).status_code == 200
    assert len(many) == len(few)


@pytest.mark.django_db
def test_the_breed_edit_address_with_breed_zero_is_not_found(client, keeper, dog):
    """Review question Q4, resolved: /species/<pk>/breeds/0/ is the breed-edit route with id 0,
    which names no breed: not found, and a POST there adds nothing."""
    client.force_login(keeper)
    url = reverse("animals:breed-edit", args=[dog.pk, 0])
    assert client.get(url).status_code == 404
    assert client.post(url, {"name": "Pug", "code": ""}).status_code == 404
    assert not Breed.objects.exists()


@pytest.mark.django_db
def test_a_refused_account_learns_nothing_about_which_records_exist(client, make_user, dog):
    """A non-keeper gets 403 on change pages whether or not the species or breed exists; a
    service call for a missing breed is refused before the breed is read."""
    tech = make_user("tech", "technologist")
    client.force_login(tech)
    for url in (
        reverse("animals:species-edit", args=[dog.pk]),
        reverse("animals:species-edit", args=[999999]),
        reverse("animals:breed-create", args=[999999]),
        reverse("animals:breed-edit", args=[999999, 999999]),
    ):
        assert client.get(url).status_code == 403, url
    with pytest.raises(PermissionDenied):
        update_breed(actor=tech, breed_id=999999, expected_revision=1, reason="x", name="X")
    with pytest.raises(PermissionDenied):
        add_breed(actor=tech, species_id=999999, name="X")

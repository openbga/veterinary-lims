"""Demo seed ownership, baseline records and published permissions."""

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import User
from clients.models import Client, ClientContact, ClientSite
from clients.services import set_portal_access
from core import demo
from core.management.commands import reset_demo, seed_demo
from core.models import Announcement, Lab

pytestmark = pytest.mark.django_db

SHARED = "Synthetic-shared-fixture"


def check():
    reset_demo.Command()._require_demo_laboratory()


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture")


def refused_announcement(captured_name):
    with pytest.raises(CommandError, match="REFUSING TO PUBLISH") as refused:
        call_command("seed_demo", announce_accounts=True, verbosity=0)
    assert not Announcement.objects.exists()
    assert captured_name in str(refused.value)
    return str(refused.value)


# the seal needs an empty start


def test_seed_cannot_turn_unrelated_accounts_into_reset_eligible_data(demo_env, capsys):
    account = User.objects.create_user("unrelated_fixture", email="fixture@example.invalid")
    assert not Lab.objects.exists()
    with pytest.raises(CommandError):
        check()
    call_command("seed_demo", verbosity=0)
    assert "without its seal" in capsys.readouterr().err
    assert User.objects.filter(pk=account.pk).exists()
    assert not demo.is_sealed(Lab.objects.get())
    with pytest.raises(CommandError, match="not created by the demonstration seed"):
        check()
    with pytest.raises(CommandError, match="not created by the demonstration seed"):
        call_command("seed_demo", announce_accounts=True, verbosity=0)


def test_seed_on_other_leftover_records_is_not_sealed(demo_env):
    Group.objects.create(name="synthetic-leftover-group")
    call_command("seed_demo", verbosity=0)
    assert not demo.is_sealed(Lab.objects.get())


def test_seed_on_an_empty_database_is_sealed_and_says_nothing(demo_env, capsys):
    call_command("seed_demo", verbosity=0)
    assert demo.is_sealed(Lab.objects.get())
    assert capsys.readouterr().err == ""
    check()


# starter rows count only as the migration made them


def test_this_release_has_one_migration_starter_row_the_label_size():
    (size,) = demo.migration_starters()
    assert (size._meta.label, size.pk, size.revision) == ("labels.LabelSettings", 1, 1)
    assert demo.nonempty_tables() == []


@pytest.fixture
def starter(monkeypatch):
    """A starter row, as a migration that created one would have left it."""
    row = Client(name="Synthetic starter", account_number="STARTER")
    release = demo.migration_starters()  # the label size row stays a starter
    monkeypatch.setattr(
        demo,
        "migration_starters",
        lambda: (*release, Client(name="Synthetic starter", account_number="STARTER")),
    )
    row.save()
    return row


def test_a_starter_row_as_the_migration_made_it_counts_as_empty(starter):
    assert demo.nonempty_tables() == []
    check()


def test_a_changed_starter_row_is_business_data(starter):
    Client.objects.filter(pk=starter.pk).update(name="Synthetic renamed")
    assert demo.nonempty_tables() == ["clients_client"]
    with pytest.raises(CommandError, match="clients_client"):
        check()


def test_an_extra_row_beside_the_starter_is_business_data(starter):
    Client.objects.create(name="Synthetic added", account_number="ADDED")
    assert demo.nonempty_tables() == ["clients_client"]


def test_removed_starter_rows_still_count_as_empty(starter):
    Client.objects.all().delete()
    assert demo.nonempty_tables() == []


# everything that decides what an announced account can read


def test_announcement_checks_advertised_portal_sites(demo_env):
    call_command("seed_demo", verbosity=0)
    user = User.objects.get(username="demo_client_farm")
    grant = user.portal_access
    set_portal_access(
        actor=User.objects.get(username="demo_admin"),
        user_id=user.pk,
        expected_client_id=user.client_id,
        expected_revision=grant.revision,
        contact=grant.contact,
        whole_organization=True,
        reason="Synthetic scope change",
    )
    message = refused_announcement("demo_client_farm")
    assert "portal" in message


def test_announcement_checks_another_site_and_contact(demo_env):
    call_command("seed_demo", verbosity=0)
    user = User.objects.get(username="demo_client_farm")
    grant = user.portal_access
    others = ClientSite.objects.filter(client_id=user.client_id).exclude(
        pk__in=grant.sites.values("pk")
    )
    contact = (
        ClientContact.objects.filter(client_id=user.client_id).exclude(pk=grant.contact_id).first()
    )
    assert others.exists() and contact is not None
    set_portal_access(
        actor=User.objects.get(username="demo_admin"),
        user_id=user.pk,
        expected_client_id=user.client_id,
        expected_revision=grant.revision,
        contact=contact,
        whole_organization=False,
        sites=[*grant.sites.all(), others.first()],
        reason="Synthetic scope change",
    )
    refused_announcement("demo_client_farm")


def test_announcement_checks_a_staff_account_given_another_role(demo_env):
    call_command("seed_demo", verbosity=0)
    user = User.objects.get(username="demo_technologist")
    user.groups.add(Group.objects.get(name="client_services"))
    message = refused_announcement("demo_technologist")
    assert "client_services" in message


def test_announced_authority_is_derived_from_the_seed():
    farm = seed_demo.seeded_authority("demo_client_farm")
    assert farm["portal"] == ("EXDAIRY", "herd@dairy.example.invalid", frozenset({"NORTH"}))
    assert farm["roles"] == set() and farm["capabilities"] == set()
    assert seed_demo.seeded_authority("demo_client")["portal"] == (
        "EXCAH",
        "manager@cah.example.invalid",
        None,
    )
    assert seed_demo.seeded_authority("demo_technologist") == {
        "roles": {"technologist"},
        "capabilities": set(),
        "portal": None,
    }
    assert seed_demo.seeded_authority("demo_supervisor")["roles"] == {"supervisor"}
    # The independent review item: the supervisor and the pathologist review results, nobody else
    # is announced with a capability.
    for name, _ in seed_demo.ANNOUNCED_ACCOUNTS:
        expected = {"review_results"} if name in ("demo_supervisor", "demo_pathologist") else set()
        assert seed_demo.seeded_authority(name)["capabilities"] == expected


def test_announced_reach_is_derived_from_the_seed(demo_env):
    call_command("seed_demo", verbosity=0)
    assert seed_demo.seeded_reach("demo_supervisor") == {
        "manages client organizations": True,
        "keeps species and breeds": True,
        "records animals": True,
        "receives accessions": True,
        "records specimens": True,
        "keeps turnaround settings": True,
        "enters results": True,
        "reviews results": True,
    }
    assert seed_demo.seeded_reach("demo_client_services") == {
        "manages client organizations": True,
        "keeps species and breeds": False,
        "records animals": True,
        "receives accessions": True,
        "records specimens": True,
        "keeps turnaround settings": False,
        "enters results": False,
        "reviews results": False,
    }
    assert seed_demo.seeded_reach("demo_technologist") == {
        "manages client organizations": False,
        "keeps species and breeds": False,
        "records animals": True,
        "receives accessions": False,
        "records specimens": True,
        "keeps turnaround settings": False,
        "enters results": True,
        "reviews results": False,
    }
    for name, enters in (("demo_pathologist", True), ("demo_billing", False)):
        assert seed_demo.seeded_reach(name) == {
            "manages client organizations": False,
            "keeps species and breeds": False,
            "records animals": False,
            "receives accessions": False,
            "records specimens": False,
            "keeps turnaround settings": False,
            "enters results": enters,
            "reviews results": enters,  # the pathologist holds the capability; billing does not
        }
    assert seed_demo.seeded_reach("demo_client_farm") == {
        "organizations": {"EXDAIRY"},
        "sites": frozenset({"NORTH"}),
    }
    # A whole-organization grant reaches every active site of its organization.
    assert seed_demo.seeded_reach("demo_client") == {
        "organizations": {"EXCAH"},
        "sites": frozenset({"MAIN", "EAST"}),
    }


def test_the_clean_seed_holds_exactly_what_it_announces(demo_env):
    call_command("seed_demo", announce_accounts=True, verbosity=0)
    for name, _ in seed_demo.ANNOUNCED_ACCOUNTS:
        user = User.objects.get(username=name)
        assert seed_demo.held_authority(user) == seed_demo.seeded_authority(name)
    assert Announcement.objects.exists()

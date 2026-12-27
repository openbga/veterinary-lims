"""One synthetic portal reader and issued documents on the browser suite's fresh demo."""

from invoice_examples import invoice_examples

from accounts.models import User
from clients.models import Responsibility
from clients.services import add_contact, set_portal_access

READER = "demo_client_invoices"


def portal_invoice_examples(password):
    example = invoice_examples()
    invoice_reader(example.payer, password)
    return example


def invoice_reader(payer, password):
    """A portal account that may read the payer's invoices, linked to its Billing contact."""
    actor = User.objects.get(username="demo_client_services")
    account = User.objects.create_user(
        READER,
        "accounts@payer.example.invalid",
        password,
        first_name="Demo",
        last_name="Billing contact",
        client=payer,
    )
    contact = payer.contacts.filter(
        is_active=True, responsibilities__contains=[Responsibility.BILLING]
    ).first()
    if contact is None:
        contact = add_contact(
            actor=actor,
            client_id=payer.pk,
            name="Example Billing contact",
            email=account.email,
            responsibilities=[Responsibility.BILLING],
        )
    set_portal_access(
        actor=actor,
        user_id=account.pk,
        contact=contact,
        expected_client_id=payer.pk,
        whole_organization=True,
    )

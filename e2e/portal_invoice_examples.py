"""One synthetic portal reader and issued documents on the browser suite's fresh demo."""

from invoice_examples import invoice_examples

from accounts.models import User
from clients.models import Responsibility
from clients.services import add_contact, set_portal_access

READER = "demo_client_invoices"


def portal_invoice_examples(password):
    example = invoice_examples()
    actor = User.objects.get(username="demo_client_services")
    account = User.objects.create_user(
        READER,
        "accounts@payer.example.invalid",
        password,
        first_name="Demo",
        last_name="Billing contact",
        client=example.payer,
    )
    contact = example.payer.contacts.filter(
        is_active=True, responsibilities__contains=[Responsibility.BILLING]
    ).first()
    if contact is None:
        contact = add_contact(
            actor=actor,
            client_id=example.payer.pk,
            name="Example Billing contact",
            email=account.email,
            responsibilities=[Responsibility.BILLING],
        )
    set_portal_access(
        actor=actor,
        user_id=account.pk,
        contact=contact,
        expected_client_id=example.payer.pk,
        whole_organization=True,
    )
    return example

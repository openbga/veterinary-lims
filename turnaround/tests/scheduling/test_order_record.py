"""The order record keeps its due date visible after completion."""

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from turnaround.services import save_target


@pytest.mark.django_db
def test_order_record_shows_current_deadline_for_open_and_finished_orders(
    client, cs, sup, chem, specimen
):
    (order,) = place(cs, specimen, chem)
    client.force_login(cs)
    url = reverse("accessions:order-detail", args=[order.pk])

    def order_facts():
        response = client.get(url)
        assert response.status_code == 200
        facts = response.content.decode().split('id="order-heading"', 1)[1].split("</dl>", 1)[0]
        return response.context["deadline"], facts

    deadline, facts = order_facts()
    assert deadline.due_day is None and "No target" in facts
    save_target(actor=sup, test_code=order.test_code, business_days=1, expected_revision=0)
    for status in (OrderStatus.ORDERED, OrderStatus.COMPLETE):
        OrderedTest.objects.filter(pk=order.pk).update(status=status)
        deadline, facts = order_facts()
        assert f'<time datetime="{deadline.due_day.isoformat()}">' in facts
        assert "1 business day" in facts
        assert "Demonstration target" not in facts

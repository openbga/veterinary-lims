"""Independent review of results: each review of an order (Review) and each time an order is
marked complete (OrderCompletion). Their database rules, and the lock of a reviewed order, are in
0004.

The completions of orders complete before this migration are taken from the audit trail: the
event results.services.complete_order recorded (who and when). An order with no such event (none
written through the application) gets none, and the review queue says its time is not recorded.

Reversing this migration is refused while a review or a completion is kept (GUARD).
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def completions_from_history(apps, schema_editor):
    """An OrderCompletion for each order complete now, from its latest completion event."""
    OrderedTest = apps.get_model("accessions", "OrderedTest")
    AuditEvent = apps.get_model("core", "AuditEvent")
    OrderCompletion = apps.get_model("results", "OrderCompletion")
    complete = OrderedTest.objects.filter(status="complete").values_list("pk", flat=True)
    for pk in complete.order_by("pk").iterator():
        event = (
            AuditEvent.objects.filter(
                object_type="accessions.orderedtest",
                object_id=str(pk),
                action="orderedtest.completed",
            )
            .order_by("-occurred_at", "-pk")
            .first()
        )
        if event is not None:
            OrderCompletion.objects.create(
                order_id=pk,
                number=1,
                completed_at=event.occurred_at,
                completed_by_id=event.actor_id,
            )


# Refuse the reverse while a review or a completion is kept. First hold both tables, then look.
# Plain SQL, self-contained; the last operation, so the first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE results_review, results_ordercompletion IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_review)
        OR EXISTS (SELECT 1 FROM results_ordercompletion)
        OR EXISTS (
            SELECT 1 FROM core_auditevent
            WHERE object_type IN ('results.review', 'results.ordercompletion')
        )
    THEN
        RAISE EXCEPTION 'Reviews of results or completions of orders exist: this migration is not '
            'reversed while they are kept. Nothing of the results app was changed; a migration of '
            'another app unapplied before this refusal is applied again by running '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0006_ordered_test_database_rules"),
        ("core", "0001_initial"),
        ("results", "0002_result_database_rules"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderCompletion",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveIntegerField(editable=False)),
                (
                    "completed_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "completed_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="completions",
                        to="accessions.orderedtest",
                    ),
                ),
            ],
            options={
                "verbose_name": "order completion",
                "ordering": ["order", "number"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("order", "number"), name="ordercompletion_number"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("number__gte", 1)),
                        name="ordercompletion_number_positive",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Review",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveIntegerField(editable=False)),
                (
                    "decision",
                    models.CharField(
                        choices=[("accepted", "Accepted"), ("returned", "Returned to the entrant")],
                        editable=False,
                        max_length=20,
                    ),
                ),
                (
                    "reason",
                    models.TextField(
                        blank=True,
                        editable=False,
                        help_text="Required to return the order to the entrant. Do not repeat a person's name or contact details here; it is kept in the order's history.",
                        verbose_name="Reason for returning",
                    ),
                ),
                ("order_revision", models.PositiveIntegerField(editable=False)),
                (
                    "reviewed_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "order",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reviews",
                        to="accessions.orderedtest",
                    ),
                ),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "review",
                "ordering": ["order", "number"],
                "indexes": [
                    models.Index(fields=["reviewed_by", "order"], name="review_reviewer_idx")
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("order", "number"), name="review_order_number"),
                    models.CheckConstraint(
                        condition=models.Q(("number__gte", 1), ("order_revision__gte", 1)),
                        name="review_numbers_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("decision__in", ["accepted", "returned"])),
                        name="review_decision_value",
                        violation_error_message="A review accepts the order or returns it.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("decision", "accepted"), ("reason", "")),
                            models.Q(
                                ("decision", "returned"),
                                (
                                    "reason__regex",
                                    "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                                ),
                            ),
                            _connector="OR",
                        ),
                        name="review_reason_for_return",
                        violation_error_message="A returned order says why; an accepted one gives no reason.",
                    ),
                ],
            },
        ),
        migrations.RunPython(completions_from_history, migrations.RunPython.noop),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]

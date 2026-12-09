from django.urls import reverse


def test_pages_render(client, make_user, add, accession, leaked):
    sup = make_user("sup2", "supervisor")
    client.force_login(sup)
    specimen = add()
    for url in (
        reverse("accessions:detail", args=[accession.pk]),
        reverse("accessions:specimen-add", args=[accession.pk]),
        reverse("accessions:specimen-detail", args=[specimen.pk]),
        reverse("accessions:specimen-decide", args=[specimen.pk]),
        reverse("accessions:specimen-correct", args=[specimen.pk]),
        reverse("accessions:rejection-reason-list"),
        reverse("accessions:rejection-reason-create"),
        reverse("accessions:rejection-reason-detail", args=[leaked.pk]),
        reverse("accessions:rejection-reason-edit", args=[leaked.pk]),
    ):
        response = client.get(url)
        assert response.status_code == 200, (url, response.content[:2000])


def test_add_form_posts(client, cs, accession, subject, serum, leaked):
    import re

    from accessions.models import Specimen

    client.force_login(cs)
    url = reverse("accessions:specimen-add", args=[accession.pk])
    page = client.get(url).content.decode()
    shown = re.search(r'name="shown" value="([^"]+)"', page).group(1)
    response = client.post(
        url,
        {
            "subject": subject.pk,
            "specimen_type": serum.pk,
            "containers": "2",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "warm",
            "container_problems": ["leaked"],
            "decision": "rejected",
            "deviation": "typed but not for this decision",
            "rejection_reason": leaked.pk,
            "rejection_note": "Empty on arrival.",
            "shown": shown,
        },
    )
    assert response.status_code == 302, response.content.decode()[:3000]
    specimen = Specimen.objects.get()
    assert specimen.decision == "rejected"
    assert specimen.collected_on is None
    assert specimen.deviation == ""

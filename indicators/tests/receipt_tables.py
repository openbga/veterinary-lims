"""Read the receipt rows that moved from the dashboard to Laboratory indicators.

Keep the original cross-checks against the separately filtered Specimens list,
including dates, reasons, corrections, cancelled accessions and derived specimens.
"""

from urllib.parse import parse_qs, urlsplit

from django.urls import reverse


def receipt_tables(response):
    assert response.status_code == 200
    panels = {panel["key"]: panel for panel in response.context["panels"]}
    rejected = panels["rejected"]
    deviation = panels["deviation"]
    months = []
    for i, column in enumerate(response.context["columns"]):
        month = {"first": column.first, "last": column.last, "reasons": column.reasons()}
        for key, row in (
            ("decided", rejected["rows"][1]),
            ("rejected", rejected["rows"][0]),
            ("deviation", deviation["rows"][0]),
        ):
            cell = row["cells"][i]
            month[key] = cell["value"]
            month[f"{key}_url"] = cell["url"]
        assert rejected["rows"][1] == deviation["rows"][1]
        month["rejected_share"] = rejected["rows"][2]["cells"][i]["value"]
        month["deviation_share"] = deviation["rows"][2]["cells"][i]["value"]
        months.append(month)
    return {
        "current": months[-1],
        "previous": months[-2],
        "months": months[:-1],
        "chart": rejected["chart"],
    }


def linked_specimens(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    assert response.context["family"] == "specimens"
    page = response.context["page_obj"]
    return page.paginator.count, {row["record_id"] for row in page}


def check_live_list(client, url, filters):
    """Compare live indicator rows against the same filters on the Specimens list."""
    query = {"through": filters["decided_to"]}
    if "reason" in filters:
        from accessions.specimen_models import RejectionReason

        query["reason"] = [RejectionReason.objects.get(pk=filters["reason"][0]).code]
    assert parse_qs(urlsplit(url).query) == query
    assert urlsplit(url).path == reverse(
        "indicators:records",
        args=[filters["decided_from"][0][:7], filters.get("decision", ["decisions"])[0]],
    )
    response = client.get(reverse("accessions:specimen-list"), filters)
    assert response.status_code == 200
    assert not response.context["filter_form"].errors
    page = response.context["page_obj"]
    assert linked_specimens(client, url) == (page.paginator.count, {row.pk for row in page})

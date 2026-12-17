"""Copy current membership into a version, in external record order, without private IDs."""

from django.db.models import Prefetch

from accessions.pool_models import PoolMember, PoolRevision


def copy_pools(accession, subjects):
    if not any(s.is_pool for s in subjects):
        return []
    latest = (
        PoolRevision.objects.filter(pool__accession=accession)
        .select_related("pool__subject__species")
        .prefetch_related(
            Prefetch(
                "members",
                queryset=PoolMember.objects.select_related(
                    "subject__animal", "subject__bulk_row", "specimen"
                ),
                to_attr="rows",
            )
        )
        .order_by("pool_id", "-number")
        .distinct("pool_id")
    )
    return [
        {
            "place": revision.pool.subject.sequence,
            "number": revision.pool.reference,
            "species": revision.pool.subject.species_name,
            "revision": revision.number,
            "members": [_member(m) for m in revision.rows],
        }
        for revision in sorted(latest, key=lambda r: r.pool.subject.sequence)
    ]


def _member(member):
    result = {
        "specimen": member.specimen.display_code,
        "animal": member.subject.sequence,
        "number": member.subject.number,
    }
    if row := member.receipt_row:
        result["reference"] = row.reference
        result["tube"] = row.is_tube
    return result

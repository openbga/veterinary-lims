from accessions.specimen_models import Decision


def test_add_decide_correct(add, accession, tech, cs, leaked):
    from accessions.specimens import correct_specimen, decide_specimen

    first = add()
    second = add(actor=tech, decision="accepted")
    assert first.code == f"{accession.number}-1"
    assert second.code == f"{accession.number}-2"
    decided = decide_specimen(
        actor=tech,
        specimen_id=first.pk,
        expected_revision=1,
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Cup empty on arrival.",
    )
    assert decided.decision == Decision.REJECTED
    corrected = correct_specimen(
        actor=cs,
        specimen_id=second.pk,
        expected_revision=1,
        reason="Haemolysis seen at the bench",
        decision="deviation",
        deviation="Moderately haemolysed.",
        client_consulted=True,
        client_asked=True,
        report_statement="Potassium and LDH may read high.",
    )
    assert corrected.decision == Decision.DEVIATION

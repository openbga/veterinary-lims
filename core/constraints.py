"""Saving a record whose unique values another change may take at the same moment."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction


def save_unique(obj):
    """Save `obj`; a unique value taken by another change meanwhile (a write that did not wait
    for whatever lock the caller holds) is refused with the constraint's own message, as the
    form's validation would refuse it, not as a database error, even if that change has let it go
    again by then. Inside a savepoint, so the caller's transaction goes on after a refusal."""
    try:
        with transaction.atomic():
            obj.save()
    except IntegrityError as error:
        name = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
        for constraint in type(obj)._meta.constraints:
            if name is not None and constraint.name == name:
                raise ValidationError(constraint.get_violation_error_message()) from error
        for field in type(obj)._meta.fields:
            if field.unique and name is not None and name.endswith(f"_{field.column}_key"):
                raise ValidationError(
                    {
                        field.name: field.error_messages["unique"]
                        % {
                            "model_name": type(obj)._meta.verbose_name,
                            "field_label": field.verbose_name,
                        }
                    }
                ) from error
        raise

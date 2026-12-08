"""A numeric component's unit is one of the laboratory's units, never free text: two spellings of
one unit (mg/dl and mg/dL) would print two ways on reports and defeat comparing a result with its
reference interval. A form chooses from the active units (catalog.selectors.offered_units); a seed
or a later import names a unit by the symbol a report prints, and an unknown or retired symbol is
refused here rather than added on the way.
"""

from django.core.exceptions import ValidationError

from .models import Unit

UNKNOWN_UNIT = "Unknown unit {symbol!r}: add it to the laboratory's units first."
RETIRED_UNIT = "The unit {symbol!r} is retired. Choose an active unit."


def unit_for_symbol(symbol):
    """The active unit whose symbol is `symbol` exactly as written (spaces around it removed;
    capitals, micro signs and superscripts count). Refuses a symbol no unit has, and a retired
    unit's."""
    symbol = (symbol or "").strip()
    unit = Unit.objects.filter(symbol=symbol).first()
    if unit is None:
        raise ValidationError({"unit": UNKNOWN_UNIT.format(symbol=symbol)})
    if not unit.is_active:
        raise ValidationError({"unit": RETIRED_UNIT.format(symbol=symbol)})
    return unit

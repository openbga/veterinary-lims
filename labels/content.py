"""What a specimen's label says: the identifier (as text and in both codes), the animal and the
specimen type.

The animal is its name and its number (`Bella · AN-000123`), or its number alone when it has no
name. The specimen type is its name. A name or a type the label font cannot draw as written
(labels.fonts.drawable) is not printed: the animal's number, or the type's code, stands in its
place, and the print page says so for each label before it is printed. The identifier, the animal
number and the type code are letters, digits and hyphens, which the font always draws.

Nothing else of the record is printed: no owner, no submitter, no address of a page. The codes
hold the identifier only, so a scanned label means nothing to anyone without an account.
"""

from dataclasses import dataclass

from . import fonts


@dataclass(frozen=True)
class LabelContent:
    specimen_id: int
    code: str
    animal: str
    specimen_type: str
    name_left_out: bool = False
    type_left_out: bool = False

    @property
    def details(self):
        return (self.animal, self.specimen_type)


def content(specimen):
    """The LabelContent of `specimen` (read with accessions.specimen_selectors.with_details)."""
    subject = specimen.subject
    animal = subject.animal
    number = animal.number if animal is not None else f"Animal {subject.sequence}"
    name = fonts.composed(animal.name if animal is not None else "").strip()
    name_left_out = bool(name) and not fonts.drawable(name)
    animal_line = f"{name} · {number}" if name and not name_left_out else number
    type_name = fonts.composed(specimen.specimen_type.name).strip()
    type_left_out = not type_name or not fonts.drawable(type_name)
    return LabelContent(
        specimen_id=specimen.pk,
        code=specimen.code,
        animal=animal_line,
        specimen_type=specimen.specimen_type.code if type_left_out else type_name,
        name_left_out=name_left_out,
        type_left_out=type_left_out,
    )

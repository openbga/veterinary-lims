"""The starter species `setup_lab` loads by name: species a veterinary diagnostic laboratory in the
United States commonly receives. Names only, with a scientific name for reference and the group
the species is filed under. No breeds and no codes from an external terminology: breeds are
entered by the laboratory, and external codes belong in a code map. The laboratory renames,
retires and adds species as its work needs; setup never changes one that exists.
"""

from .models import TaxonomicGroup as G


def _row(code, common_name, scientific_name, group, neutered=True):
    return {
        "code": code,
        "common_name": common_name,
        "scientific_name": scientific_name,
        "group": group,
        "neutered_sex_values": neutered,
    }


STARTER_SPECIES = (
    _row("DOG", "Dog", "Canis lupus familiaris", G.CANINE),
    _row("CAT", "Cat", "Felis catus", G.FELINE),
    _row("HORSE", "Horse", "Equus caballus", G.EQUINE),
    _row("DONKEY", "Donkey", "Equus asinus", G.EQUINE),
    _row("CATTLE", "Cattle", "Bos taurus", G.BOVINE),
    _row("SHEEP", "Sheep", "Ovis aries", G.OVINE),
    _row("GOAT", "Goat", "Capra hircus", G.CAPRINE),
    _row("PIG", "Pig", "Sus scrofa domesticus", G.PORCINE),
    _row("ALPACA", "Alpaca", "Vicugna pacos", G.CAMELID),
    _row("LLAMA", "Llama", "Lama glama", G.CAMELID),
    _row("WT-DEER", "White-tailed deer", "Odocoileus virginianus", G.CERVID, neutered=False),
    _row("CHICKEN", "Chicken", "Gallus gallus domesticus", G.AVIAN, neutered=False),
    _row("TURKEY", "Turkey", "Meleagris gallopavo", G.AVIAN, neutered=False),
    _row("DUCK", "Duck", "Anas platyrhynchos domesticus", G.AVIAN, neutered=False),
    _row("RABBIT", "Rabbit", "Oryctolagus cuniculus", G.LAGOMORPH),
    _row("GUINEA-PIG", "Guinea pig", "Cavia porcellus", G.RODENT),
    _row("FERRET", "Ferret", "Mustela furo", G.MUSTELID),
)

"""Independent checks against APHIS NAIS v2.1, section III, tables A-2 to A-4."""

from itertools import product
from string import ascii_uppercase, digits

import pytest
from django.core.exceptions import ValidationError

from clients.premises import check_character, clean_location_identifier, clean_premises_number

SYMBOLS = digits + ascii_uppercase


def residual(text):
    # Process the entire number, including its check character. The final S must be 1.
    weighted = 36
    for symbol in text:
        subtotal = (weighted % 37 + int(symbol, 36) - 1) % 36 + 1
        weighted = 2 * subtotal
    return subtotal


def generated(prefix):
    (last,) = [letter for letter in SYMBOLS if residual(prefix + letter) == 1]
    return prefix + last


def accepted(text):
    try:
        return clean_premises_number(text) == text
    except ValidationError:
        return False


def test_reference_examples():
    for example in ("A12425GABC1234002M", "104G7M3"):
        assert residual(example) == 1
        assert generated(example[:-1]) == example
        assert check_character(example[:-1]) == example[-1]
    assert clean_premises_number("104G7M3") == "104G7M3"


def test_generated_checks_and_every_changed_position():
    tested = 0
    swaps = 0
    collisions = []
    for suffix in product("0123456789ABCDE", repeat=2):
        prefix = "ZZ34" + "".join(suffix)
        pin = generated(prefix)
        assert check_character(prefix) == pin[-1]
        if pin[-1] in "OI":
            assert not accepted(pin)
            continue
        assert clean_premises_number("  " + pin.lower() + "   ") == pin
        tested += 1
        for i, original in enumerate(pin):
            for new in SYMBOLS:
                if new == original:
                    continue
                candidate = pin[:i] + new + pin[i + 1 :]
                assert not accepted(candidate), (pin, candidate)
        for i in range(len(pin) - 1):
            if pin[i] == pin[i + 1]:
                continue
            swapped = pin[:i] + pin[i + 1] + pin[i] + pin[i + 2 :]
            swaps += 1
            assert accepted(swapped) == (residual(swapped) == 1)
            if accepted(swapped):
                collisions.append((pin, swapped))
    assert collisions  # MOD 37,36 cannot catch every adjacent transposition.
    print(
        f"{tested} PINs, {245 * tested} substitutions, {swaps} swaps, "
        f"{len(collisions)} undetected swaps. First: {collisions[0]}"
    )


@pytest.mark.parametrize("clean", [clean_location_identifier, clean_premises_number])
def test_rejects_non_ascii_before_case_conversion(clean):
    for foreign, ascii_letter in (
        ("ı", "I"),
        ("ſ", "S"),
        ("K", "K"),
        ("Ｋ", "K"),
        ("Ζ", "Z"),
        ("А", "A"),
        ("ｅ", "E"),
    ):
        if clean is clean_location_identifier:
            control = ascii_letter + "Z2345"
        else:
            control = next(
                pin
                for i in range(100)
                if (pin := generated(ascii_letter + f"Z23{i:02}"))[-1] not in "IO"
            )
        assert clean(control) == control
        with pytest.raises(ValidationError):
            clean(foreign + control[1:])
    for foreign in ("ß", "１"):
        with pytest.raises(ValidationError):
            clean("ZZ23" + foreign + ("4" if clean is clean_location_identifier else "45"))


def test_omitted_letters_and_location_format():
    for prefix in ("OH", "IA"):
        for tail in ("1234", "56AB12"):
            assert clean_location_identifier(f"  {prefix.lower()}{tail.lower()}  ") == prefix + tail
        for i in range(2, 6):
            for letter in "IO":
                lid = prefix + "2345"
                with pytest.raises(ValidationError):
                    clean_location_identifier(lid[:i] + letter + lid[i + 1 :])
    for lid in ("Z12345", "1Z3456", "ZZ123", "ZZ12345", "ZZ1234567", "ZZ1-23"):
        with pytest.raises(ValidationError):
            clean_location_identifier(lid)
    for i in range(6):
        for symbol in "IO":
            prefix = "12ABCD"
            pin = generated(prefix[:i] + symbol + prefix[i + 1 :])
            assert not accepted(pin)

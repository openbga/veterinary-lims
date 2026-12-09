"""How a label fills the stock (labels.layout) and which text the font draws (labels.fonts): the
sizes of the codes and the text, the quiet zones, wrapping and fitting, and what is refused.
None of these needs the database."""

from decimal import Decimal

import pytest

from labels import fonts, layout
from labels.layout import LabelTooSmall, Stock

SHORT = "AB26-000001-01"
LONG = layout.SAMPLE_IDENTIFIER  # WXYZ26-000123-99
STOCKS = ("50.8x25.4", "57x32", "101.6x50.8", "45x20", "50x25", "150x100", "80x40")


def stock(text):
    width, height = text.split("x")
    return Stock(Decimal(width), Decimal(height))


# --- Which text the font draws -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "drawable"),
    [
        ("Rex", True),
        ("Zoë Brontë", True),
        ("Zoe\u0301", True),  # decomposed: composed before it is checked
        ("Ελένη", True),
        ("Шарик", True),
        ("Աշոտ", True),
        ("გიორგი", True),
        ("Łódź · Ångström", True),
        ("ポチ", False),  # Japanese: the font lacks it
        ("犬", False),
        ("한글", False),
        ("สุนัข", False),
        ("कुत्ता", False),
        ("שושנה", False),  # Hebrew: right to left
        ("مرحبا", False),  # Arabic
        ("Rex\u202e", False),  # right-to-left override
        ("Rex\u202a", False),  # left-to-right embedding
        ("Rex\u2066", False),  # isolate
        ("Re\u200dx", False),  # zero-width joiner
        ("Re\u200bx", False),  # zero-width space
        ("Re\ufeffx", False),  # byte order mark
        ("Re\u00adx", False),  # soft hyphen
        ("Re\tx", False),
        ("Re\nx", False),
        ("Re\x00x", False),
        ("Re\u2028x", False),  # line separator
        ("Re\ue000x", False),  # private use
        ("Re\u0378x", False),  # unassigned
        ("Re\ud800x", False),  # lone surrogate
        ("Abc123", True),
        ("٣", False),  # Arabic-Indic digit (arabic number class)
    ],
)
@pytest.mark.parametrize("face", [fonts.REGULAR, fonts.BOLD])
def test_drawable_is_one_rule_for_every_text_and_both_faces(text, drawable, face):
    assert fonts.drawable(text, face=face) is drawable


def test_the_two_faces_cover_the_same_characters_the_labels_use():
    regular, bold = fonts.register()
    assert (regular, bold) == (fonts.REGULAR, fonts.BOLD)
    for character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-·":
        assert ord(character) in fonts._covered(regular)
        assert ord(character) in fonts._covered(bold)


def test_composed_joins_a_letter_and_its_accent_and_keeps_none_as_empty():
    assert fonts.composed("Zoe\u0301") == "Zo\u00e9"
    assert fonts.composed("Zo\u00e9") == "Zo\u00e9"
    assert fonts.composed(None) == ""
    assert fonts.composed("") == ""


def test_width_is_in_points_and_grows_with_size_and_boldness():
    regular, bold = fonts.register()
    assert fonts.width("", regular, 9) == 0
    assert fonts.width("Rex", regular, 18) == pytest.approx(2 * fonts.width("Rex", regular, 9))
    assert fonts.width("Rex", bold, 9) > fonts.width("Rex", regular, 9)
    assert fonts.width("Zoe\u0301", regular, 9) == fonts.width("Zo\u00e9", regular, 9)


# --- The codes ---------------------------------------------------------------------------------


@pytest.mark.parametrize("code", [SHORT, LONG, "A", "x" * 40])
@pytest.mark.parametrize("size", STOCKS)
def test_the_codes_print_at_readable_module_sizes_inside_the_page(size, code):
    try:
        label = layout.plan(stock(size), code)
    except LabelTooSmall:
        assert code == "x" * 40 or size == "45x20"
        return
    assert label.width == float(stock(size).width) and label.height == float(stock(size).height)
    # QR code: at least two dots of 203 dpi.
    assert label.qr_module >= layout.QR_MODULE_MIN - 1e-9
    # Code 128: from 0.19 to 0.38 mm a module.
    assert layout.BAR_MODULE[0] - 1e-9 <= label.bar_module <= layout.BAR_MODULE[1] + 1e-9
    # Quiet zones: ten modules each side of the bars, four around the QR code, all on the page.
    first = label.bar_x - layout.BAR_QUIET * label.bar_module
    last = label.bar_x + len(label.bars) * label.bar_module + layout.BAR_QUIET * label.bar_module
    assert first >= -1e-9
    assert last <= label.width + 1e-9
    side = len(label.qr)
    assert label.qr_x - layout.QR_QUIET * label.qr_module >= -1e-9
    qr_right = label.qr_x + (side + layout.QR_QUIET) * label.qr_module
    assert qr_right <= label.width + 1e-9
    assert label.qr_top + layout.QR_QUIET * label.qr_module <= label.height + 1e-9
    qr_bottom = label.qr_top - (side + layout.QR_QUIET) * label.qr_module
    assert qr_bottom >= label.bar_y + label.bar_height - 1e-9  # clear of the barcode
    # The text starts beyond the QR code and ends inside the label.
    assert label.text_x >= qr_right - 1e-9 - layout.QR_QUIET * label.qr_module
    assert label.text_x + label.text_width <= label.width + 1e-9
    assert label.text_width > 0 and label.text_height > 0
    # Bars: a start character, data, check and stop; made only of 0 and 1, starting dark.
    assert set(label.bars) <= {"0", "1"} and label.bars.startswith("1")
    assert len(label.qr) == len(label.qr[0])


def test_the_smallest_sizes_are_set_by_the_stock_not_exceeded():
    # A wide, tall stock caps the barcode module at 0.38 mm and the QR share at 42 % of the width.
    label = layout.plan(stock("150x100"), LONG)
    assert label.bar_module == pytest.approx(0.38)
    assert label.bar_height <= layout.BAR_HEIGHT[1] + 1e-9
    assert (len(label.qr) + 2 * layout.QR_QUIET) * label.qr_module <= (150 - 3) * 0.42 + 1e-9


def test_the_bars_and_the_qr_code_are_made_from_the_identifier_only():
    assert layout.bar_modules(SHORT) != layout.bar_modules(LONG)
    assert layout.bar_modules(SHORT) == layout.bar_modules(SHORT)
    assert layout.qr_matrix(SHORT) == layout.qr_matrix(SHORT)
    assert layout.qr_matrix(SHORT) != layout.qr_matrix(LONG)


@pytest.mark.parametrize(
    "code",
    ["", "x" * 41, "Zoë", "AB-1\n", "AB\t1", "AB\x7f1", "ＡＢ", "ポチ", None, 123, b"AB-1"],
)
def test_an_identifier_that_is_not_one_to_forty_printable_ascii_characters_is_refused(code):
    with pytest.raises(LabelTooSmall, match="printable ASCII"):
        layout.check_identifier(code)
    with pytest.raises(LabelTooSmall):
        layout.bar_modules(code)
    with pytest.raises(LabelTooSmall):
        layout.qr_matrix(code)
    with pytest.raises(LabelTooSmall):
        layout.plan(stock("50.8x25.4"), code)


@pytest.mark.parametrize("code", ["A", " ", "~", "x" * 40, LONG, "a b-c_d.e/f"])
def test_an_identifier_of_one_to_forty_printable_ascii_characters_is_accepted(code):
    assert layout.check_identifier(code) == code
    assert layout.bar_modules(code)
    assert layout.qr_matrix(code)


def test_codes_too_small_to_read_refuse_the_label_and_say_to_choose_a_larger_size():
    with pytest.raises(LabelTooSmall, match="barcode .* too small .* Choose a larger label size"):
        layout.plan(stock("30x15"), LONG)
    # Wide enough for the bars, too short for the QR code.
    with pytest.raises(LabelTooSmall, match="QR code .* too small"):
        layout.plan(stock("150x15"), LONG)
    with pytest.raises(LabelTooSmall, match="QR code .* too small"):
        layout.plan(stock("45x15"), LONG)


def test_a_forty_character_identifier_needs_a_larger_stock_than_a_short_one():
    with pytest.raises(LabelTooSmall):
        layout.plan(stock("50.8x25.4"), "x" * 40)
    assert layout.plan(stock("101.6x50.8"), "x" * 40)


# --- Wrapping and fitting ----------------------------------------------------------------------


def test_wrap_breaks_at_spaces_and_collapses_runs_of_spaces():
    regular, _bold = fonts.register()
    assert layout.wrap("", regular, 9, 100) == []
    assert layout.wrap("   ", regular, 9, 100) == []
    assert layout.wrap("Rex  ·   AN-1", regular, 9, 500) == ["Rex · AN-1"]
    lines = layout.wrap(
        "alpha beta gamma delta", regular, 9, fonts.width("gamma delta", regular, 9)
    )
    assert lines == ["alpha beta", "gamma delta"]


@pytest.mark.parametrize("limit", [20, 35, 60, 144])
def test_wrap_breaks_a_word_wider_than_the_line_between_characters(limit):
    regular, _bold = fonts.register()
    word = "W" * 60
    lines = layout.wrap(word, regular, 9, limit)
    assert len(lines) > 1
    assert "".join(lines) == word  # nothing lost, nothing added
    assert all(fonts.width(line, regular, 9) <= limit for line in lines)
    mixed = layout.wrap(f"ab {word} cd", regular, 9, limit)
    assert "".join(mixed).replace(" ", "") == f"ab{word}cd"
    assert all(fonts.width(line, regular, 9) <= limit for line in mixed)


def test_wrap_composes_before_it_measures():
    regular, _bold = fonts.register()
    assert layout.wrap("Zoe\u0301", regular, 9, 100) == ["Zo\u00e9"]


def test_wrap_puts_a_character_wider_than_the_line_on_a_line_of_its_own():
    regular, _bold = fonts.register()
    lines = layout.wrap("WWW", regular, 9, 1)
    assert lines == ["W", "W", "W"]


def test_the_sizes_run_from_nine_points_down_to_four_and_a_half_in_steps():
    sizes = layout.sizes()
    assert sizes[0] == 9.0 and sizes[-1] == 4.5
    assert sizes == sorted(sizes, reverse=True)
    steps = {round(a - b, 6) for a, b in zip(sizes, sizes[1:], strict=False)}
    assert steps == {layout.FONT_STEP}


def test_short_text_grows_to_nine_points_and_the_identifier_two_points_more():
    label = layout.plan(stock("101.6x50.8"), SHORT)
    text = layout.fit(label, SHORT, ("Rex · AN-000001", "Serum"))
    assert text.size == 9.0
    assert text.identifier_size == min(9.0 + layout.IDENTIFIER_EXTRA, layout.IDENTIFIER_MAX) == 11.0
    assert text.lines == ("Rex · AN-000001", "Serum")
    assert text.identifier == SHORT


def test_long_text_shrinks_until_it_fits_and_no_further():
    label = layout.plan(stock("50.8x25.4"), LONG)
    name = "A very long animal name indeed · AN-000001"
    text = layout.fit(label, LONG, (name, "Whole blood, EDTA"))
    assert layout.FONT_PT[0] <= text.size < 9.0
    regular, bold = fonts.register()
    limit, room = label.text_width * layout.MM, label.text_height * layout.MM
    assert fonts.width(LONG, bold, text.identifier_size) <= limit
    assert all(fonts.width(line, regular, text.size) <= limit for line in text.lines)
    assert (
        text.identifier_size * layout.LEADING + len(text.lines) * text.size * layout.LEADING <= room
    )
    # The next size up does not fit: this is the largest that does.
    bigger = text.size + layout.FONT_STEP
    lines = [
        line
        for detail in (name, "Whole blood, EDTA")
        for line in layout.wrap(detail, regular, bigger, limit)
    ]
    identifier_size = min(bigger + layout.IDENTIFIER_EXTRA, layout.IDENTIFIER_MAX)
    assert (
        fonts.width(LONG, bold, identifier_size) > limit
        or identifier_size * layout.LEADING + len(lines) * bigger * layout.LEADING > room
    )


def test_the_identifier_never_wraps_and_is_one_line_at_every_size():
    for size in STOCKS:
        try:
            label = layout.plan(stock(size), LONG)
        except LabelTooSmall:
            continue
        text = layout.fit(label, LONG, ("Rex · AN-000001", "Serum"))
        _regular, bold = fonts.register()
        assert (
            fonts.width(text.identifier, bold, text.identifier_size) <= label.text_width * layout.MM
        )
        assert text.identifier == LONG


def test_a_very_long_name_that_cannot_fit_even_in_the_smallest_letters_is_refused():
    label = layout.plan(stock("45x20"), SHORT)
    with pytest.raises(LabelTooSmall, match="does not fit .* smallest letters.* larger label size"):
        layout.fit(label, SHORT, ("Wolfgang " * 60 + "· AN-000001", "Serum"))
    # Nothing is cut: a moderately long name still fits by wrapping.
    assert layout.fit(label, SHORT, ("Rex · AN-000001", "Serum")).lines


def test_a_name_without_spaces_is_broken_between_characters_not_cut():
    label = layout.plan(stock("101.6x50.8"), SHORT)
    name = "W" * 30
    text = layout.fit(label, SHORT, (name, "Serum"))
    assert "".join(text.lines[:-1]) == name


def test_a_text_too_long_even_for_the_largest_stock_is_refused():
    label = layout.plan(stock("150x100"), SHORT)
    with pytest.raises(LabelTooSmall):
        layout.fit(label, SHORT, ("W" * 5000,))


# --- The label size ----------------------------------------------------------------------------


def test_check_stock_refuses_40_by_15_and_accepts_50_8_by_25_4():
    with pytest.raises(LabelTooSmall, match="Choose a larger label size"):
        layout.check_stock(stock("40x15"))
    layout.check_stock(stock("50.8x25.4"))
    layout.check_stock(stock("57.2x31.8"))
    layout.check_stock(stock("150x100"))


@pytest.mark.parametrize("size", ["30x15", "35x15", "40x15", "45x15", "150x15"])
def test_check_stock_refuses_the_stocks_a_long_identifier_cannot_use(size):
    with pytest.raises(LabelTooSmall):
        layout.check_stock(stock(size))


def test_a_stock_describes_itself_without_trailing_zeros():
    assert stock("50.8x25.4").text == "50.8 × 25.4 mm"
    assert Stock(Decimal("57.0"), Decimal("32.00")).text == "57 × 32 mm"
    assert Stock(Decimal("100"), Decimal("50")).text == "100 × 50 mm"

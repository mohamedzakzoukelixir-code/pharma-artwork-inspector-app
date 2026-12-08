import pytest
import pymupdf

from inspector import leaflet as L
from inspector.pdf_analysis import UnsupportedPDF


# --- the checklist table, string level -------------------------------------------------
CASES = [
    ("Word", "word", "capital_small"),
    ("Word", "WORD", "uppercase"),
    ("Word", "WOrd", "mixed_case"),
    ("W ord", "Word", "space_in_word"),
    ("Word", "Wrod", "transposition"),
    ("Word", "Worrd", "repeated_char"),
    ("Word", "Wordd", "repeated_char"),
    ("Word", "Wod", "missing_char"),
    ("Word", "Ward", "substituted_char"),
    ("Word", "W0rd", "letter_vs_digit"),
    ("Word word", "Word  word", "multi_space"),
    ("New York", "New  York", "multi_space"),
    ("Word word", "Wordword", "space_between_words"),
    ("Wordword", "Word word", "space_between_words"),
    ("New York", "NewYork", "space_between_words"),
    ("Word", "Word.", "period"),
    ("Word", "Word,", "comma"),
    ("Word", "Word;", "semicolon"),
    ("Word", "Word:", "colon"),
    ("Word", "Word!", "exclamation"),
    ("Word", "Word?", "question"),
    ("Word", "-Word", "leading_dash"),
    ("Word", "Word-", "trailing_dash"),
    ("Word", "(Word)", "parentheses"),
    ('"Word"', "'Word'", "quotes"),
    ("Word.", "Word...", "dot_count"),
    ("Word", "W@rd", "at"),
    ("Word", "W#rd", "hash"),
    ("Word", "W$rd", "dollar"),
    ("Word", "W_ord", "underscore"),
    ("Word", "W-ord", "hyphen"),
    ("Word", "W/ord", "slash"),
    ("Word", "W\\ord", "backslash"),
    ("Word", "W+ord", "plus"),
    ("Word", "W=ord", "equal"),
    ("Word", "W*ord", "asterisk"),
    ("Word1", "Word2", "digit_substitution"),
    ("12345", "12346", "number_change"),
    ("1000", "1,000", "thousands_separator"),
    ("01", "1", "leading_zero"),
    ("10.50", "10.5", "trailing_zero_decimal"),
    ("2025", "\u0662\u0660\u0662\u0665", "arabic_digits"),
    ("123", "\u0661\u0662\u0663", "arabic_digits"),
    ("1/2", "\u00bd", "fraction_form"),
    ("O", "0", "O_vs_zero"),
    ("I", "l", "I_vs_l"),
    ("rn", "m", "rn_vs_m"),
    ("a", "\u0430", "cyrillic_a"),
    ("e", "\u0435", "cyrillic_e"),
    ("-", "\u2013", "hyphen_vs_endash"),
    ("-", "\u2014", "hyphen_vs_emdash"),
    ("'", "\u2019", "straight_vs_curly"),
    ("Word word", "word Word", "word_order"),
    ("Hello world", "Hello World", "capital_small"),
]


@pytest.mark.parametrize("a,b,expected", CASES)
def test_checklist_rows(a, b, expected):
    got = [t for t, _ in L.classify_pair(a, b)]
    assert expected in got, (a, b, got)


def test_identical_text_has_no_findings():
    assert L.classify_pair("Dose 20 mg", "Dose 20 mg") == []


# --- PDF level ------------------------------------------------------------------------
def _page(doc, rows, width=460, height=300):
    pg = doc.new_page(width=width, height=height)
    y = 40
    for row in rows:
        for spec in row:
            pg.insert_text((spec[0], y), spec[1], fontname=spec[2], fontsize=spec[3], color=spec[4])
            if len(spec) > 5 and spec[5]:
                w = pymupdf.get_text_length(spec[1], fontname=spec[2], fontsize=spec[3])
                pg.draw_line((spec[0], y + 2), (spec[0] + w, y + 2))
        y += 30
    return pg


def _pdf(rows):
    doc = pymupdf.open()
    _page(doc, rows)
    return doc.tobytes()


def _types(res):
    return {f["type_id"] for f in res["findings"]}


def test_pdf_wording_and_case():
    ref = _pdf([[((40), "Dose 20 mg", "helv", 12, (0, 0, 0)), ((260), "word", "helv", 12, (0, 0, 0))]])
    cand = _pdf([[((40), "Dose 20mg", "helv", 12, (0, 0, 0)), ((260), "Word", "helv", 12, (0, 0, 0))]])
    res, _ = L.run(ref, cand, do_ocr=False)
    t = _types(res)
    assert "space_between_words" in t
    assert "capital_small" in t
    assert res["counts"]["Fail"] >= 2


def test_pdf_format_differences():
    ref = _pdf([[((40), "Word", "helv", 12, (0, 0, 0)), ((160), "Word", "helv", 12, (0, 0, 0)),
                 ((280), "Word", "helv", 12, (0, 0, 0)), ((380), "Word", "helv", 12, (0, 0, 0))]])
    cand = _pdf([[((40), "Word", "hebo", 12, (0, 0, 0)), ((160), "Word", "helv", 14, (0, 0, 0)),
                  ((280), "Word", "helv", 12, (1, 0, 0)), ((380), "Word", "tiro", 12, (0, 0, 0))]])
    res, _ = L.run(ref, cand, do_ocr=False)
    t = _types(res)
    assert {"bold", "size", "colour", "font"} <= t, t


def test_pdf_italic_underline_strike():
    ref = _pdf([[((40), "Word", "helv", 12, (0, 0, 0)), ((160), "Word", "helv", 12, (0, 0, 0))]])
    cand = _pdf([[((40), "Word", "heit", 12, (0, 0, 0)), ((160), "Word", "helv", 12, (0, 0, 0), True)]])
    res, _ = L.run(ref, cand, do_ocr=False)
    t = _types(res)
    assert "italic" in t
    assert "underline" in t


def test_pdf_word_added_and_deleted():
    ref = _pdf([[((40), "Dose 20 mg", "helv", 12, (0, 0, 0))]])
    cand = _pdf([[((40), "Dose 25 mg extra", "helv", 12, (0, 0, 0))]])
    res, _ = L.run(ref, cand, do_ocr=False)
    t = _types(res)
    assert t & {"word_added", "word_deleted", "number_change", "letter_vs_digit"}, t


def test_identical_pdfs_have_no_findings():
    doc = pymupdf.open()
    _page(doc, [[((40), "Dose 20 mg", "helv", 12, (0, 0, 0))], [((40), "Store below 25 C", "helv", 10, (0.2, 0.2, 0.2))]])
    data = doc.tobytes()
    res, _ = L.run(data, data, do_ocr=False)
    assert res["findings"] == [], res["findings"][:5]
    assert res["counts"]["Fail"] == 0


def test_no_text_layer_is_not_verifiable():
    doc = pymupdf.open()
    pg = doc.new_page(width=200, height=200)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), 0)
    pix.clear_with(200)
    pg.insert_image(pymupdf.Rect(20, 20, 160, 120), pixmap=pix)
    data = doc.tobytes()
    res, _ = L.run(data, data, do_ocr=False)
    assert res["counts"]["Fail"] == 0
    assert res["counts"]["Not Verifiable"] >= 1
    assert any("no usable text layer" in n["text"].lower() or "no text layer" in n["text"].lower() for n in res["notes"])


def test_password_protected_is_unsupported():
    doc = pymupdf.open()
    _page(doc, [[((40), "Dose 20 mg", "helv", 12, (0, 0, 0))]])
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="secret")
    with pytest.raises(UnsupportedPDF):
        L.run(data, data, do_ocr=False)


def test_coverage_lists_every_checklist_row():
    doc = pymupdf.open()
    _page(doc, [[((40), "Dose 20 mg", "helv", 12, (0, 0, 0))]])
    data = doc.tobytes()
    res, _ = L.run(data, data, do_ocr=False)
    rows = set()
    for c in res["coverage"]:
        rows |= {int(x) for x in c["rows"].split(",")}
    assert rows == set(range(1, 70)), sorted(set(range(1, 70)) - rows)


# --- token level (spacing that a PDF fixture cannot produce) ---------------------------
def _tok(text, sep="", line=1, start=False, end=False, trail=""):
    return {"text": text, "key": text.casefold(), "sep": sep, "line": line, "bbox": [0, 0, 10, 10],
            "styles": {("Helvetica", 12.0, False, False, False, False, "#000000")},
            "trail": trail, "line_start": start, "line_end": end}


def test_tab_character_is_reported():
    a = [_tok("A", start=True, line=1), _tok("B", sep="\t", line=1, end=True)]
    b = [_tok("A", start=True, line=1), _tok("B", sep=" ", line=1, end=True)]
    got = {f["type_id"] for f in L._compare_tokens(a, b, 1, "native PDF", sw=(5, 5))}
    assert "tab_vs_space" in got


def test_leading_and_trailing_space_tokens():
    a = [_tok("Word", sep=" ", start=True, end=True, trail=" ")]
    b = [_tok("Word", start=True, end=True)]
    got = {f["type_id"] for f in L._compare_tokens(a, b, 1, "native PDF")}
    assert {"leading_space", "trailing_space"} <= got


def test_multi_space_and_missing_space_tokens():
    a = [_tok("Word", start=True), _tok("word", sep="  ", end=True)]
    b = [_tok("Word", start=True), _tok("word", sep=" ", end=True)]
    assert "multi_space" in {f["type_id"] for f in L._compare_tokens(a, b, 1, "native PDF")}
    a2 = [_tok("Word", start=True), _tok("word", sep="", end=True)]
    assert "space_between_words" in {f["type_id"] for f in L._compare_tokens(a2, b, 1, "native PDF")}


def test_word_order_swap_detected():
    a = [_tok("A", start=True), _tok("B", sep=" "), _tok("C", sep=" ", end=True)]
    b = [_tok("A", start=True), _tok("C", sep=" "), _tok("B", sep=" ", end=True)]
    assert "word_order" in {f["type_id"] for f in L._compare_tokens(a, b, 1, "native PDF")}

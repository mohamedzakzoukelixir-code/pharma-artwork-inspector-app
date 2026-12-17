import pymupdf
import pytest

from inspector import leaflet_wording as wording
from inspector import pdf_reading as reading


def pdf(pages, font="helv", size=18):
    with pymupdf.open() as doc:
        for text in pages:
            p = doc.new_page()
            p.insert_text((47, 92), text, fontname=font, fontsize=size)
        return doc.tobytes()


ARABIC_CSS = ('@font-face {font-family: arb; src: url(/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf);}'
              ' * {font-family: arb;}')


def arabic(*paragraphs, size=14, rect=(30, 30, 540, 400)):
    with pymupdf.open() as doc:
        for text in paragraphs:
            p = doc.new_page()
            p.insert_htmlbox(pymupdf.Rect(*rect), f'<p dir="rtl" style="font-size:{size}pt">{text}</p>', css=ARABIC_CSS)
        return doc.tobytes()


def keys(data):
    words, _pages = wording._extract(data)
    return [w.key for w in words]


# ------------------------------------------------------------------- normalizing

def test_key_folds_print_forms_and_typography():
    assert reading.key("ﻗُﺮﺻًـﺎ") == "قرصا"
    assert reading.key("قﹰرصا") == "قرصا"
    assert reading.key("ﻻ") == "لا"
    assert reading.key("lea\uFB02et") == "leaflet"
    assert reading.key("Take 20mg daily") == reading.key("Take 20 mg daily")
    assert reading.key("one\u2013two") == reading.key("one-two")
    assert reading.key("\u2018quoted\u2019") == reading.key("'quoted'")
    assert reading.key("LFT-PRT-20-01") == "LFT-PRT-20-01"


def test_key_keeps_letters_that_change_the_wording():
    assert reading.key("إلى") != reading.key("الى")
    assert reading.key("المعدة") != reading.key("المعده")
    assert reading.key("Tablet") != reading.key("tablet")
    assert reading.key("٤") == reading.key("4")


# ----------------------------------------------------------------------- reading

def test_arabic_letters_keep_their_logical_order():
    data = arabic("يستخدم في علاج قرحة المعدة")
    got = keys(data)
    assert "علاج" in got
    assert "المعدة" in got
    assert not any(k in {"عىل", "ةدعملا"} for k in got)


def test_arabic_digits_keep_their_order():
    got = keys(arabic("الجرعة ٢٠ مجم يوميًا"))
    assert "20" in got
    assert "02" not in got


def test_lam_alef_ligature_reads_as_two_letters():
    got = keys(arabic("لا تتناول الدواء"))
    assert got[:2] == ["لا", "تتناول"]


def test_columns_are_read_one_column_at_a_time():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_htmlbox(pymupdf.Rect(320, 60, 560, 500),
                            '<p dir="rtl">العمود الأول يتحدث عن الجرعة</p>', css=ARABIC_CSS)
        page.insert_htmlbox(pymupdf.Rect(40, 60, 280, 500),
                            '<p dir="ltr">The second column is in English.</p>')
        data = doc.tobytes()
    words, _ = wording._extract(data)
    order = [w.key for w in words]
    first = order.index("العمود")
    last_arabic = max(i for i, k in enumerate(order) if k in {"الجرعة"})
    english = order.index("English.")
    assert first < last_arabic
    assert english < first or english > last_arabic  # columns stay whole


def test_invisible_text_is_not_compared():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((47, 92), "Take one tablet daily.", fontsize=16)
        page.insert_text((47, 140), "hidden note", fontsize=16, render_mode=3)
        data = doc.tobytes()
    assert "hidden" not in keys(data)


# ------------------------------------------------------------------ comparison

def test_identical_files_are_clean():
    d = pdf(["Take one tablet daily."])
    result = wording.compare(d, d)
    assert result["verdict"] == "No wording difference found."
    assert result["differences"] == [] and not result["review"]


def test_one_arabic_letter_changed_is_reported():
    result = wording.compare(arabic("قرحة المعدة والاثنا عشر"), arabic("قرحة المعده والاثنا عشر"))
    hit, = result["differences"]
    assert hit["type"] == "Replaced"
    assert (hit["reference_pages"], hit["candidate_pages"]) == ("1", "1")
    assert result["verdict"] == "1 wording difference(s) found."


def test_word_and_dosage_change_reported_once_each():
    a, b = pdf(["Take one tablet daily."]), pdf(["Take two tablet daily."])
    hit, = wording.compare(a, b)["differences"]
    assert (hit["type"], hit["reference"], hit["candidate"]) == ("Replaced", "one", "two")
    result = wording.compare(arabic("الجرعة ٢٠ مجم"), arabic("الجرعة ٤٠ مجم"))
    assert len(result["differences"]) == 1


def test_digit_style_alone_is_not_a_wording_difference():
    result = wording.compare(arabic("العبوة ١٤ قرصًا"), arabic("العبوة 14 قرصًا"))
    assert result["verdict"] == "No wording difference found."
    assert any("Arabic-Indic" in note for note in result["notes"])


def test_reflow_font_and_pagination_do_not_create_differences():
    a = pdf(["Read before", "taking one tablet.", "Keep out of reach."])
    b = pdf(["Read", "before taking", "one tablet. Keep", "out of reach."], font="tibo", size=13)
    result = wording.compare(a, b)
    assert result["verdict"] == "No wording difference found."


def test_wrapped_word_across_pages_is_joined():
    a = pdf(["The information is for review only.\nRead before use."])
    b = pdf(["The infor-", "mation  is for\nreview only.    Read before use."], font="tibo", size=15)
    result = wording.compare(a, b)
    assert result["verdict"] == "No wording difference found."
    assert result["joins"] == 1


def test_hard_hyphen_in_running_text_is_not_ignored():
    a, b = pdf(["This is non-staining."]), pdf(["This is nonstaining."])
    assert len(wording.compare(a, b)["differences"]) == 1


def test_page_numbers_follow_reflow():
    a = pdf(["Read before", "taking one tablet."])
    b = pdf(["Read", "before taking", "two tablet."])
    hit, = wording.compare(a, b)["differences"]
    assert (hit["reference_pages"], hit["candidate_pages"]) == ("2", "3")


def test_same_words_in_another_position_is_a_layout_note():
    a = pdf(["Keep out of reach of children.", "Store below 30 C."])
    b = pdf(["Store below 30 C.", "Keep out of reach of children."])
    result = wording.compare(a, b)
    assert result["differences"] == []
    assert result["moved"] >= 1
    assert any("layout difference" in note for note in result["notes"])


def test_added_and_removed_words():
    assert wording.compare(pdf(["Read daily."]), pdf(["Read this daily."]))["differences"][0]["type"] == "Added"
    assert wording.compare(pdf(["Read this daily."]), pdf(["Read daily."]))["differences"][0]["type"] == "Removed"


def test_ocr_page_is_never_a_clean_pass(monkeypatch):
    d = pdf(["Take one tablet daily."])
    captured = pymupdf.open(stream=d, filetype="pdf")[0].get_pixmap().tobytes("png")
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_image(p.rect, stream=captured)
        scan = doc.tobytes()
    monkeypatch.setattr(wording, "_langs", lambda: "eng+ara")
    monkeypatch.setattr(wording, "_ocr", lambda *args, **kwargs: "Take one tablet daily.")
    result = wording.compare(d, scan)
    assert result["review"] and not result["differences"]
    assert result["candidate_pages"][0].source == "OCR"
    assert "could not be fully verified" in result["verdict"]
    monkeypatch.setattr(wording, "_langs", lambda: None)
    result = wording.compare(d, scan)
    assert result["review"] and result["candidate_pages"][0].source == "Unreadable"


def test_ocr_reading_noise_is_not_a_wording_difference(monkeypatch):
    d = pdf(["Take one tablet daily."])
    monkeypatch.setattr(wording, "_langs", lambda: "eng")
    monkeypatch.setattr(wording, "_ocr", lambda *args, **kwargs: "Take one tablel daily.")
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_image(p.rect, stream=pymupdf.open(stream=d, filetype="pdf")[0].get_pixmap().tobytes("png"))
        scan = doc.tobytes()
    result = wording.compare(d, scan)
    assert result["differences"] == []
    assert result["review"]

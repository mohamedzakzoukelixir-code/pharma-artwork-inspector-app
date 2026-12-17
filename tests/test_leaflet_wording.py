import pymupdf
import pytest

from inspector import leaflet_wording as wording


def pdf(pages, font="helv", size=18):
    with pymupdf.open() as doc:
        for text in pages:
            p = doc.new_page()
            p.insert_text((47, 92), text, fontname=font, fontsize=size)
        return doc.tobytes()


def arabic(text):
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_htmlbox(pymupdf.Rect(30, 30, 540, 350), f'<p dir="rtl">{text}</p>')
        return doc.tobytes()


def test_identical():
    d = pdf(["Take one tablet daily."])
    assert wording.compare(d, d)["verdict"] == "No wording difference found."


def test_word_and_dosage_change():
    a, b = pdf(["Take one tablet daily."]), pdf(["Take two tablet daily."])
    r = wording.compare(a, b)
    assert r["differences"] == [{"type": "Replaced", "reference_pages": "1", "candidate_pages": "1", "reference": "one", "candidate": "two"}]
    r = wording.compare(pdf(["Dose 1.0 mg."]), pdf(["Dose 10 mg."]))
    assert len(r["differences"]) == 1


def test_reflow_and_wrapped_word_across_pages():
    a = pdf(["The information is for review only.\nRead before use."])
    b = pdf(["The infor-", "mation  is for\nreview only.    Read before use."], font="tibo", size=15)
    r = wording.compare(a, b)
    assert r["verdict"] == "No wording difference found."
    assert r["joins"] == 1
    assert len(r["candidate_pages"]) == 2


def test_hard_hyphen_in_running_text_is_not_ignored():
    a, b = pdf(["This is non-staining."]), pdf(["This is nonstaining."])
    assert len(wording.compare(a, b)["differences"]) == 1


def test_page_metrics_after_reflow():
    a = pdf(["Read before", "taking one tablet."])
    b = pdf(["Read", "before taking", "two tablet."])
    hit, = wording.compare(a, b)["differences"]
    assert (hit["reference_pages"], hit["candidate_pages"]) == ("2", "3")


def test_arabic_layout_forms_and_wording():
    assert wording._key("ﻗُﺮﺻًـﺎ") == "قرصا"
    assert wording._key("قﹰرصا") == "قرصا"
    assert wording._key("إلى") != wording._key("الى")
    a = arabic("تناول قرصًا واحدًا بعد وجبة")
    b = arabic("تناول قرصا واحدا بعد وجبة")
    c = arabic("تناول قرصا واحدا قبل وجبة")
    assert wording.compare(a, b)["verdict"] == "No wording difference found."
    hit, = wording.compare(a, c)["differences"]
    assert (hit["reference"], hit["candidate"]) == ("ﺑﻌﺪ", "ﻗﺒﻞ")


def test_ocr_reading_and_failure_never_clean(monkeypatch):
    d = pdf(["Take one tablet daily."])
    captured = pymupdf.open(stream=d, filetype="pdf")[0].get_pixmap().tobytes("png")
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_image(p.rect, stream=captured)
        scan = doc.tobytes()
    monkeypatch.setattr(wording, "_langs", lambda: "eng+ara")
    monkeypatch.setattr(wording, "_ocr", lambda *args: "Take one tablet daily.")
    r = wording.compare(d, scan)
    assert r["review"] and not r["differences"]
    assert r["candidate_pages"][0].source == "OCR"
    monkeypatch.setattr(wording, "_langs", lambda: None)
    r = wording.compare(d, scan)
    assert r["review"] and r["candidate_pages"][0].source == "Unreadable"


@pytest.mark.parametrize(('a', 'b', 'kind'), [("Read daily.", "Read this daily.", "Added"),
                                            ("Read this daily.", "Read daily.", "Removed")])
def test_add_and_remove(a, b, kind):
    hit, = wording.compare(pdf([a]), pdf([b]))["differences"]
    assert hit["type"] == kind

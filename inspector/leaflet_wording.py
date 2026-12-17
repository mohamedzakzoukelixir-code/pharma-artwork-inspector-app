"""Ordered text-only leaflet comparison, with explicit extraction limits."""
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
import subprocess
import unicodedata as ud

import pymupdf

from .leaflet import _langs
from .pdf_analysis import UnsupportedPDF


@dataclass(frozen=True)
class Word:
    text: str
    key: str
    pages: tuple[int, ...]
    line: int


@dataclass(frozen=True)
class Page:
    number: int
    source: str
    detail: str = ""


_LAYOUT_CHARS = dict.fromkeys(map(ord, "\u061c\u0640\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u2060\ufeff"))
_HYPHENS = "-\u2010"
_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u0652\u0656-\u065f\u0670\u06d6-\u06ed\u08d3-\u08ff]")


def _print_form(ch):
    cp = ord(ch)
    if 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFC or 0xFB00 <= cp <= 0xFB06:
        form = ud.normalize("NFKC", ch)
        if 0xFE70 <= cp <= 0xFE7F:
            return form.lstrip(" \u0640")
        return form
    return ch


def _key(text):
    # Compatibility-fold shaped Arabic and Latin print ligatures only. Do not fold
    # scientific notation, fractions, case, digits, or confusable letters.
    text = ud.normalize("NFC", "".join(map(_print_form, text))).translate(_LAYOUT_CHARS).replace("\u00ad", "")
    # Keep hamza/maddah and other orthographic letters; strip vocalization marks.
    text = _ARABIC_MARKS.sub(lambda m: "" if ud.category(m[0]).startswith("M") else m[0], text)
    return " ".join(text.split())


def _kind(text):
    for c in _key(text):
        direction = ud.bidirectional(c)
        if direction in {"R", "AL"}:
            return "RTL"
        if direction == "L":
            return "LTR"
        if direction in {"EN", "AN"}:
            return "Number"
    return "Other"


def _bidi_line(chars):
    grouped, current = [], []

    def flush():
        if current:
            word = "".join(x["c"] for x in current)
            grouped.append((word, sum(x["bbox"][0] + x["bbox"][2] for x in current) / (2 * len(current))))
            current.clear()

    marks = [bool(_ARABIC_MARKS.search(_print_form(x["c"]))) for x in chars]
    # Chromium may map a shaped glyph to multiple Unicode characters sharing
    # one zero-width box. A synthetic gap next to that cluster is not a space.
    cluster = [mark or (ud.bidirectional(x["c"]) == "AL" and abs(x["bbox"][2] - x["bbox"][0]) < 0.01)
               for x, mark in zip(chars, marks)]
    for i, ch in enumerate(chars):
        c = ch["c"]
        if c.isspace() or c == "\u200b":
            if not ch.get("synthetic") or not ((i > 0 and cluster[i - 1]) or (i + 1 < len(chars) and cluster[i + 1])):
                flush()
            continue
        # Some PDFs paint each direction in a separate run. If the next glyph
        # jumps across the line, it cannot be part of the same word.
        if current:
            before = current[-1]
            a, b = before["bbox"], ch["bbox"]
            gap = max(b[0] - a[2], a[0] - b[2], 0)
            if gap > max(2, 0.65 * max(a[3] - a[1], b[3] - b[1])):
                flush()
        current.append(ch)
    flush()
    if not grouped:
        return ""
    visual = sorted(grouped, key=lambda x: x[1])
    strong = [_kind(word) for word, _ in visual if _kind(word) in {"RTL", "LTR"}]
    if not strong:
        return " ".join(word for word, _ in grouped)
    rtl = strong[-1] == "RTL" and (strong[0] == "RTL" or strong.count("RTL") > strong.count("LTR"))
    if rtl:
        visual.reverse()
    ordered = []
    i = 0
    opposite = "LTR" if rtl else "RTL"
    while i < len(visual):
        j = i
        while j < len(visual) and _kind(visual[j][0]) == opposite:
            j += 1
        if j > i:
            ordered.extend(word for word, _ in reversed(visual[i:j]))
            i = j
        else:
            ordered.append(visual[i][0])
            i += 1
    return " ".join(ordered)


def _native_text(page):
    flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    text = page.get_text("text", sort=False, flags=flags)
    if not any(ud.bidirectional(c) in {"AL", "R"} for c in text):
        return text
    lines = []
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"]]
            if any(ud.bidirectional(c["c"]) in {"AL", "R"} for c in chars) and line["dir"][0] > 0.99:
                lines.append(_bidi_line(chars))
            else:
                lines.append("".join(c["c"] for c in chars))
    return "\n".join(lines)

def _ocr(page, lang):
    # Limit raster memory on oversized press PDFs. OCR results are never a pass.
    zoom = min(300 / 72, (16_000_000 / (page.rect.width * page.rect.height)) ** 0.5)
    png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csGRAY).tobytes("png")
    result = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", "3"],
                            input=png, capture_output=True, check=True, timeout=30)
    return result.stdout.decode("utf-8")


def _usable(text):
    return any(c.isalnum() for c in _key(text)) and not any(
        c == "\ufffd" or ud.category(c) == "Co" for c in text
    )


def _native_review_reason(page):
    # Hidden text is generally an OCR overlay; also flag a raster or outlined
    # section beside machine-readable text rather than silently checking a subset.
    glyph_paths = 0
    for kind, bounds in page.get_bboxlog():
        rect = pymupdf.Rect(bounds) & page.rect
        if rect.is_empty:
            continue
        if kind == "ignore-text":
            return "The text layer includes hidden text, possibly from a previous OCR run."
        if kind == "fill-image" and rect.width >= 12 and rect.height >= 5:
            return "An image may contain wording outside the text layer."
        if kind in {"fill-path", "stroke-path"} and 1.5 <= rect.width <= 60 and 2 <= rect.height <= 40:
            glyph_paths += 1
    if glyph_paths >= 4:
        return "Some small vector shapes may be outlined text."
    return ""


def _extract(data):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UnsupportedPDF("The PDF could not be opened.") from exc
    tokens, pages, line_no = [], [], 0
    with doc:
        if doc.needs_pass:
            raise UnsupportedPDF("The PDF is password-protected.")
        if len(doc) == 0:
            raise UnsupportedPDF("The PDF has no pages.")
        lang, ocr_pages = None, 0
        for idx in range(len(doc)):
            number = idx + 1
            source, detail = "Text layer", ""
            text = ""
            try:
                page = doc[idx]
                # Do not reshuffle RTL and mixed runs using visual x coordinates.
                # Use the PDF logical/content order rather than comparing bounding boxes.
                text = _native_text(page)
                if not _usable(text):
                    source = "Unreadable"
                    if lang is None:
                        lang = _langs() or ""
                    if not lang:
                        text, detail = "", "No usable text layer; OCR is unavailable."
                    elif ocr_pages >= 20:
                        text, detail = "", "No usable text layer; the 20-page OCR limit for this PDF was reached."
                    else:
                        ocr_pages += 1
                        text = _ocr(page, lang)
                        if _usable(text):
                            source, detail = "OCR", f"No usable text layer; OCR ({lang}) needs visual confirmation."
                        else:
                            text, detail = "", "OCR ran but found no usable text."
                else:
                    detail = _native_review_reason(page)
                    if detail:
                        source = "Text layer + review"
            except Exception:
                text, source, detail = "", "Unreadable", "Text extraction or OCR could not be completed for this page."
            first = len(tokens)
            for line in text.splitlines():
                line_no += 1
                for raw in line.replace("\u200b", " ").split():
                    key = _key(raw)
                    if key:
                        tokens.append(Word(raw, key, (number,), line_no))
            if len(tokens) == first and source != "Unreadable":
                source, detail = "Unreadable", "No comparable text was extracted."
            pages.append(Page(number, source, detail))
            line_no += 1
    return tokens, pages


def _join_wraps(words, other, pages):
    """Join a word split at line/page end only when supported by the other file."""
    out, joins = [], 0
    values = {w.key for w in other}
    # Check positions as well as individual tokens, so a hyphenated word need not
    # be stripped when its counterpart was reflowed as a single hyphenated word.
    pairs = {(a.key, b.key) for a, b in zip(other, other[1:])}
    i = 0
    while i < len(words):
        a = words[i]
        if i + 1 < len(words):
            b = words[i + 1]
            if (a.line != b.line and b.pages[0] - a.pages[-1] <= 1
                    and all(pages[p - 1].source != "Unreadable" for p in (*a.pages, *b.pages))
                    and (a.text.endswith("\u00ad") or a.key[-1] in _HYPHENS)):
                soft = a.text.endswith("\u00ad")
                prefix = a.key if soft else a.key[:-1]
                if prefix and prefix[-1].isalpha() and b.key[0].isalpha():
                    preferred = prefix + b.key
                    hard = a.key + b.key
                    choice = (preferred if soft else hard if hard in values else
                              preferred if preferred in values and (a.key, b.key) not in pairs else None)
                    if choice is not None:
                        joined_pages = tuple(dict.fromkeys((*a.pages, *b.pages)))
                        out.append(Word(a.text + "\n" + b.text, choice, joined_pages, a.line))
                        joins += 1
                        i += 2
                        continue
        out.append(a)
        i += 1
    return out, joins


def _page_label(words):
    pp = sorted({p for w in words for p in w.pages})
    return ", ".join(map(str, pp)) or "n/a"


def _differences(a, b):
    ka, kb = [w.key for w in a], [w.key for w in b]
    if ka == kb:
        return []
    # Keep repeated content in the alignment, but cap costly worst cases.
    start = end = 0
    common = min(len(a), len(b))
    while start < common and ka[start] == kb[start]:
        start += 1
    while end < common - start and ka[-1 - end] == kb[-1 - end]:
        end += 1
    ka, kb = ka[start:len(a) - end], kb[start:len(b) - end]
    cb = Counter(kb)
    if sum(n * cb[k] for k, n in Counter(ka).items()) > 2_000_000:
        return None
    hits = []
    for tag, i, j, k, l in SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        ref, cand = a[start + i:start + j], b[start + k:start + l]
        hits.append({"type": {"replace": "Replaced", "delete": "Removed", "insert": "Added"}[tag],
                     "reference_pages": _page_label(ref), "candidate_pages": _page_label(cand),
                     "reference": " ".join(w.text for w in ref), "candidate": " ".join(w.text for w in cand)})
    return hits


def compare(reference, candidate):
    a, pa = _extract(reference)
    b, pb = _extract(candidate)
    na, aj = _join_wraps(a, b, pa)
    nb, bj = _join_wraps(b, a, pb)
    diffs = _differences(na, nb)
    limited = diffs is None
    review = limited or any(p.source != "Text layer" for p in (*pa, *pb))
    count = len(diffs or [])
    if limited:
        verdict = "Wording could not be verified. Too much repeated text to align safely."
    elif review and count:
        verdict = f"Wording could not be fully verified. {count} possible wording difference(s) found."
    elif review:
        verdict = "Wording could not be fully verified. No difference found in the extracted text."
    elif count:
        verdict = f"{count} wording difference(s) found."
    else:
        verdict = "No wording difference found."
    return {"verdict": verdict, "review": review, "differences": diffs or [],
            "reference_pages": pa, "candidate_pages": pb, "joins": aj + bj}

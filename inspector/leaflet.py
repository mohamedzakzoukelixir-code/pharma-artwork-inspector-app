"""Upload Leaflet: only the leaflet difference types (the QA checklist table, 69 rows).

Scope is exactly the difference types in that table and nothing else: no pixel diff, no barcodes, no images,
no page geometry, no tables, no codes. Each finding is labelled with its type and the checklist row number.
A point that cannot be read from the file is reported as Not Verifiable, never as Pass.

Text is read from the PDF text layer. A page with no usable text layer is read by OCR (English + Arabic when
installed); those findings are marked OCR and Requires Human Review, and font/size/bold/italic/underline/
strikethrough/colour of such a page stay Not Verifiable.
"""
import datetime
import difflib
from collections import Counter
import hashlib
import html
import io
import os
import re
import shutil
import subprocess
import tempfile

import pymupdf
from PIL import Image

from . import status as S
from .pdf_analysis import UnsupportedPDF
from .status import make

MAX_ROWS = 500
TOL_SIZE = 0.05
RED = (230, 20, 20)
ORANGE = (240, 140, 0)
OCR_DPI = 200
OCR_MIN_CONF = 45

# (id, Arabic label, English label, checklist row numbers)
TYPE_ROWS = [
    ("capital_small", "Capital / Small (حالة أول حرف)", "Capital / Small", (1, 69)),
    ("uppercase", "Uppercase (كل الحروف كبيرة)", "Uppercase", (2,)),
    ("mixed_case", "اختلاف حالة حرف داخل الكلمة", "Letter case inside a word", (3,)),
    ("bold", "Bold (عريض)", "Bold", (4,)),
    ("italic", "Italic (مائل)", "Italic", (5,)),
    ("underline", "Underline (تحته خط)", "Underline", (6,)),
    ("strike", "Strikethrough (مشطوب)", "Strikethrough", (7,)),
    ("space_in_word", "مسافة داخل الكلمة", "Space inside a word", (8,)),
    ("transposition", "تبديل أماكن الحروف", "Two letters swapped", (9,)),
    ("extra_char", "حرف زائد", "Extra letter", (10,)),
    ("missing_char", "حرف ناقص", "Missing letter", (11,)),
    ("substituted_char", "استبدال حرف", "Letter replaced", (12,)),
    ("letter_vs_digit", "حرف مقابل رقم", "Letter where a digit belongs", (13,)),
    ("repeated_char", "تكرار حرف", "Repeated letter", (14,)),
    ("trailing_space", "مسافة في النهاية", "Trailing space", (15,)),
    ("leading_space", "مسافة في البداية", "Leading space", (16,)),
    ("multi_space", "مسافتان أو أكثر بدل مسافة واحدة", "Double or extra space", (17, 21)),
    ("space_between_words", "مسافة بين كلمتين (موجودة في ملف وناقصة في الآخر)", "Space missing or added between two words", (18, 19, 20)),
    ("period", "نقطة", "Full stop", (22,)),
    ("comma", "فاصلة", "Comma", (23,)),
    ("semicolon", "فاصلة منقوطة", "Semicolon", (24,)),
    ("colon", "نقطتان", "Colon", (25,)),
    ("exclamation", "علامة تعجب", "Exclamation mark", (26,)),
    ("question", "علامة استفهام", "Question mark", (27,)),
    ("leading_dash", "شرطة في البداية", "Dash at the start", (28,)),
    ("trailing_dash", "شرطة في النهاية", "Dash at the end", (29,)),
    ("parentheses", "أقواس", "Brackets", (30,)),
    ("quotes", "علامات اقتباس", "Quotation marks", (31,)),
    ("dot_count", "عدد النقاط", "Number of dots", (32,)),
    ("at", "رمز @", "At sign", (33,)),
    ("hash", "رمز #", "Hash sign", (34,)),
    ("dollar", "رمز $", "Dollar sign", (35,)),
    ("underscore", "Underscore", "Underscore", (36,)),
    ("hyphen", "Hyphen", "Hyphen", (37,)),
    ("slash", "Slash", "Slash", (38,)),
    ("backslash", "Backslash", "Backslash", (39,)),
    ("plus", "Plus", "Plus", (40,)),
    ("equal", "Equal", "Equal sign", (41,)),
    ("asterisk", "Asterisk", "Asterisk", (42,)),
    ("digit_substitution", "اختلاف رقم داخل كلمة", "Digit changed inside a word", (43,)),
    ("number_change", "تغيير رقم", "Number changed", (44,)),
    ("thousands_separator", "فاصلة آلاف", "Thousands separator", (45,)),
    ("leading_zero", "صفر في البداية", "Leading zero", (46,)),
    ("trailing_zero_decimal", "صفر بعد العلامة العشرية", "Zero after the decimal point", (47,)),
    ("arabic_digits", "أرقام عربية وإنجليزية / أشكال الأرقام", "Arabic-Indic and Western digits", (48, 49)),
    ("fraction_form", "طريقة كتابة الكسر", "Fraction written differently", (50,)),
    ("O_vs_zero", "حرف O ورقم صفر", "Letter O and digit 0", (51,)),
    ("I_vs_l", "حرف I و l", "Letter I and letter l", (52,)),
    ("rn_vs_m", "حروف متشابهة بصريا (rn / m)", "Look-alike letters rn and m", (53,)),
    ("cyrillic_a", "حروف من لغات مختلفة (a)", "Latin a and Cyrillic a", (54,)),
    ("cyrillic_e", "حروف من لغات مختلفة (e)", "Latin e and Cyrillic e", (55,)),
    ("hyphen_vs_endash", "Hyphen و En Dash", "Hyphen and en dash", (56,)),
    ("hyphen_vs_emdash", "Hyphen و Em Dash", "Hyphen and em dash", (57,)),
    ("straight_vs_curly", "اقتباس مستقيم ومنحني", "Straight and curly quote", (58,)),
    ("colour", "لون الخط", "Text colour", (59,)),
    ("size", "حجم الخط", "Font size", (60,)),
    ("font", "نوع الخط", "Font family", (61,)),
    ("word_order", "تغيير ترتيب الكلمات", "Word order changed", (62, 68)),
    ("word_replaced", "استبدال كلمة", "Word replaced", (63,)),
    ("word_deleted", "حذف كلمة", "Word deleted", (64,)),
    ("word_added", "إضافة كلمة", "Word added", (65,)),
    ("line_break", "اختلاف فاصل السطر", "Line break moved", (66,)),
    ("tab_vs_space", "Tab بدل Space", "Tab instead of space", (67,)),
]
TYPES = {t[0]: t for t in TYPE_ROWS}
ATTR_TYPE = {"bold": "bold", "italic": "italic", "underline": "underline", "strike": "strike",
             "colour": "colour", "size": "size", "font": "font"}
PUNCT = {".": "period", ",": "comma", ";": "semicolon", ":": "colon", "!": "exclamation", "?": "question"}
SYMBOL = {"@": "at", "#": "hash", "$": "dollar", "_": "underscore", "-": "hyphen", "/": "slash",
          "\\": "backslash", "+": "plus", "=": "equal", "*": "asterisk"}
DASHES = {"-": "hyphen", "\u2010": "hyphen", "\u2011": "hyphen", "\u2012": "figure", "\u2013": "en", "\u2014": "em", "\u2212": "minus"}
QUOTES = {"'": "straight", "\u2019": "curly", "\u2018": "curly", "`": "straight", '"': "straight", "\u201c": "curly", "\u201d": "curly"}
CONFUSABLE = {("O", "0"): "O_vs_zero", ("0", "O"): "O_vs_zero", ("o", "0"): "O_vs_zero", ("0", "o"): "O_vs_zero",
              ("I", "l"): "I_vs_l", ("l", "I"): "I_vs_l", ("I", "1"): None, ("1", "I"): None}
CYRILLIC = {"\u0430": ("a", "cyrillic_a"), "\u0435": ("e", "cyrillic_e")}
VULGAR = "\u00bd\u2153\u00bc\u00be\u2154\u215b\u215c\u215d\u215e"


def _lab(tid):
    t = TYPES[tid]
    return f"{t[2]} / {t[1]} (row {', '.join(str(r) for r in t[3])})"


# ---------------------------------------------------------------- classification
def _is_ar_digit(c):
    return "\u0660" <= c <= "\u0669" or "\u06f0" <= c <= "\u06f9"


def _ascii_digits(s):
    out = []
    for c in s:
        if "\u0660" <= c <= "\u0669":
            out.append(chr(ord(c) - 0x0660 + 48))
        elif "\u06f0" <= c <= "\u06f9":
            out.append(chr(ord(c) - 0x06f0 + 48))
        else:
            out.append(c)
    return "".join(out)


def _numeric(s):
    return bool(re.fullmatch(r"[\d\u0660-\u0669\u06f0-\u06f9][\d\u0660-\u0669\u06f0-\u06f9.,\u066b\u066c ]*", s.strip()))


def _desep(s):
    return re.sub(r"[,.\u066c\u066b ]", "", _ascii_digits(s.strip()))


def _case_type(a, b):
    if a.casefold() != b.casefold():
        return "substituted_char"
    if b.isupper() and not a.isupper():
        return "uppercase"
    if a.isupper() and not b.isupper():
        return "uppercase"
    starts = {m.start() for m in re.finditer(r"\b\w", a)}
    d = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    if d and all(i in starts for i in d):
        return "capital_small"
    return "mixed_case"


def _numbers(a, b):
    """Number-family types: fraction form, Arabic-Indic digits, thousands separator, leading/trailing zero."""
    sa, sb = a.strip(), b.strip()
    if not sa or not sb:
        return None
    if (sa in VULGAR and re.fullmatch(r"\d+\s*/\s*\d+", sb)) or (sb in VULGAR and re.fullmatch(r"\d+\s*/\s*\d+", sa)):
        return "fraction_form"
    if any(_is_ar_digit(c) for c in sa + sb):
        if _ascii_digits(sa) == _ascii_digits(sb):
            return "arabic_digits"
    if _numeric(sa) and _numeric(sb):
        if _desep(sa) == _desep(sb) and sa != sb:
            if re.search(r"\d[,.\u066c]\d", sa) or re.search(r"\d[,.\u066c]\d", sb):
                if re.fullmatch(r"\d+\.\d+", _ascii_digits(sa)) and re.fullmatch(r"\d+\.\d+", _ascii_digits(sb)):
                    return "trailing_zero_decimal"
                return "thousands_separator"
        da, db = _ascii_digits(sa).replace(",", ""), _ascii_digits(sb).replace(",", "")
        if da.lstrip("0") == db.lstrip("0") and da != db:
            return "leading_zero"
        if re.fullmatch(r"\d+\.\d+", da) and re.fullmatch(r"\d+\.\d+", db) and float(da) == float(db):
            return "trailing_zero_decimal"
        return "number_change"
    return None


def _dash_quote(a, b):
    if len(a) == 1 and len(b) == 1:
        if a in DASHES and b in DASHES and a != b:
            if "en" in (DASHES[a], DASHES[b]):
                return "hyphen_vs_endash"
            if "em" in (DASHES[a], DASHES[b]):
                return "hyphen_vs_emdash"
            return None
        if a in QUOTES and b in QUOTES and a != b:
            return "straight_vs_curly" if QUOTES[a] != QUOTES[b] else "quotes"
    return None


def _confusable(a, b):
    if a.casefold() == b.casefold():
        return None
    if (a, b) in CONFUSABLE and CONFUSABLE[(a, b)]:
        return CONFUSABLE[(a, b)]
    if len(a) == 1 and len(b) == 1:
        if (a in CYRILLIC and CYRILLIC[a][0] == b.casefold()) or (b in CYRILLIC and CYRILLIC[b][0] == a.casefold()):
            return CYRILLIC[a][1] if a in CYRILLIC else CYRILLIC[b][1]
    fa, fb = a.casefold(), b.casefold()
    if abs(len(fa) - len(fb)) == 1 and (fa.replace("rn", "m") == fb or fb.replace("rn", "m") == fa):
        return "rn_vs_m"
    return None


def _transposition(a, b):
    if len(a) == len(b) and a != b:
        d = [i for i in range(len(a)) if a[i] != b[i]]
        if len(d) == 2 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]]:
            return "transposition"
    return None


def _length_change(a, b):
    """Exactly one inserted or dropped character explains the difference."""
    if len(b) == len(a) + 1:
        for k in range(len(b)):
            if b[:k] + b[k + 1:] == a and b[k].isalnum():
                if (k + 1 < len(b) and b[k] == b[k + 1]) or (k > 0 and b[k] == b[k - 1]):
                    return "repeated_char"
                return "extra_char"
    if len(a) == len(b) + 1:
        for k in range(len(a)):
            if a[:k] + a[k + 1:] == b and a[k].isalnum():
                if (k + 1 < len(a) and a[k] == a[k + 1]) or (k > 0 and a[k] == a[k - 1]):
                    return "repeated_char"
                return "missing_char"
    return None


def _dot_count(a, b):
    if a.rstrip(".") == b.rstrip(".") and a.rstrip(".") != a and b.rstrip(".") != b and a != b:
        return "dot_count"
    return None


def _single_char(x, y):
    """Type for a one-character replacement."""
    if x.isdigit() and y.isdigit():
        if _is_ar_digit(x) != _is_ar_digit(y):
            return "arabic_digits"
        return "number_change"
    if x.isdigit() != y.isdigit():
        return "letter_vs_digit"
    t = _dash_quote(x, y) or _confusable(x, y)
    if t:
        return t
    if x.casefold() == y.casefold():
        return _case_type(x, y)
    if x in PUNCT or y in PUNCT:
        return PUNCT.get(y) or PUNCT.get(x)
    if x in SYMBOL or y in SYMBOL:
        return SYMBOL.get(y) or SYMBOL.get(x)
    return "substituted_char"


def _introduced(ch, pos, other, adding=False):
    """Type for a character present on one side only. adding = the character is on the Candidate side."""
    if ch.strip() == "":
        if adding and ((pos > 0 and other[pos - 1] == " ") or (pos < len(other) and other[pos] == " ")):
            return "multi_space"
        left, right = other[:pos], other[pos:]
        if pos == 0:
            return "leading_space"
        if pos >= len(other):
            return "trailing_space"
        return "space_between_words" if (len(left) >= 2 and len(right) >= 2) else "space_in_word"
    if ch == "-" and pos == 0:
        return "leading_dash"
    if ch == "-" and pos >= len(other):
        return "trailing_dash"
    if ch in PUNCT:
        return PUNCT[ch]
    if ch in SYMBOL:
        return SYMBOL[ch]
    if ch in "()[]{}":
        return "parentheses"
    if ch in QUOTES:
        return "quotes"
    return "extra_char"


def classify_pair(a, b):
    """Classify one difference between two strings. Returns [(type_id, detail)]."""
    if a == b:
        return []
    detail = f"Reference '{a}' | Candidate '{b}'"
    wa, wb = a.split(), b.split()
    if len(wa) > 1 and len(wb) > 1 and wa != wb and sorted(wa) == sorted(wb):
        return [("word_order", detail)]
    for fn in (_numbers, _dash_quote, _confusable, _transposition, _length_change, _dot_count):
        t = fn(a, b)
        if t:
            return [(t, detail)]
    if a.casefold() == b.casefold():
        return [(_case_type(a, b), detail)]
    if len(a) == len(b) == 1:
        return [(_single_char(a, b), detail)]
    if len(a) > 1 and len(b) > 1 and difflib.SequenceMatcher(None, a.casefold(), b.casefold(), autojunk=False).ratio() < 0.5:
        return [("word_replaced", detail)]
    out, seen = [], set()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            x, y = a[i1:i2], b[j1:j2]
            if x.casefold() == y.casefold():
                t = _case_type(x, y)
            elif len(x) == len(y) == 1:
                t = _single_char(x, y)
            else:
                t = "substituted_char"
        elif tag == "insert":
            y = b[j1:j2]
            t = "word_added" if (len(y) > 1 and y.strip()) else _introduced(y[0], i1, a, True)
        else:
            x = a[i1:i2]
            t = "word_deleted" if (len(x) > 1 and x.strip()) else _introduced(x[0], i1, a)
        if t == "number_change" and re.search(r"[^\W\d_]", a) and re.search(r"[^\W\d_]", b):
            t = "digit_substitution"
        if t not in seen:
            seen.add(t)
            out.append((t, detail))
    return out or [("substituted_char", detail)]


# ---------------------------------------------------------------- extraction
def _hlines(draws):
    """Horizontal rules on the page (underline and strikethrough are drawn, not font attributes)."""
    segs = []
    for d in draws:
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                ax, ay, bx, by = float(a[0]), float(a[1]), float(b[0]), float(b[1])
                if abs(ay - by) < 0.8 and abs(ax - bx) > 1.5:
                    segs.append((min(ax, bx), max(ax, bx), (ay + by) / 2))
            elif it[0] == "re":
                r = it[1]
                h, w = float(r[3]) - float(r[1]), float(r[2]) - float(r[0])
                if h < 1.8 and w > 2:
                    segs.append((float(r[0]), float(r[2]), (float(r[1]) + float(r[3])) / 2))
    return segs


def _has_rule(bbox, segs, lo, hi):
    x0, y0, x1, y1 = bbox
    h, w = max(y1 - y0, 0.1), max(x1 - x0, 0.1)
    for sx0, sx1, sy in segs:
        if y0 + lo * h <= sy <= y0 + hi * h and (min(x1, sx1) - max(x0, sx0)) / w >= 0.6:
            return True
    return False


def _family(font):
    f = font.split("+")[-1]
    return re.sub(r"[-,](Bold|Italic|Oblique|BoldItalic|BoldOblique|Regular|MT|PS)+.*$", "", f, flags=re.I)


def _style_of(span, segs):
    b = span["bbox"]
    bold = bool(span["flags"] & 16) or bool(re.search(r"bold|black|heavy|semibold", span["font"], re.I))
    italic = bool(span["flags"] & 2) or bool(re.search(r"italic|oblique", span["font"], re.I))
    return (_family(span["font"]), round(span["size"], 1), bold, italic,
            _has_rule(b, segs, 0.80, 1.25), _has_rule(b, segs, 0.25, 0.75), "#%06x" % span["color"])


def extract(data):
    """Per-page tokens with their exact characters, spacing and style. Raises UnsupportedPDF when locked."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UnsupportedPDF(f"the PDF could not be opened ({exc})")
    if doc.needs_pass:
        doc.close()
        raise UnsupportedPDF("the PDF is password-protected")
    pages = []
    for page in doc:
        drawings = page.get_cdrawings()
        segs = _hlines(drawings)
        tokens, lineno = [], 0
        raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP, sort=True)
        for block in raw["blocks"]:
            for line in block.get("lines", []):
                lineno += 1
                sep, cur = "", None
                for sp in line["spans"]:
                    st = _style_of(sp, segs)
                    for ch in sp["chars"]:
                        c = ch["c"]
                        if c.isspace() or c in "\u00a0\u200b\ufeff":
                            if cur is not None:
                                tokens.append(cur)
                                cur = None
                            sep += "\t" if c == "\t" else " "
                            continue
                        b = ch["bbox"]
                        if cur is None:
                            cur = {"text": c, "sep": sep, "line": lineno, "bbox": [b[0], b[1], b[2], b[3]], "styles": {st}}
                            sep = ""
                        else:
                            cur["text"] += c
                            cur["bbox"] = [min(cur["bbox"][0], b[0]), min(cur["bbox"][1], b[1]),
                                           max(cur["bbox"][2], b[2]), max(cur["bbox"][3], b[3])]
                            cur["styles"].add(st)
                if cur is not None:
                    tokens.append(cur)
                if sep and tokens and tokens[-1]["line"] == lineno:
                    tokens[-1]["trail"] = sep
        prev = None
        for t in tokens:
            t.setdefault("trail", "")
            t["key"] = t["text"].casefold()
            t["line_start"] = t["line"] != (prev["line"] if prev else None)
            prev = t
        for i, t in enumerate(tokens):
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            t["line_end"] = nxt is None or nxt["line"] != t["line"]
        gaps = [t["bbox"][0] - tokens[i - 1]["bbox"][2] for i, t in enumerate(tokens)
                if i and t["line"] == tokens[i - 1]["line"] and t["sep"] == " "]
        gaps = sorted(g for g in gaps if 0.3 < g < 40)
        space_w = gaps[len(gaps) // 2] if gaps else 0
        pages.append({"w": page.rect.width, "h": page.rect.height, "tokens": tokens,
                      "space_w": space_w, "rules": len(segs), "draws": len(drawings),
                      "imgs": len(page.get_images(full=True))})
    doc.close()
    return pages


# ---------------------------------------------------------------- token comparison
def _finding(tid, page, a_text, b_text, detail, source, ba=None, bb=None, ocr=False):
    t = TYPES[tid]
    return {"type_id": tid, "type_ar": t[1], "type_en": t[2], "rows": t[3], "page": page,
            "ref_text": a_text, "cand_text": b_text, "detail": detail,
            "status": S.REVIEW if ocr else S.FAIL, "source": source, "bbox_ref": ba, "bbox_cand": bb}


def _attr_checks(a, b, page, source):
    out = []
    keys = ("font", "size", "bold", "italic", "underline", "strike", "colour")
    for k, name in enumerate(keys):
        va = {s[k] for s in a["styles"]}
        vb = {s[k] for s in b["styles"]}
        if va != vb:
            fa = ", ".join(sorted(str(v) for v in va))
            fb = ", ".join(sorted(str(v) for v in vb))
            out.append(_finding(ATTR_TYPE[name], page, a["text"], b["text"],
                                f"Reference {name} {fa} | Candidate {fb}", source, a["bbox"], b["bbox"]))
    return out


def _space_checks(a, b, page, source, space_w_a, space_w_b, prev_a, prev_b):
    out = []
    sa, sb = a.get("sep", ""), b.get("sep", "")
    if "\t" in sa or "\t" in sb:
        out.append(_finding("tab_vs_space", page, a["text"], b["text"],
                            f"Tab character in {'Reference' if chr(9) in sa else 'Candidate'} where the other file has a space",
                            source, a["bbox"], b["bbox"]))
        return out
    na, nb = len(sa), len(sb)
    if na != nb:
        if a.get("line_start") and b.get("line_start"):
            out.append(_finding("leading_space", page, a["text"], b["text"],
                                f"Leading space in {'Reference' if na else 'Candidate'} only", source, a["bbox"], b["bbox"]))
        elif (na == 0) != (nb == 0):
            out.append(_finding("space_between_words", page, a["text"], b["text"],
                                f"{'No' if na == 0 else 'A'} space before this word in Reference, "
                                f"{'no' if nb == 0 else 'a'} space in Candidate", source, a["bbox"], b["bbox"]))
        else:
            out.append(_finding("multi_space", page, a["text"], b["text"],
                                f"{na} space(s) before this word in Reference, {nb} in Candidate", source, a["bbox"], b["bbox"]))
    elif na == 1 and space_w_a and space_w_b and prev_a and prev_b:
        ga, gb = a["bbox"][0] - prev_a["bbox"][2], b["bbox"][0] - prev_b["bbox"][2]
        if ga >= 2.5 * space_w_a and gb <= 1.6 * space_w_b:
            f = _finding("tab_vs_space", page, a["text"], b["text"],
                         f"No tab character in the PDF, but the gap is {ga:.1f} pt in Reference and {gb:.1f} pt in Candidate "
                         f"(a space is about {space_w_a:.1f} pt). Geometric hint only: check visually.", source, a["bbox"], b["bbox"])
            f["status"] = S.REVIEW
            out.append(f)
        elif gb >= 2.5 * space_w_b and ga <= 1.6 * space_w_a:
            f = _finding("tab_vs_space", page, a["text"], b["text"],
                         f"No tab character in the PDF, but the gap is {gb:.1f} pt in Candidate and {ga:.1f} pt in Reference "
                         f"(a space is about {space_w_b:.1f} pt). Geometric hint only: check visually.", source, a["bbox"], b["bbox"])
            f["status"] = S.REVIEW
            out.append(f)
    if a.get("line_start") != b.get("line_start"):
        out.append(_finding("line_break", page, a["text"], b["text"],
                            "This word starts a new line in " + ("Reference only" if a.get("line_start") else "Candidate only"),
                            source, a["bbox"], b["bbox"]))
    if a.get("line_end") and b.get("line_end"):
        ta, tb = a.get("trail", ""), b.get("trail", "")
        if (ta != "") != (tb != ""):
            out.append(_finding("trailing_space", page, a["text"], b["text"],
                                f"Trailing space in {'Reference' if ta else 'Candidate'} only", source, a["bbox"], b["bbox"]))
    return out


def _compare_tokens(ta, tb, page, source, ocr=False, sw=(0, 0)):
    finds = []
    ka = [t["key"] for t in ta]
    kb = [t["key"] for t in tb]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                a, b = ta[i1 + k], tb[j1 + k]
                if a["text"] != b["text"]:
                    for tid, det in classify_pair(a["text"], b["text"]):
                        finds.append(_finding(tid, page, a["text"], b["text"], det, source, a["bbox"], b["bbox"], ocr))
                if not ocr:
                    finds += _attr_checks(a, b, page, source)
                    finds += _space_checks(a, b, page, source, sw[0], sw[1],
                                           ta[i1 + k - 1] if i1 + k else None, tb[j1 + k - 1] if j1 + k else None)
            continue
        A, B = ta[i1:i2], tb[j1:j2]
        atxt = " ".join(t["text"] for t in A)
        btxt = " ".join(t["text"] for t in B)
        ba = A[0]["bbox"] if A else None
        bb = B[0]["bbox"] if B else None
        if tag == "delete":
            finds.append(_finding("word_deleted", page, atxt, "-", f"Word(s) only in Reference: '{atxt}'", source, ba, None, ocr))
        elif tag == "insert":
            finds.append(_finding("word_added", page, "-", btxt, f"Word(s) only in Candidate: '{btxt}'", source, None, bb, ocr))
        elif len(A) > 1 and len(B) > 1 and sorted(ka[i1:i2]) == sorted(kb[j1:j2]):
            finds.append(_finding("word_order", page, atxt, btxt, f"Same words in a different order", source, ba, bb, ocr))
        elif len(A) == 1 and len(B) == 1:
            for tid, det in classify_pair(A[0]["text"], B[0]["text"]):
                finds.append(_finding(tid, page, atxt, btxt, det, source, ba, bb, ocr))
            if not ocr:
                finds += _attr_checks(A[0], B[0], page, source)
        else:
            if atxt.casefold() == btxt.casefold():
                for tid, det in classify_pair(atxt, btxt):
                    finds.append(_finding(tid, page, atxt, btxt, det, source, ba, bb, ocr))
            else:
                for tid, det in classify_pair(atxt, btxt):
                    finds.append(_finding(tid, page, atxt, btxt, det, source, ba, bb, ocr))
    adds = [f for f in finds if f["type_id"] == "word_added"]
    dels = [f for f in finds if f["type_id"] == "word_deleted"]
    for x in adds:
        for y in dels:
            if x["cand_text"].casefold() == y["ref_text"].casefold():
                for f in (x, y):
                    finds.remove(f)
                if x["cand_text"] == y["ref_text"]:
                    finds.append(_finding("word_order", page, y["ref_text"], x["cand_text"],
                                          "The same word sits in a different place", source,
                                          y["bbox_ref"], x["bbox_cand"], ocr))
                else:
                    for tid, det in classify_pair(y["ref_text"], x["cand_text"]):
                        finds.append(_finding(tid, page, y["ref_text"], x["cand_text"], det, source,
                                              y["bbox_ref"], x["bbox_cand"], ocr))
                break
    return finds


# ---------------------------------------------------------------- OCR route for pages with no text layer
def _langs():
    if not shutil.which("tesseract"):
        return None
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=20).stdout.split()
    except Exception:
        return None
    langs = [l for l in ("eng", "ara") if l in out]
    return "+".join(langs) or None


def _render_gray(data, idx):
    doc = pymupdf.open(stream=data, filetype="pdf")
    pix = doc[idx].get_pixmap(dpi=OCR_DPI, alpha=False, colorspace=pymupdf.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    doc.close()
    return img


def _ocr_words(img, lang):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "p.png")
        img.save(path)
        try:
            r = subprocess.run(["tesseract", path, "stdout", "-l", lang, "--psm", "3", "tsv"],
                               capture_output=True, text=True, timeout=240)
        except Exception:
            return None
    s = 72.0 / OCR_DPI
    words = []
    for line in r.stdout.splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        try:
            conf = float(f[10])
            l, t, w, h = (int(f[i]) for i in (6, 7, 8, 9))
            ln = int(f[4])
        except ValueError:
            continue
        if conf < OCR_MIN_CONF:
            continue
        words.append({"text": f[11].strip(), "conf": conf, "line": ln,
                      "bbox": [l * s, t * s, (l + w) * s, (t + h) * s]})
    return words


def _ocr_tokens(words):
    toks = []
    prev = None
    for w in words:
        t = {"text": w["text"], "key": w["text"].casefold(), "sep": "", "line": w["line"], "bbox": w["bbox"],
             "styles": set(), "trail": "", "ocr": True, "conf": w["conf"]}
        t["line_start"] = w["line"] != (prev["line"] if prev else None)
        toks.append(t)
        prev = t
    for i, t in enumerate(toks):
        t["line_end"] = i + 1 == len(toks) or toks[i + 1]["line"] != t["line"]
    return toks



# ---------------------------------------------------------------- side-by-side text comparison
def _style_diff(a, b):
    keys = ("font", "size", "bold", "italic", "underline", "strike", "colour")
    return any({s[k] for s in a["styles"]} != {s[k] for s in b["styles"]} for k in range(len(keys)))


def _space_diff(a, b):
    return a.get("sep", "") != b.get("sep", "") or (a.get("line_end") and b.get("line_end")
                                                     and (a.get("trail", "") != "") != (b.get("trail", "") != ""))


def _char_segments(a, b):
    """Character-level segments for one changed phrase: what to show on each side."""
    sa, sb = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            sa.append((a[i1:i2], "eq")); sb.append((b[j1:j2], "eq"))
        elif tag == "replace":
            sa.append((a[i1:i2], "chg")); sb.append((b[j1:j2], "chg"))
        elif tag == "delete":
            sa.append((a[i1:i2], "del"))
        else:
            sb.append((b[j1:j2], "ins"))
    return sa, sb


def _diff_page(ta, tb, ocr):
    """Aligned lines for the side-by-side view: every word marked equal, changed, deleted, added or format-only."""
    sm = difflib.SequenceMatcher(None, [t["key"] for t in ta], [t["key"] for t in tb], autojunk=False)
    items = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                a, b = ta[i1 + k], tb[j1 + k]
                if a["text"] != b["text"]:
                    items.append({"a": a, "b": b, "cls": "chg", "types": [t for t, _ in classify_pair(a["text"], b["text"])]})
                elif not ocr and (_style_diff(a, b) or _space_diff(a, b)):
                    items.append({"a": a, "b": b, "cls": "fmt", "types": ["fmt"]})
                else:
                    items.append({"a": a, "b": b, "cls": "eq", "types": []})
        elif tag == "replace":
            A, B = ta[i1:i2], tb[j1:j2]
            ja, jb = "".join(t["text"] for t in A), "".join(t["text"] for t in B)
            if len(A) != len(B) and ja.casefold() == jb.casefold():
                ta_join = " ".join(t["text"] for t in A)
                tb_join = " ".join(t["text"] for t in B)
                sa, sb = _char_segments(ta_join, tb_join)
                items.append({"a": A[0], "b": B[0], "cls": "chg",
                              "types": [t for t, _ in classify_pair(ta_join, tb_join)],
                              "ref_segs": sa, "cand_segs": sb})
                continue
            m = min(len(A), len(B))
            for k in range(m):
                a, b = A[k], B[k]
                items.append({"a": a, "b": b, "cls": "chg", "types": [t for t, _ in classify_pair(a["text"], b["text"])]})
            for k in range(m, len(A)):
                items.append({"a": A[k], "b": None, "cls": "del", "types": ["word_deleted"]})
            for k in range(m, len(B)):
                items.append({"a": None, "b": B[k], "cls": "ins", "types": ["word_added"]})
        elif tag == "delete":
            for k in range(i1, i2):
                items.append({"a": ta[k], "b": None, "cls": "del", "types": ["word_deleted"]})
        else:
            for k in range(j1, j2):
                items.append({"a": None, "b": tb[k], "cls": "ins", "types": ["word_added"]})
    rows, cur = [], None
    for it in items:
        a, b = it["a"], it["b"]
        if cur is None or (a and a["line"] != cur["ref_line"]) or (b and b["line"] != cur["cand_line"]):
            if cur:
                rows.append(cur)
            cur = {"ref_line": a["line"] if a else None, "cand_line": b["line"] if b else None,
                   "ref": [], "cand": [], "types": [], "cls": set()}
        if it.get("ref_segs"):
            cur["ref"] += it["ref_segs"]
            cur["cand"] += it["cand_segs"]
        else:
            if a:
                cur["ref"].append((a["text"], it["cls"]))
            if b:
                cur["cand"].append((b["text"], it["cls"]))
        if a:
            cur["ref_line"] = a["line"]
        if b:
            cur["cand_line"] = b["line"]
        if it["cls"] != "eq":
            cur["cls"].add(it["cls"])
            for t in it["types"]:
                if t not in cur["types"]:
                    cur["types"].append(t)
    if cur:
        rows.append(cur)
    return rows


def _short(tid):
    if tid == "fmt":
        return "format change"
    t = TYPES[tid]
    return f"{t[1]} ({', '.join(str(r) for r in t[3])})"


def _seg(segments, side):
    out = []
    for text, cls in segments:
        e = "&nbsp;" if (cls in ("del", "ins", "chg") and text.strip() == "") else html.escape(text)
        if cls == "eq":
            out.append(e)
        elif cls == "chg":
            out.append(f"<del class='chg'>{e}</del>" if side == "ref" else f"<ins class='chg'>{e}</ins>")
        elif cls == "fmt":
            out.append(f"<span class='fmt'>{e}</span>")
        elif cls == "del":
            out.append(f"<del>{e}</del>" if side == "ref" else "<span class='ph'>[missing]</span>")
        elif cls == "ins":
            out.append("<span class='ph'>[added]</span>" if side == "ref" else f"<ins>{e}</ins>")
    return " ".join(out)


def diff_html(pages):
    """The side-by-side comparison as one HTML block (two text columns, every difference marked)."""
    out = []
    for p in pages:
        if not p["rows"]:
            continue
        out.append(f"<div class='lf-page'>Page {p['page']}"
                   + (" (read by OCR)" if p.get("source") == "OCR" else "") + "</div>")
        out.append("<table class='lf'><thead><tr><th>#</th><th>Reference text</th><th>#</th><th>Candidate text</th>"
                   "<th>Difference</th></tr></thead><tbody>")
        for r in p["rows"]:
            if "chg" in r["cls"] or "del" in r["cls"] or "ins" in r["cls"]:
                cls = "r-chg"
            elif "fmt" in r["cls"]:
                cls = "r-fmt"
            else:
                cls = "r-eq"
            badge = " &middot; ".join(html.escape(_short(t)) for t in r["types"])
            out.append(f"<tr class='{cls}'><td class='ln'>{r['ref_line'] or ''}</td><td dir='auto'>{_seg(r['ref'], 'ref')}</td>"
                       f"<td class='ln'>{r['cand_line'] or ''}</td><td dir='auto'>{_seg(r['cand'], 'cand')}</td>"
                       f"<td class='bd'>{badge}</td></tr>")
        out.append("</tbody></table>")
    return "".join(out)


DIFF_CSS = """<style>
.lf{width:100%;border-collapse:collapse;font-size:13px;margin:4px 0 18px}
.lf th{background:#eef1f4;text-align:left;padding:4px 6px;border:1px solid #d5d9de;font-weight:600}
.lf td{border:1px solid #e2e5e9;padding:4px 6px;vertical-align:top;line-height:1.5}
.lf td.ln{width:34px;color:#8a8f96;text-align:right;font-variant-numeric:tabular-nums}
.lf td.bd{width:230px;font-size:12px;color:#8a3b00}
.lf tr.r-eq td{background:#fff}
.lf tr.r-chg td{background:#fff6f6}
.lf tr.r-fmt td{background:#fffaf0}
.lf del{background:#ffd9d9;color:#a00000;text-decoration:line-through;padding:0 1px}
.lf ins{background:#d8f5d8;color:#0a6b0a;text-decoration:none;padding:0 1px;border-bottom:2px solid #0a6b0a}
.lf .fmt{background:#ffe9c7;border-bottom:2px solid #d98200}
.lf .ph{color:#a00000;font-size:11px;font-style:italic;background:#f4f4f4;padding:0 2px}
.lf-page{font-weight:700;margin:14px 0 4px}
</style>"""


# ---------------------------------------------------------------- run
def _region(bb, color, s, pad=2):
    return {"x": int(bb[0] * s) - pad, "y": int(bb[1] * s) - pad,
            "w": int((bb[2] - bb[0]) * s) + 2 * pad, "h": int((bb[3] - bb[1]) * s) + 2 * pad, "color": color}


def run(ref_bytes, cand_bytes, dpi=110, do_ocr=True):
    A, B = extract(ref_bytes), extract(cand_bytes)
    n = min(len(A), len(B))
    s = dpi / 72.0
    lang = _langs() if do_ocr else None
    findings, notes, diff_pages = [], [], []
    overlays = {}
    for pi in range(n):
        a, b = A[pi], B[pi]
        pg = pi + 1
        ta, tb = a["tokens"], b["tokens"]
        thin = (min(len(ta), len(tb)) < 3 and (min(a["draws"], b["draws"]) > 20 or min(a["imgs"], b["imgs"]) > 0)) \
            or (min(len(ta), len(tb)) < 20 and min(a["draws"], b["draws"]) > 200)
        ra, rb = [], []
        if thin:
            if not do_ocr:
                notes.append(_note(pg, "OCR was switched off and this page has no usable text layer: the leaflet points could not be read."))
            elif not lang:
                notes.append(_note(pg, "No usable text layer on this page and OCR is not available on this server: the leaflet points could not be read. Compare this page visually."))
            else:
                ia, ib = _render_gray(ref_bytes, pi), _render_gray(cand_bytes, pi)
                wa, wb = _ocr_words(ia, lang), _ocr_words(ib, lang)
                if not wa or not wb:
                    notes.append(_note(pg, f"OCR ({lang}) read no words on this page: the leaflet points could not be read as text. Compare this page visually."))
                else:
                    oa, ob = _ocr_tokens(wa), _ocr_tokens(wb)
                    finds = _compare_tokens(oa, ob, pg, "OCR", ocr=True)
                    diff_pages.append({"page": pg, "rows": _diff_page(oa, ob, True), "source": "OCR"})
                    conf = min(min(w["conf"] for w in wa), min(w["conf"] for w in wb))
                    notes.append(_note(pg, f"No text layer: wording read by OCR ({lang}), lowest word confidence {conf:.0f}%. "
                                           f"Every finding from this page is OCR-derived and must be confirmed visually. "
                                           f"Font, size, bold, italic, underline, strikethrough and colour on this page are NOT VERIFIABLE.", S.REVIEW))
                    findings += finds
                    for f in finds:
                        if f["bbox_ref"]:
                            ra.append(_region(f["bbox_ref"], ORANGE if f["type_id"] in ATTR_TYPE.values() else RED, s))
                        if f["bbox_cand"]:
                            rb.append(_region(f["bbox_cand"], ORANGE if f["type_id"] in ATTR_TYPE.values() else RED, s))
        else:
            finds = _compare_tokens(ta, tb, pg, "native PDF", sw=(a["space_w"], b["space_w"]))
            diff_pages.append({"page": pg, "rows": _diff_page(ta, tb, False), "source": "native PDF"})
            findings += finds
            for f in finds:
                col = ORANGE if f["type_id"] in ATTR_TYPE.values() else RED
                if f["bbox_ref"]:
                    ra.append(_region(f["bbox_ref"], col, s))
                if f["bbox_cand"]:
                    rb.append(_region(f["bbox_cand"], col, s))
        if ra or rb:
            overlays[f"{pg} Reference"] = (_render_rgb(ref_bytes, pi, dpi), ra)
            overlays[f"{pg} Candidate"] = (_render_rgb(cand_bytes, pi, dpi), rb)
    if len(A) != len(B):
        notes.append(_note(None, f"Page count differs: Reference {len(A)} page(s), Candidate {len(B)} page(s). "
                                 f"Only the {n} common page(s) were compared."))
    rows = _rows(findings, notes, n, len(A), len(B))
    counts = {st: sum(1 for r in rows if r["status"] == st) for st in S.ALL}
    if counts[S.FAIL]:
        overall = f"Differences found: {counts[S.FAIL]} leaflet difference(s)"
    elif counts[S.REVIEW] or counts[S.NOT_VERIFIABLE]:
        overall = "No differences in the checks that ran. Items remain unverified: human review required"
    else:
        overall = "No differences found in the leaflet points (human review still mandatory)"
    res = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
           "reference": {"sha256": hashlib.sha256(ref_bytes).hexdigest(), "pages": len(A),
                         "metadata": {"page size": f"{A[0]['w']:.0f}x{A[0]['h']:.0f} pt" if A else ""}},
           "candidate": {"sha256": hashlib.sha256(cand_bytes).hexdigest(), "pages": len(B),
                         "metadata": {"page size": f"{B[0]['w']:.0f}x{B[0]['h']:.0f} pt" if B else ""}},
           "settings": {"mode": "Upload Leaflet: the leaflet difference types only", "dpi": dpi, "ocr": bool(do_ocr and lang), "ocr_lang": lang},
           "overall": overall, "counts": counts, "rows": rows,
           "findings": findings, "notes": notes, "coverage": coverage(A, B, n, lang),
           "diff": {"pages": diff_pages, "summary": _summary(diff_pages, findings)}}
    return res, overlays


def _summary(diff_pages, findings):
    changed = sum(1 for p in diff_pages for r in p["rows"] if r["cls"] & {"chg", "del", "ins"})
    fmt = sum(1 for p in diff_pages for r in p["rows"] if r["cls"] == {"fmt"})
    total_lines = sum(len(p["rows"]) for p in diff_pages)
    by_type = Counter(f["type_id"] for f in findings)
    return {"changed_lines": changed, "format_lines": fmt, "lines": total_lines,
            "differences": len(findings), "by_type": by_type.most_common()}


def _render_rgb(data, idx, dpi):
    doc = pymupdf.open(stream=data, filetype="pdf")
    pix = doc[idx].get_pixmap(dpi=dpi, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    doc.close()
    return img


def _note(page, text, status=S.NOT_VERIFIABLE):
    return {"page": page, "text": text, "status": status}


def _rows(findings, notes, n, na, nb):
    rows = [make("Scope of this tab", S.PASS,
                 "Only the leaflet difference types of the checklist (69 rows) are compared here: wording, letter case, "
                 "character-level errors, spacing, punctuation, symbols, numbers, look-alike characters, dash and quote forms, "
                 "bold, italic, underline, strikethrough, colour, size, font, word order, word added/removed, line break and tab. "
                 "No other check runs in this tab.", None, "scope")]
    rows.append(make("Page count", S.PASS if na == nb else S.FAIL, f"Reference {na}, Candidate {nb}", None))
    for nt in notes:
        rows.append(make("Reading this page", nt["status"], nt["text"], nt["page"], "note"))
    for f in findings:
        rows.append(make(_lab(f["type_id"]), f["status"],
                         f"{f['detail']} (page {f['page']}, {f['source']})", f["page"], f["source"]))
    return rows


def coverage(A, B, n, lang):
    """Every checklist row: was it checked in this run, and how. Never Pass for a point that was not read."""
    def text_ok(i):
        return not (min(len(A[i]["tokens"]), len(B[i]["tokens"])) < 3
                    and (min(A[i]["draws"], B[i]["draws"]) > 20 or min(A[i]["imgs"], B[i]["imgs"]) > 0)
                    or (min(len(A[i]["tokens"]), len(B[i]["tokens"])) < 20
                        and min(A[i]["draws"], B[i]["draws"]) > 200))
    text_pages = sum(1 for i in range(n) if text_ok(i))
    ocr_pages = n - text_pages
    spacing = {"leading_space", "trailing_space", "multi_space", "space_between_words", "space_in_word", "tab_vs_space"}
    out = []
    for tid, ar, en, rows_ in TYPE_ROWS:
        if tid in ATTR_TYPE.values():
            if text_pages == 0:
                state, how = S.NOT_VERIFIABLE, "No text layer: font, size, bold, italic, underline, strikethrough and colour cannot be read from an image, and OCR cannot prove them."
            elif ocr_pages:
                state, how = S.REVIEW, f"Checked on the {text_pages} page(s) with a text layer; NOT checked on the {ocr_pages} page(s) read by OCR."
            else:
                state, how = S.PASS, f"Checked on all {text_pages} page(s) from the text layer."
        elif tid in spacing:
            if text_pages == 0:
                state, how = S.NOT_VERIFIABLE, "Spacing is read from the exact characters of the text layer. A page read by OCR gives word boxes only, so these points are not verified."
            elif ocr_pages:
                state, how = S.REVIEW, f"Checked on the {text_pages} page(s) with a text layer; NOT checked on the {ocr_pages} page(s) read by OCR."
            elif tid == "tab_vs_space":
                state, how = S.PASS, "Checked from the tab character in the PDF, and from the measured gap between words when the PDF has no tab character (a geometric hint, shown as Requires Human Review)."
            else:
                state, how = S.PASS, f"Checked on all {text_pages} page(s) from the exact characters of the text layer."
        elif text_pages == 0 and not lang:
            state, how = S.NOT_VERIFIABLE, "No text layer and no OCR: the words could not be read."
        elif text_pages == 0:
            state, how = S.REVIEW, f"No text layer: read by OCR only on the {ocr_pages} page(s). Every finding needs visual confirmation and the reading is not exact."
        elif ocr_pages:
            state, how = S.REVIEW, f"Checked on the {text_pages} page(s) with a text layer; NOT checked on the {ocr_pages} page(s) read by OCR."
        elif tid == "underline" or tid == "strike":
            state, how = S.PASS, "Detected from the thin lines drawn under or across the text (not a font attribute in PDF)."
        else:
            state, how = S.PASS, f"Checked on all {text_pages} page(s) from the text layer."
        out.append({"rows": ", ".join(str(r) for r in rows_), "type": f"{en} / {ar}", "status": state, "how": how})
    return out


def to_csv(res):
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["page", "row", "type (EN)", "type (AR)", "status", "reference", "candidate", "detail", "source"])
    for f in res["findings"]:
        w.writerow([f["page"], ", ".join(str(r) for r in f["rows"]), f["type_en"], f["type_ar"], f["status"],
                    f["ref_text"], f["cand_text"], f["detail"], f["source"]])
    for nt in res["notes"]:
        w.writerow([nt["page"] or "", "", "note", "", nt["status"], "", "", nt["text"], "note"])
    return "\ufeff" + buf.getvalue()


def to_html(res, ref_name, cand_name, overlays=None):
    from . import report as R
    body = "".join(
        f"<tr class='{f['status'].replace(' ', '-')}'><td>{f['page']}</td>"
        f"<td>{html.escape(', '.join(str(r) for r in f['rows']))}</td>"
        f"<td dir='auto'>{html.escape(f['type_en'])}<br><small>{html.escape(f['type_ar'])}</small></td>"
        f"<td style='color:{R.COLORS[f['status']]};font-weight:700'>{html.escape(f['status'])}</td>"
        f"<td dir='auto'>{html.escape(f['ref_text'])}</td><td dir='auto'>{html.escape(f['cand_text'])}</td>"
        f"<td dir='auto'>{html.escape(f['detail'])}</td></tr>" for f in res["findings"])
    notes = "".join(f"<li dir='auto'><b>Page {html.escape(str(nt['page'] or '-'))}</b>: {html.escape(nt['text'])}</li>" for nt in res["notes"])
    cov = "".join(f"<tr><td>{html.escape(c['rows'])}</td><td dir='auto'>{html.escape(c['type'])}</td>"
                  f"<td>{html.escape(c['status'])}</td><td dir='auto'>{html.escape(c['how'])}</td></tr>" for c in res["coverage"])
    diff_table = diff_html(res.get("diff", {}).get("pages", [])) or "<p>No text differences.</p>"
    imgs = ""
    for page, (ov, regions) in (overlays or {}).items():
        imgs += (f"<h3>Page {html.escape(str(page))}: {len(regions)} marked area(s)</h3>"
                 f"<img alt='marked page' style='max-width:100%;border:1px solid #ccc' src='data:image/png;base64,{R._png_b64(R.overlay_image(ov, regions))}'>")
    return f"""<!doctype html><meta charset=utf-8><title>{html.escape(R.TITLE)}: leaflet report</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1b1b1b}}table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #ccc;padding:5px 7px;font-size:13px;text-align:left;vertical-align:top}}th{{background:#f1f3f5}}
.small{{font-size:12px;color:#555}}.banner{{background:#fff4e5;border:1px solid #f0b34a;padding:8px 12px;margin:10px 0}}</style>
<h1>{html.escape(R.TITLE)}</h1><h2>Upload Leaflet report</h2>
<div class='banner'>{html.escape(R.BANNER)}</div>
<p><b>Reference:</b> {html.escape(ref_name)} ({res['reference']['pages']} page(s), sha256 {res['reference']['sha256']})<br>
<b>Candidate:</b> {html.escape(cand_name)} ({res['candidate']['pages']} page(s), sha256 {res['candidate']['sha256']})<br>
<b>Generated:</b> {html.escape(res['generated'])}<br><b>Scope:</b> {html.escape(res['settings']['mode'])}</p>
<h2>{html.escape(res['overall'])}</h2>
{DIFF_CSS}
<h3>Text comparison (Reference against Candidate)</h3>
{diff_table}
<h3>Differences list</h3>
<table><tr><th>Page</th><th>Row</th><th>Type</th><th>Status</th><th>Reference</th><th>Candidate</th><th>Detail</th></tr>{body}</table>
{('<h3>Page notes</h3><ul>' + notes + '</ul>') if notes else ''}
{imgs}
<h3>What was checked (the checklist rows)</h3>
<table><tr><th>Row</th><th>Type</th><th>Status</th><th>How</th></tr>{cov}</table>
<hr><div class='small'><b>{html.escape(R.FOOTER_LINES[0])}</b><br>{html.escape(R.FOOTER_LINES[1])}<br><br>{html.escape(R.FOOTER_LINES[2])}<br><b>{html.escape(R.FOOTER_LINES[3])}</b><br><b>{html.escape(R.FOOTER_LINES[4])}</b></div>"""

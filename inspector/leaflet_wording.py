"""Wording-only leaflet comparison: faithful reading first, then an ordered word diff.

Reading happens in :mod:`inspector.pdf_reading`: every visible glyph is placed by
geometry, reordered with the Unicode bidi rule, and only then split into words, so
Arabic letters, Latin letters and digits keep their true order. This module decides
how each page is read (text layer or OCR), joins words wrapped across lines and
pages, aligns the two word streams and reports each wording difference.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import hashlib
import re
import subprocess

import pymupdf

from . import pdf_reading as R
from .leaflet import _langs
from .pdf_analysis import UnsupportedPDF

_HYPHENS = "-\u2010"
MAX_OCR_PAGES = 20


@dataclass(frozen=True)
class Word:
    text: str
    key: str
    pages: tuple[int, ...]
    line: int


@dataclass
class Page:
    number: int
    source: str
    detail: str = ""
    words: int = 0
    notes: list = field(default_factory=list)


def _key(text: str) -> str:
    return R.key(text)


# ---------------------------------------------------------------------- reading

def _ocr(page, lang, min_conf=40):
    """Read a page image with Tesseract and keep only words it is confident about.

    Leaflets are small print, so the raster goes up to 400 dpi. Two layout analyses
    run and the reading with more confident text wins. Words below the confidence
    floor are dropped rather than guessed, because a wrong word becomes a false
    wording difference.
    """
    area = page.rect.width * page.rect.height
    zoom = min(400 / 72, (24_000_000 / max(area, 1)) ** 0.5)
    png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csGRAY).tobytes("png")
    best_lines, best_score = [], -1
    for psm in ("3", "6"):
        try:
            result = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", psm, "tsv"],
                                    input=png, capture_output=True, check=False, timeout=120)
        except Exception:
            continue
        raw = result.stdout.decode("utf-8", "replace")
        if not raw.startswith("level"):
            # The TSV config was not available: fall back to the plain reading.
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            score = sum(len(line) for line in lines)
            if score > best_score:
                best_lines, best_score = lines, score
            continue
        lines, current, key = [], [], None
        for row in raw.splitlines()[1:]:
            parts = row.split("\t")
            if len(parts) < 12:
                continue
            try:
                conf = float(parts[10])
            except ValueError:
                continue
            text = parts[11].strip()
            if not text:
                continue
            word_key = (parts[1], parts[2], parts[3], parts[4])
            if word_key != key and current:
                lines.append(" ".join(current))
                current = []
            key = word_key
            if conf >= min_conf:
                current.append(text)
        if current:
            lines.append(" ".join(current))
        score = sum(len(line) for line in lines)
        if score > best_score:
            best_lines, best_score = lines, score
    return "\n".join(best_lines)


def _usable(text: str) -> bool:
    return any(c.isalnum() for c in _key(text)) and not any(
        c == "\ufffd" or __import__("unicodedata").category(c) == "Co" for c in text)


def _image_signature(doc, page):
    """Hash of the images placed on a page, to prove they are the same in both files."""
    out = []
    for img in page.get_images(full=True):
        xref = img[0]
        try:
            info = doc.extract_image(xref)
        except Exception:
            continue
        if info and info.get("image"):
            out.append(hashlib.sha1(info["image"]).hexdigest()[:16])
    return sorted(out)


def _read(data):
    """Read one PDF: per-page lines of words in reading order, plus how it was read."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UnsupportedPDF("The PDF could not be opened.") from exc
    pages = []
    with doc:
        if doc.needs_pass:
            raise UnsupportedPDF("The PDF is password-protected.")
        if len(doc) == 0:
            raise UnsupportedPDF("The PDF has no pages.")
        lang, ocr_pages = None, 0
        for idx, page in enumerate(doc):
            number = idx + 1
            lines, content, flags = R.page_words(page)
            words = sum(len(l) for l in lines)
            source, detail, notes = "Text layer", "", []
            if flags.get("invisible"):
                notes.append(f"{flags['invisible']} invisible character(s) skipped.")
            if flags.get("vertical"):
                notes.append(f"{flags['vertical']} vertical character(s) skipped.")
            unmapped = flags.get("unmapped", 0) / max(1, flags.get("chars", 1))
            if unmapped > 0.02:
                notes.append(f"{flags['unmapped']} character(s) in the text layer map to no Unicode letter.")
            unreliable = unmapped > 0.02 or (words < 4 and flags.get("chars", 0) > 40)
            if unreliable or words == 0:
                if lang is None:
                    lang = _langs() or ""
                if not lang:
                    source, detail = "Unreadable", "No usable text layer; OCR is unavailable."
                elif ocr_pages >= MAX_OCR_PAGES:
                    source, detail = "Unreadable", f"No usable text layer; the {MAX_OCR_PAGES}-page OCR limit for this PDF was reached."
                else:
                    ocr_pages += 1
                    text = _ocr(page, lang)
                    if _usable(text):
                        lines = [ln.split() for ln in text.splitlines() if ln.split()]
                        content = [w for ln in lines for w in ln]
                        source, detail = "OCR", f"No usable text layer; read by OCR ({lang}), needs visual confirmation."
                        words = sum(len(l) for l in lines)
                    else:
                        source, detail = "Unreadable", "OCR ran but found no usable text."
            pages.append({"number": number, "source": source, "detail": detail, "notes": notes,
                          "lines": lines, "content": content, "images": _image_signature(doc, page),
                          "words": words})
    return pages


def _stream(pages, order="layout"):
    """Ordered Word list for one reading order."""
    out, line_no = [], 0
    for page in pages:
        if order == "layout":
            for words in page["lines"]:
                line_no += 1
                for raw in words:
                    k = _key(raw)
                    if k:
                        out.append(Word(R.display(raw), k, (page["number"],), line_no))
        else:
            for raw in page["content"]:
                k = _key(raw)
                if k:
                    out.append(Word(R.display(raw), k, (page["number"],), line_no))
            line_no += 1
        line_no += 1
    return out


def _extract(data):
    """Backwards-compatible helper: words in reading order plus page records."""
    pages = _read(data)
    words = _stream(pages, "layout")
    return words, [Page(p["number"], p["source"], p["detail"], p["words"], p["notes"]) for p in pages]


# ------------------------------------------------------------------- comparison

def _join_wraps(words, other, pages):
    """Join a word split at a line or page end, only when the other file supports it."""
    out, joins = [], 0
    values = {w.key for w in other}
    pairs = {(a.key, b.key) for a, b in zip(other, other[1:])}
    i = 0
    while i < len(words):
        a = words[i]
        if i + 1 < len(words):
            b = words[i + 1]
            if (a.line != b.line and b.pages[0] - a.pages[-1] <= 1
                    and all(pages[p - 1]["source"] != "Unreadable" for p in (*a.pages, *b.pages))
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


def _context(words, start, end, before=4, after=4):
    left = " ".join(w.text for w in words[max(0, start - before):start])
    right = " ".join(w.text for w in words[end:end + after])
    return {"before": left, "after": right}


def _differences(a, b):
    ka, kb = [w.key for w in a], [w.key for w in b]
    if ka == kb:
        return []
    start = end = 0
    common = min(len(a), len(b))
    while start < common and ka[start] == kb[start]:
        start += 1
    while end < common - start and ka[-1 - end] == kb[-1 - end]:
        end += 1
    ka, kb = ka[start:len(a) - end], kb[start:len(b) - end]
    cb = Counter(kb)
    if sum(n * cb[k] for k, n in Counter(ka).items()) > 4_000_000:
        return None
    hits = []
    for tag, i, j, k, l in SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        ref, cand = a[start + i:start + j], b[start + k:start + l]
        ref_text = " ".join(w.text for w in ref)
        cand_text = " ".join(w.text for w in cand)
        hits.append({"type": {"replace": "Replaced", "delete": "Removed", "insert": "Added"}[tag],
                     "reference_pages": _page_label(ref), "candidate_pages": _page_label(cand),
                     "reference": ref_text, "candidate": cand_text,
                     "context": _context(a, start + i, start + j)})
    return hits


def _fuzzy_equal(a: str, b: str) -> bool:
    """OCR readings of the same word: allow a little reading noise."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 2 or min(len(a), len(b)) < 4:
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.82


def _settle(hits, fuzzy):
    """Drop blocks that only changed position, and OCR reading noise."""
    removed = [h for h in hits if h["type"] == "Removed"]
    added = [h for h in hits if h["type"] == "Added"]
    used, moved = set(), 0
    for r in removed:
        rk = Counter(r["reference"].split())
        for n, ad in enumerate(added):
            if n not in used and Counter(ad["candidate"].split()) == rk:
                used.add(n)
                r["moved"] = ad["moved"] = True
                moved += 1
                break
    kept = []
    for h in hits:
        if h.get("moved"):
            continue
        if fuzzy and h["type"] == "Replaced":
            rw, cw = h["reference"].split(), h["candidate"].split()
            if len(rw) == len(cw) and all(_fuzzy_equal(x, y) for x, y in zip(rw, cw)):
                continue
        kept.append(h)
    return kept, moved


def _touches(hit, pages):
    found = {int(x) for x in (hit["reference_pages"] + "," + hit["candidate_pages"]).replace("n/a", "").split(",")
             if x.strip().isdigit()}
    return bool(found & pages)


def _bag_settle(hits):
    """For pages read by OCR, compare the words as a set: reading noise is not wording."""
    ref_words, cand_words = [], []
    for h in hits:
        for w in h["reference"].split():
            ref_words.append((w, h["reference_pages"]))
        for w in h["candidate"].split():
            cand_words.append((w, h["candidate_pages"]))
    taken = [False] * len(cand_words)
    unmatched_ref = []
    for w, page in ref_words:
        found = next((i for i, (cw, _) in enumerate(cand_words) if not taken[i] and cw == w), None)
        if found is None:
            found = next((i for i, (cw, _) in enumerate(cand_words) if not taken[i] and _fuzzy_equal(w, cw)), None)
        if found is None:
            unmatched_ref.append((w, page))
        else:
            taken[found] = True
    unmatched_cand = [(cw, cp) for i, (cw, cp) in enumerate(cand_words) if not taken[i]]
    out = []
    for kind, words in (("Removed", unmatched_ref), ("Added", unmatched_cand)):
        if not words:
            continue
        pages = sorted({p for _, p in words})
        shown = [w for w, _ in words][:15]
        text = " ".join(shown) + (f" ... and {len(words) - 15} more" if len(words) > 15 else "")
        out.append({"type": kind, "reference": text if kind == "Removed" else "",
                    "candidate": text if kind == "Added" else "",
                    "reference_pages": ", ".join(pages) if kind == "Removed" else "n/a",
                    "candidate_pages": ", ".join(pages) if kind == "Added" else "n/a",
                    "context": {"before": "", "after": ""}, "uncertain": True})
    return out


def _digit_style(pages):
    for page in pages:
        for words in page["lines"]:
            for w in words:
                if R.has_arabic_digits(w):
                    return "arabic"
    return "western"


def compare(reference, candidate):
    rp = _read(reference)
    cp = _read(candidate)
    pages = {p["number"]: p for p in rp}
    best = None
    for order in ("layout", "content"):
        a = _stream(rp, order)
        b = _stream(cp, order)
        na, aj = _join_wraps(a, b, rp)
        nb, bj = _join_wraps(b, a, cp)
        diffs = _differences(na, nb)
        if diffs is None:
            continue
        ocr_pages = {p["number"] for p in (*rp, *cp) if p["source"] != "Text layer"}
        kept, moved = _settle(diffs, bool(ocr_pages))
        if ocr_pages:
            kept = _bag_settle(kept)
        if best is None or len(kept) < len(best[0]):
            best = (kept, aj + bj, order, moved)
    if best is None:
        diffs, joins, order, moved = None, 0, "layout", 0
    else:
        diffs, joins, order, moved = best

    # A page whose OCR read far fewer words than the other file is an incomplete
    # reading, not a list of differences: say so instead of listing missing words.
    partial = set()
    for r, c in zip(rp, cp):
        for side, mine, other in (("reference", r, c), ("candidate", c, r)):
            if mine["source"] == "OCR" and other["words"] and mine["words"] < 0.6 * other["words"]:
                partial.add(mine["number"])
    if partial:
        diffs = [h for h in (diffs or []) if not _touches(h, partial)]

    notes = []
    for number in sorted(partial):
        notes.append(f"Page {number} was read by OCR but only part of its text was recognised, so its wording "
                     "cannot be confirmed. Check that page visually.")
    if moved:
        notes.append(f"{moved} block(s) of identical words sit in a different position in the two files. "
                     "That is a layout difference, not a wording difference.")
    if _digit_style(rp) != _digit_style(cp) and not diffs:
        notes.append("The numerals are written in Arabic-Indic digits in one file and Western digits in the other. "
                     "The values match, so this is not counted as a wording difference.")
    for r, c in zip(rp, cp):
        if r["source"] == "Text layer" and c["source"] == "Text layer" and r["images"] != c["images"]:
            notes.append(f"Page {r['number']}: an image differs between the two files; it may contain wording. Check it visually.")
    for page in rp:
        for note in page["notes"]:
            notes.append(f"Reference page {page['number']}: {note}")
    for page in cp:
        for note in page["notes"]:
            notes.append(f"Candidate page {page['number']}: {note}")

    limited = diffs is None
    review = limited or any(p["source"] != "Text layer" for p in (*rp, *cp)) or any(
        r["images"] != c["images"] for r, c in zip(rp, cp) if r["source"] == c["source"] == "Text layer")
    count = len(diffs or [])
    if limited:
        verdict = "Wording could not be verified. Too much repeated text to align safely."
    elif review and count:
        verdict = f"Wording could not be fully verified. {count} possible wording difference(s) found."
    elif partial and not count:
        verdict = (f"Wording could not be fully verified. Page(s) {', '.join(map(str, sorted(partial)))} "
                   "could not be read completely; check them visually.")
    elif review:
        verdict = "Wording could not be fully verified. No difference found in the text that could be read."
    elif count:
        verdict = f"{count} wording difference(s) found."
    else:
        verdict = "No wording difference found."

    ocr_pages = {p["number"] for p in (*rp, *cp) if p["source"] != "Text layer"}
    for hit in diffs or []:
        digits = {int(x) for x in (hit["reference_pages"] + "," + hit["candidate_pages"]).replace("n/a", "").split(",") if x.strip().isdigit()}
        hit["uncertain"] = bool(digits & ocr_pages)

    def page_records(ps):
        return [Page(p["number"], p["source"], p["detail"], p["words"], p["notes"]) for p in ps]

    return {"verdict": verdict, "review": review, "differences": diffs or [],
            "reference_pages": page_records(rp), "candidate_pages": page_records(cp),
            "joins": joins, "notes": notes, "order": order, "moved": moved,
            "words": {"reference": sum(p["words"] for p in rp), "candidate": sum(p["words"] for p in cp)}}

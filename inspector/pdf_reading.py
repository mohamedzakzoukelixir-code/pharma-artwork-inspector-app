"""Faithful page reading: glyph geometry, Unicode bidi reordering, XY-cut reading order.

The PDF text layer stores glyphs in *visual* order and often splits one word into
several spans (each ligature or shaped run becomes its own span). Reading such a
page with a plain text extraction reverses letters inside Arabic words, reverses
digits and mangles ligatures. This module rebuilds each line from glyph geometry:
it sorts glyphs left to right, assigns Unicode bidi levels, applies the L2
reordering rule, and only then splits words. Reading order across lines comes from
a recursive XY-cut, so columns and tables keep a stable, repeatable order.
"""
from __future__ import annotations

import re
import unicodedata as ud
from dataclasses import dataclass, field

import pymupdf

# ---------------------------------------------------------------- normalization

_DROP = dict.fromkeys(map(ord, (
    "\u061c\u0640\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069\u2060\ufeff\u00ad")))
_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u0652\u0656-\u065f\u0670\u06d6-\u06ed\u08d3-\u08ff]")
_DASH = re.compile(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201a: "'", 0x201b: "'", 0x201c: '"', 0x201d: '"',
           0x201e: '"', 0x00ab: '"', 0x00bb: '"', 0x2032: "'", 0x2033: '"'}
_DIGITS = {**{0x660 + i: str(i) for i in range(10)}, **{0x6F0 + i: str(i) for i in range(10)}}
_AR_DIGITS = re.compile(r"[\u0660-\u0669\u06f0-\u06f9]")
_LETTER_DIGIT = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")


def display(text: str) -> str:
    """The same characters as a reader sees: print forms folded to base letters."""
    return ud.normalize("NFKC", text).translate(_DROP)


def has_arabic_digits(text: str) -> bool:
    return bool(_AR_DIGITS.search(text))


def key(text: str) -> str:
    """Comparison key: fold print forms and typography, keep every real letter.

    Presentation forms and print ligatures fold to their base letters (NFKC), Arabic
    vocalisation marks, tatweel and bidi controls drop out, dashes and quotes fold,
    Arabic-Indic digits read as their numeric value, and a letter/digit boundary
    becomes a word boundary so "20mg" and "20 mg" compare equal. Hamza, maddah,
    ta-marbuta, case and punctuation are kept: those are wording.
    """
    text = ud.normalize("NFKC", text)
    text = text.translate(_DROP).translate(_QUOTES).translate(_DIGITS)
    # NFKC turns some isolated marks into a mark plus a space; drop both together.
    text = re.sub(" ?\x00 ?", "", _MARKS.sub("\x00", text))
    text = _DASH.sub("-", text)
    text = _LETTER_DIGIT.sub(" ", text)
    return " ".join(text.split())


# ---------------------------------------------------------------- glyph reading

@dataclass
class Cell:
    ch: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    base: float
    level: int = 0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    cells: list = field(default_factory=list)
    base: float = 0.0
    size: float = 0.0

    @property
    def y0(self): return min(c.y0 for c in self.cells)
    @property
    def y1(self): return max(c.y1 for c in self.cells)
    @property
    def x0(self): return min(c.x0 for c in self.cells)
    @property
    def x1(self): return max(c.x1 for c in self.cells)
    @property
    def height(self): return max(1e-3, self.y1 - self.y0)
    @property
    def width(self): return max(1e-3, self.x1 - self.x0)

    def add(self, cell: Cell):
        self.cells.append(cell)
        self.size = max(self.size, cell.size)

    def text(self) -> str:
        cells = sorted(self.cells, key=lambda c: (c.x0, c.y0))
        if not cells:
            return ""
        cells = _insert_spaces(cells)
        _bidi_levels(cells)
        _reorder(cells)
        return "".join(c.ch for c in cells)


def _insert_spaces(cells: list) -> list:
    """Turn a visual gap into a space cell, so word boundaries survive reordering.

    The threshold adapts to the line: gaps inside a word, around a print ligature and
    around a hyphen stay below it, while real word spaces sit above it.
    """
    sizes = sorted(c.size for c in cells if c.size > 0)
    size = sizes[len(sizes) // 2] if sizes else 10.0
    gaps = [b.x0 - a.x1 for a, b in zip(cells, cells[1:]) if b.x0 - a.x1 > 0]
    threshold = 0.18 * size
    if len(gaps) >= 2:
        gaps.sort()
        threshold = min(0.35 * size, max(0.18 * size, 0.45 * gaps[len(gaps) // 2]))
    out, last = [], None
    for c in cells:
        if last is not None and not c.ch.isspace() and not last.ch.isspace():
            if c.x0 - last.x1 > threshold:
                out.append(Cell(" ", last.x1, last.y0, c.x0, last.y1, size, last.base))
        out.append(c)
        last = c
    return out


def _bidi(ch: str) -> str:
    return ud.bidirectional(ch[0]) if ch else ""


def _bidi_levels(cells: list) -> bool:
    """Assign an embedding level to each cell; returns True when the line is RTL."""
    r = sum(1 for c in cells if _bidi(c.ch) in {"R", "AL"})
    l = sum(1 for c in cells if _bidi(c.ch) == "L")
    base_rtl = r > l
    for c in cells:
        bidi = _bidi(c.ch)
        if bidi in {"R", "AL"}:
            c.level = 1
        elif bidi == "L":
            c.level = 0
        elif bidi in {"EN", "AN"}:
            c.level = 2 if base_rtl else 0
        else:
            c.level = 1 if base_rtl else 0
    return base_rtl


def _reorder(cells: list) -> None:
    """Unicode bidi L2: reverse runs at the highest level down to the lowest odd level.

    The same pass converts visual order to logical order and back, so digits keep
    their reading order while the surrounding Arabic letters are restored.
    """
    for level in (2, 1):
        i, n = 0, len(cells)
        while i < n:
            if cells[i].level >= level:
                j = i
                while j < n and cells[j].level >= level:
                    j += 1
                cells[i:j] = cells[i:j][::-1]
                i = j
            else:
                i += 1


def page_cells(page) -> tuple[list, dict]:
    """Every visible glyph on the page, as cells, plus reading diagnostics."""
    cells, flags = [], {"vertical": 0, "invisible": 0, "unmapped": 0, "spans": 0, "chars": 0}
    for span in page.get_texttrace():
        chars = span.get("chars") or ()
        if not chars:
            continue
        if span.get("type") == 3 or not span.get("opacity", 1):
            flags["invisible"] += len(chars)
            continue
        if span.get("wmode"):
            flags["vertical"] += len(chars)
            continue
        flags["spans"] += 1
        flags["chars"] += len(chars)
        size = float(span.get("size") or 0)
        for item in chars:
            uni, _gid, origin, bbox = item[0], item[1], item[2], item[3]
            # A glyph that maps to a private-use code, a control code or nothing has
            # no trustworthy letter behind it: flag it so the page can be re-read.
            if 0 < uni <= 0x10FFFF and not (0xE000 <= uni <= 0xF8FF) and (uni >= 0x20 or uni == 0x09):
                ch = chr(uni)
            else:
                ch = "\ufffd"
                flags["unmapped"] += 1
            cells.append(Cell(ch, bbox[0], bbox[1], bbox[2], bbox[3], size, origin[1]))
    return cells, flags


def _attach_marks(cells: list) -> list:
    """Fold combining marks into their base glyph so reordering cannot split them."""
    marks = [c for c in cells if ud.combining(c.ch) or ud.category(c.ch) == "Mn"]
    if not marks:
        return cells
    keep = [c for c in cells if c not in marks]
    for m in marks:
        best = min(keep, key=lambda c: abs(c.cx - m.cx) + abs(c.base - m.base) * 2, default=None)
        if best is not None:
            best.ch += m.ch
    return keep


def build_lines(cells: list) -> list:
    """Group glyphs into line segments: same baseline, no column gutter between them."""
    if not cells:
        return []
    cells = _attach_marks(cells)
    cells.sort(key=lambda c: (c.base, c.x0))
    rows = []
    for c in cells:
        placed = False
        for row in rows[-4:]:
            if abs(c.base - row["base"]) <= 0.35 * max(c.size, row["size"]):
                row["cells"].append(c)
                row["size"] = max(row["size"], c.size)
                placed = True
                break
        if not placed:
            rows.append({"base": c.base, "size": c.size, "cells": [c]})
    lines = []
    for row in rows:
        row["cells"].sort(key=lambda c: c.x0)
        size = row["size"] or 10.0
        segment = [row["cells"][0]]
        for c in row["cells"][1:]:
            gap = c.x0 - segment[-1].x1
            # A gutter between columns is far wider than a word space.
            if gap > 1.4 * size:
                lines.append(Line(segment, segment[0].base, size))
                segment = [c]
            else:
                segment.append(c)
        lines.append(Line(segment, segment[0].base, size))
    return lines


def _best_cut(lines: list, axis: int):
    """Widest gap that no line crosses, on the x axis (0) or the y axis (1)."""
    lo = (lambda l: l.x0) if axis == 0 else (lambda l: l.y0)
    hi = (lambda l: l.x1) if axis == 0 else (lambda l: l.y1)
    order = sorted(lines, key=lo)
    if len(order) < 2:
        return 0.0, None
    reach, best_gap, best_i = hi(order[0]), 0.0, None
    for i in range(len(order) - 1):
        reach = max(reach, hi(order[i]))
        gap = lo(order[i + 1]) - reach
        if gap > best_gap:
            best_gap, best_i = gap, i
    return best_gap, best_i


def _column_bands(lines: list) -> list:
    """Group lines that share a horizontal band (a real column of text)."""
    bands = []
    for line in sorted(lines, key=lambda l: l.x0):
        placed = False
        for band in bands:
            overlap = min(line.x1, band["x1"]) - max(line.x0, band["x0"])
            narrow = max(1e-6, min(line.width, band["x1"] - band["x0"]))
            if overlap > 0.5 * narrow:
                band["lines"].append(line)
                band["x0"] = min(band["x0"], line.x0)
                band["x1"] = max(band["x1"], line.x1)
                placed = True
                break
        if not placed:
            bands.append({"lines": [line], "x0": line.x0, "x1": line.x1})
    return bands


def xy_cut(lines: list, rtl: bool, depth: int = 0) -> list:
    """Recursive XY-cut: whole columns, then blocks, then rows.

    Columns are split only when the lines really form disjoint bands; a table row,
    whose cells sit at one baseline, stays a row and is read across, so a change in
    column width cannot reorder it.
    """
    if len(lines) <= 1 or depth > 14:
        return sorted(lines, key=lambda l: (round(l.y0, 1), -l.x1 if rtl else l.x0))
    rtl = sum(1 for l in lines if _line_rtl(l)) > len(lines) / 2
    heights = sorted(l.height for l in lines)
    med_h = heights[len(heights) // 2]

    bands = sorted(_column_bands(lines), key=lambda b: b["x0"])
    if len(bands) >= 2 and all(len(b["lines"]) >= 2 for b in bands):
        bands.sort(key=lambda b: -b["x0"] if rtl else b["x0"])
        out = []
        for band in bands:
            out.extend(xy_cut(band["lines"], rtl, depth + 1))
        return out

    gap, cut = _best_cut(lines, 1)
    if cut is not None and gap >= 1.0 * med_h:
        by_y = sorted(lines, key=lambda l: l.y0)
        return xy_cut(by_y[:cut + 1], rtl, depth + 1) + xy_cut(by_y[cut + 1:], rtl, depth + 1)
    return sorted(lines, key=lambda l: (round(l.y0, 1), -l.x1 if rtl else l.x0))


def _dedupe(lines: list) -> list:
    """Drop text painted twice at the same place (fixed headers and footers)."""
    out = []
    for line in lines:
        text = " ".join(line.text().split())
        dup = False
        for prev in out[-3:]:
            if text and text == " ".join(prev.text().split()):
                overlap = min(line.x1, prev.x1) - max(line.x0, prev.x0)
                vover = min(line.y1, prev.y1) - max(line.y0, prev.y0)
                if overlap > 0.4 * min(line.width, prev.width) and vover > 0.3 * min(line.height, prev.height):
                    dup = True
                    break
        if not dup:
            out.append(line)
    return out


def page_words(page) -> tuple[list, list, dict]:
    """Lines of words in layout reading order, words in content order, diagnostics."""
    cells, flags = page_cells(page)
    lines = build_lines(cells)
    if not lines:
        return [], [], flags
    rtl = sum(1 for l in lines if _line_rtl(l)) > len(lines) / 2
    ordered = _dedupe(xy_cut(lines, rtl))
    words = [line.text().split() for line in ordered]
    # Alternative order, used only when it aligns better: the producer's own text order.
    content = page.get_text("text", flags=pymupdf.TEXTFLAGS_TEXT).split()
    return words, content, flags


def _line_rtl(line: Line) -> bool:
    r = sum(1 for c in line.cells if _bidi(c.ch) in {"R", "AL"})
    l = sum(1 for c in line.cells if _bidi(c.ch) == "L")
    return r > l

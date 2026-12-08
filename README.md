# Elixir Pharma - Quality Assurance Products Artwork AI Verification (clean Streamlit build, v0.6.0)

Compares a Reference artwork PDF with a Candidate artwork PDF and reports differences. Inspection aid only: not GMP-validated, not a release approval. Human review and sign-off are mandatory.

## Run
    pip install -r requirements.txt
    streamlit run app.py
Tests: `pip install -r requirements-dev.txt && pytest`

## What it checks (all read natively from the PDF unless noted)
Page count, page size, orientation/rotation, MediaBox/CropBox/TrimBox/BleedBox/ArtBox, embedded text (word diff), per-run font/size/color/position, font resources and embedded status, embedded image pixel hashes and effective ppi, vector fill/stroke colors, spot (Separation/DeviceN) ink names, page boxes in mm, vector drawing count, annotations/comments, pixel diff of rendered pages (RGB render), EAN/Code128/DataMatrix/QR decoding from render (zxing-cpp), dimensional check against a user JSON spec.

## Status model
Pass / Fail / Not Configured / Not Verifiable / Requires Human Review / Not Implemented. Anything that cannot be proven is never Pass. See `specs/example_spec.json`.

## Known limitations
No OCR, no ICC/Pantone/spot/overprint evaluation, no dieline extraction, no image registration (pages compared at identical coordinates), no regulatory rules, no packaging profiles, no authentication, audit trail or e-signatures. Arabic text order extracted from PDFs may differ from visual order (flagged). Barcode decode is not a print-quality grade. Positions use a 0.5 pt tolerance, sizes 0.05 pt, pixel threshold selectable.


## Upload Leaflet tab (v0.6.0)
A second tab, **Upload Leaflet**, compares two leaflet PDFs on the leaflet difference types only. Nothing else runs in it: no pixel diff, no barcodes, no images, no page geometry. The points are the 69 rows of the leaflet checklist:

- letter case: Capital/Small, Uppercase, case inside a word
- bold, italic, underline (read from the drawn rule), strikethrough
- spacing: inside a word, leading, trailing, double space, space missing or added between two words
- character errors: extra, missing, replaced, repeated, two letters swapped, letter against digit
- punctuation: full stop, comma, semicolon, colon, exclamation, question, dash at start or end, brackets, quotation marks, number of dots
- symbols: @ # $ _ - / \ + = *
- numbers: digit changed, number changed, thousands separator, leading zero, zero after the decimal point, Arabic-Indic against Western digits, fraction form
- look-alike characters: O/0, I/l, rn/m, Latin a and e against Cyrillic
- hyphen against en dash and em dash, straight against curly quote
- text colour, font size, font family
- word order, word replaced, word added, word deleted
- line break moved, tab instead of space

Each difference is labelled with its type and its row number in the checklist, and the **What was checked** panel lists every row with how it was checked. A page with no text layer is read by OCR so the same points can still be compared; those findings are marked OCR and need visual confirmation, and font attributes on that page stay Not Verifiable. Nothing in this tab reports Pass for a point it could not read.

## Text documents (v0.5.1)
Leaflets and inserts are compared word by word, then for each matching word: font family, size, bold, italic, underline and colour. Numbering and bullets, ruled tables, item/batch codes and the footer area are compared too. Every difference is marked directly on the Reference and Candidate pages (red wording, orange format, blue tables, magenta codes/outlines) and can be downloaded as a highlighted PDF.

Outlined or image-only text has no text layer: it is compared by vector outline geometry and pixels, then OCR (tesseract, English + Arabic, installed through packages.txt) reads only the changed regions to name the words. OCR results show confidence, are never a plain Pass, and cannot prove font, size, bold or underline (those stay Not Verifiable).

Password-protected PDFs are Unsupported (nothing is compared). Arabic OCR needs the tesseract Arabic pack (packages.txt installs it on Streamlit Cloud).

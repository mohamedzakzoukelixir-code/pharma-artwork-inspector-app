import html
import json
import streamlit as st
from inspector import engine, leaflet, leaflet_wording, report, specs, status as S
from inspector.pdf_analysis import UnsupportedPDF

TITLE = report.TITLE
st.set_page_config(page_title=TITLE, page_icon="🔍", layout="wide")
st.markdown("""<style>
.block-container{padding-top:2rem}
div[data-testid=stMetric]{background:#f7f7f8;border-radius:8px;padding:8px 12px;border-top:3px solid #bbb}
.lchip{display:inline-block;background:#f2f4f7;border:1px solid #dfe3e8;border-radius:12px;padding:1px 8px;margin:2px 4px 6px 0;font-size:12px}
.lf-legend{font-size:12px;color:#555;margin:2px 0 10px}
</style>""", unsafe_allow_html=True)
st.title(TITLE)
st.warning(report.BANNER)


def _footer():
    st.divider()
    st.markdown("**" + report.FOOTER_LINES[0] + "**  \n" + report.FOOTER_LINES[1] + "\n\n" + report.FOOTER_LINES[2]
                + "  \n**" + report.FOOTER_LINES[3] + "**  \n**" + report.FOOTER_LINES[4] + "**")


def _artwork():
    with st.sidebar:
        st.header("Settings")
        dpi = st.select_slider("Render dpi", [72, 100, 150, 200], value=100, help="Higher dpi finds smaller visual differences but is slower.")
        thr = st.select_slider("Pixel difference threshold (0-255)", [16, 24, 40, 70], value=40, help="Lower = more sensitive.")
        do_bc = st.checkbox("Decode barcodes (slower)", True)
        do_ocr = st.checkbox("OCR for outlined or image-only text", True, help="Reads only the regions where a difference was found, in pages with no usable text layer (English + Arabic). OCR output is labelled and shows confidence. Turn off for speed.")
        st.caption("Packaging material profile: Not Configured")
        spec_text = st.text_area("Dimensional spec (JSON, optional)", height=160, placeholder=json.dumps(specs.EXAMPLE, indent=2))
        st.caption("Uploaded files are processed in memory and are not stored by this app.")

    c1, c2 = st.columns(2)
    ref = c1.file_uploader("Reference Artwork (PDF)", type="pdf", key="ref")
    cand = c2.file_uploader("Candidate Artwork (PDF)", type="pdf", key="cand")
    if not (ref and cand):
        st.info("Upload both PDFs, then press Run inspection.")

    with st.expander("How to use this tool and what it checks", expanded=not (ref and cand)):
        st.markdown("""
**Steps**
1. Upload the **Reference** (approved) PDF and the **Candidate** (new) PDF.
2. Press **Run inspection**. Large artwork pages can take a minute or more (OCR adds time per changed region).
3. Open **Highlighted pages** to see every difference marked directly on the Reference and the Candidate page.
4. Open **Findings** for the list (failures first), then download the report (HTML, CSV, JSON) or the highlighted pages (PDF).

**Colours used for highlights**
- Red: wording changed, missing or added
- Orange: font, font size, bold, italic, underline or text colour changed
- Blue: table structure or cell text changed
- Magenta: codes changed, or vector outline geometry differs (outlined text)

**Text documents (leaflets, inserts)** are compared word by word (letters, digits, punctuation, case, Arabic), then for each matching word: font family, size, bold, italic, underline and colour. Numbering and bullets, ruled tables (rows, columns, cell text), item or batch codes, and the footer area (bottom 12% of the page) are compared too.

**Limits you must know**
- Text that was converted to outlines or an image (common in print-ready artwork) has no text layer. The tool compares vector outline geometry and pixels, which detects any change. Then it runs **OCR (English + Arabic) only on the changed regions** to name the words that differ, with a confidence value. OCR is a reading of pixels: its results are marked **Requires Human Review** (low confidence) or Fail (high confidence) and are never a plain Pass. Font, size, bold and underline of outlined text cannot be proven by OCR and stay **Not Verifiable**: check the highlighted regions visually.
- Underline is detected from thin lines under the text. Borderless tables are not detected.
- Pages are compared at the same coordinates: a shifted layout shows many differences.
- Password-protected (encrypted) PDFs are **Unsupported**: nothing is compared and the result says so. The tool never tries passwords. This is different from outlined text.
- A Pass only means that check ran and found nothing. It is not release approval.
""")

    if st.button("Run inspection", disabled=not (ref and cand), type="primary"):
        try:
            with st.spinner("Inspecting text, fonts, colours, dimensions, images and barcodes..."):
                res, overlays = engine.run(ref.getvalue(), cand.getvalue(), spec_text, dpi, thr, do_bc, do_ocr)
            st.session_state["res"] = (res, overlays, ref.name, cand.name)
        except UnsupportedPDF as exc:
            st.error(f"Cannot inspect: {exc}")
            st.session_state.pop("res", None)
        except Exception as exc:  # never show a traceback to the reviewer; the file is the likely cause
            st.error(f"The inspection could not be completed ({type(exc).__name__}). Check that both files are valid, unprotected PDFs.")
            st.session_state.pop("res", None)

    if "res" in st.session_state:
        res, overlays, rn, cn = st.session_state["res"]
        box = st.error if (res["counts"][S.FAIL] or res.get("unsupported")) else st.warning
        box(res["overall"])
        cols = st.columns(len(S.ALL))
        for col, s in zip(cols, S.ALL):
            col.metric(s, res["counts"][s])

        tab_find, tab_hl, tab_vis, tab_info, tab_dl = st.tabs(["Findings", "Highlighted pages", "Pixel differences", "Files and settings", "Download"])
        with tab_find:
            only_fail = st.toggle("Show failures only", False)
            f_status = st.multiselect("Filter by status", S.ALL, default=[s for s in S.ALL if s != S.PASS])
            rows = report.sorted_rows([r for r in res["rows"] if r["status"] in ([S.FAIL] if only_fail else f_status)])
            st.caption(f"{len(rows)} finding(s) shown. Failures first.")
            st.dataframe(rows, use_container_width=True, hide_index=True)
        with tab_hl:
            st.caption("  \n".join(f"**{c}**: {d}" for c, d in report.LEGEND))
            hl_pages = sorted({k.split(" ")[0] for k in overlays if isinstance(k, str)}, key=int)
            if not hl_pages:
                st.info("No text, format, table, code or outline differences to mark. Check the Findings tab for items that remain unverified.")
            for pg in hl_pages:
                st.subheader(f"Page {pg}")
                ca, cb = st.columns(2)
                for col, label in ((ca, "Reference"), (cb, "Candidate")):
                    key = next((k for k in overlays if isinstance(k, str) and k.startswith(f"{pg} {label}")), None)
                    if key:
                        ov, regions = overlays[key]
                        col.image(report.overlay_image(ov, regions), caption=f"{label}: {len(regions)} marked area(s)", use_container_width=True)
        with tab_vis:
            if not any(isinstance(k, int) for k in overlays):
                st.info("No pages were rendered.")
            for page, (ov, regions) in ((k, v) for k, v in overlays.items() if isinstance(k, int)):
                st.subheader(f"Page {page}: {len(regions)} changed region(s)")
                st.image(report.overlay_image(ov, regions), caption="Red = changed pixels (RGB render). Not a colour measurement.", use_container_width=True)
        with tab_info:
            a, b = st.columns(2)
            for col, label, name, d in ((a, "Reference", rn, res["reference"]), (b, "Candidate", cn, res["candidate"])):
                col.markdown(f"**{label}**: {name}")
                col.write({"pages": d["pages"], "sha256": d["sha256"], **d["metadata"]})
            st.write({"settings": res["settings"], "generated": res["generated"]})
        with tab_dl:
            st.download_button("Download report (HTML, printable)", report.to_html(res, rn, cn, overlays), "inspection_report.html", "text/html")
            _hp = report.highlights_pdf(overlays)
            if _hp:
                st.download_button("Download highlighted pages (PDF, contains your artwork: keep internal)", _hp, "highlighted_differences.pdf", "application/pdf")
            st.download_button("Download findings (CSV)", report.to_csv(res), "inspection_findings.csv", "text/csv")
            st.download_button("Download report (JSON)", report.to_json(res, rn, cn), "inspection_report.json", "application/json")


def _wording_only():
    """The verdict is based on text read from the PDF, never an AI judgment."""
    st.caption("Compares wording only: every letter, digit and word, read from each PDF with the correct "
               "order for Arabic, Latin and numbers. Fonts, sizes, spacing and pagination are ignored. "
               "Scans are read by OCR and always need visual confirmation.")
    c1, c2 = st.columns(2)

    def reset():
        st.session_state.pop("wording_result", None)

    ref = c1.file_uploader("Reference leaflet (PDF)", type="pdf", key="wording_ref", on_change=reset)
    cand = c2.file_uploader("Candidate leaflet (PDF)", type="pdf", key="wording_cand", on_change=reset)
    if st.button("Compare wording", disabled=not (ref and cand), type="primary", key="wording_run"):
        reset()
        try:
            with st.spinner("Reading and comparing the two PDFs..."):
                st.session_state["wording_result"] = leaflet_wording.compare(ref.getvalue(), cand.getvalue())
        except UnsupportedPDF as exc:
            st.error(f"Wording could not be verified. {exc}")
        except Exception:
            st.error("Wording could not be verified. Check that both files are valid PDFs.")
    result = st.session_state.get("wording_result")
    if not (ref and cand and result):
        return
    findings = result["differences"]
    confirmed = [f for f in findings if not f.get("uncertain")]
    box = st.warning if result["review"] else (st.error if findings else st.success)
    box(result["verdict"])
    words = result.get("words") or {}
    if words:
        st.caption(f"Read {words.get('reference', 0)} words from the reference and "
                   f"{words.get('candidate', 0)} from the candidate, page by page.")
    for note in result.get("notes") or []:
        st.info(note)
    for side in ("reference", "candidate"):
        pages = result[f"{side}_pages"]
        for source, label in (("OCR", "read by OCR, visual confirmation required"),
                              ("Unreadable", "could not be read")):
            numbers = ", ".join(str(p.number) for p in pages if p.source == source)
            if numbers:
                st.caption(f"{side.title()} page(s) {numbers}: {label}.")
    if result.get("joins"):
        st.caption(f"Joined {result['joins']} word wrap(s) at line or page boundaries.")
    if findings:
        st.caption("Each row is one contiguous change. Page numbers refer to each file's own pagination. "
                   "A row marked OCR is a reading of the scanned page, not a confirmed change.")
        for n, f in enumerate(findings, 1):
            title = f"**{n}. {f['type']}**" + ("  ·  OCR reading, confirm visually" if f.get("uncertain") else "")
            st.markdown(title)
            c1, c2 = st.columns(2)
            for col, side in ((c1, "reference"), (c2, "candidate")):
                col.caption(f"{side.title()} | Page(s): {f[f'{side}_pages']}")
                text = html.escape(f[side]).replace("\n", "<br>") or "(no text)"
                col.markdown(f"<div dir='auto' style='overflow-wrap:anywhere'>{text}</div>", unsafe_allow_html=True)
            context = f.get("context") or {}
            if context.get("before") or context.get("after"):
                st.caption("… " + " ".join(x for x in (context.get("before", ""), "[[ change ]]",
                                                        context.get("after", "")) if x) + " …")
    rows = [{"File": side.title(), "Page": p.number, "How it was read": p.source,
             "Words": getattr(p, "words", 0), "Reading notes": " ".join(getattr(p, "notes", []) or [])}
            for side in ("reference", "candidate") for p in result[f"{side}_pages"]]
    with st.expander("How each page was read", expanded=result["review"]):
        st.dataframe(rows, hide_index=True, width="stretch")
        st.caption("Text layer: the PDF's own text, read glyph by glyph with Arabic, Latin and digit order restored. "
                   "OCR: read from the page image with low-confidence words dropped. Invisible text is skipped.")
    st.caption("This is a wording check only. It is not release approval, and any page read by OCR needs a "
               "visual check against the printed page.")


def _leaflet_tab():
    mode = st.radio("Leaflet comparison mode", ["Wording only", "69-point leaflet checklist"], horizontal=True)
    if mode == "Wording only":
        _wording_only()
    else:
        _leaflet_checklist()


def _leaflet_checklist():
    st.markdown("""
**Upload Leaflet**: compares two leaflet PDFs on the leaflet difference types only. Nothing else is checked in this tab
(no pixel diff, no barcodes, no images, no page geometry).

**النقط التي تُراجع هنا فقط:** حالة الحروف (Capital / Small، Uppercase، حالة حرف داخل الكلمة)، Bold / Italic / Underline /
Strikethrough، المسافات (داخل الكلمة، في البداية والنهاية، مسافتان بدل واحدة، مسافة ناقصة أو زائدة بين كلمتين)،
الحروف (زائد، ناقص، مستبدل، مكرر، تبديل أماكن، حرف مقابل رقم)، علامات الترقيم والرموز (@ # $ _ - / \\ + = *)،
الأرقام (تغيير رقم، فاصلة آلاف، صفر في البداية، صفر بعد العلامة العشرية، أرقام عربية وإنجليزية، الكسر)،
الحروف المتشابهة (O/0، I/l، rn/m، حروف لغات مختلفة)، الشرطات والاقتباس، لون وحجم ونوع الخط،
ترتيب الكلمات، استبدال/حذف/إضافة كلمة، فاصل السطر، و Tab بدل Space.

Every difference is labelled with its type and its row number in the checklist. A point that cannot be read from the
file is **Not Verifiable**, never Pass. Pages without a text layer are read by OCR and marked accordingly.
""")
    c1, c2 = st.columns(2)
    lref = c1.file_uploader("Reference leaflet (PDF)", type="pdf", key="lref")
    lcand = c2.file_uploader("Candidate leaflet (PDF)", type="pdf", key="lcand")
    ocr_on = st.checkbox("Read pages that have no text layer by OCR (slower)", True, key="locr",
                         help="Outlined or image-only leaflets have no text layer. OCR reads the whole page so the same points can still be compared; its findings are marked OCR and need visual confirmation.")
    if st.button("Compare leaflet", disabled=not (lref and lcand), type="primary", key="lrun"):
        try:
            with st.spinner("Comparing the leaflet points..."):
                res, overlays = leaflet.run(lref.getvalue(), lcand.getvalue(), do_ocr=ocr_on)
            st.session_state["lres"] = (res, overlays, lref.name, lcand.name)
        except UnsupportedPDF as exc:
            st.error(f"Cannot compare: {exc}")
            st.session_state.pop("lres", None)
        except Exception as exc:
            st.error(f"The comparison could not be completed ({type(exc).__name__}). Check that both files are valid, unprotected PDFs.")
            st.session_state.pop("lres", None)

    if "lres" in st.session_state:
        res, overlays, rn, cn = st.session_state["lres"]
        (st.error if res["counts"][S.FAIL] else st.warning)(res["overall"])
        cols = st.columns(len(S.ALL))
        for col, s in zip(cols, S.ALL):
            col.metric(s, res["counts"][s])
        sm = res["diff"]["summary"]
        st.markdown(f"**{sm['changed_lines']} line(s) differ** ({sm['format_lines']} format-only) out of {sm['lines']} line(s) compared, "
                    f"{sm['differences']} difference(s) in {len(sm['by_type'])} type(s).")
        if sm["by_type"]:
            st.markdown(" ".join(f"<span class='lchip'>{html.escape(leaflet._short(t))}: <b>{n}</b></span>"
                                 for t, n in sm["by_type"]), unsafe_allow_html=True)
        t1, t2, t3, t4, t5 = st.tabs(["Text comparison", "Differences list", "Highlighted pages", "What was checked", "Download"])
        with t1:
            st.markdown(leaflet.DIFF_CSS + "<div class='lf-legend'>"
                        "<del class='chg'>red, struck</del> = in the Reference only or changed &nbsp; "
                        "<ins class='chg'>green</ins> = in the Candidate only or changed &nbsp; "
                        "<span class='fmt'>orange</span> = same words, format (font, size, bold, italic, underline, colour) or spacing changed"
                        "</div>", unsafe_allow_html=True)
            for nt in res["notes"]:
                (st.warning if nt["status"] == S.NOT_VERIFIABLE else st.info)(f"Page {nt['page'] or '-'}: {nt['text']}")
            body = leaflet.diff_html(res["diff"]["pages"])
            if body:
                st.markdown(body, unsafe_allow_html=True)
            else:
                st.info("No text differences to show. Check 'What was checked' for points that stay unverified.")
        with t2:
            if res["findings"]:
                only = st.multiselect("Filter by type", sorted({f"{f['type_en']} / {f['type_ar']}" for f in res["findings"]}),
                                      default=sorted({f"{f['type_en']} / {f['type_ar']}" for f in res["findings"]}))
                rows = [{"Page": f["page"], "Row": ", ".join(str(r) for r in f["rows"]),
                         "Type": f["type_en"], "النوع": f["type_ar"], "Status": f["status"],
                         "Reference": f["ref_text"], "Candidate": f["cand_text"], "Detail": f["detail"]}
                        for f in res["findings"] if f"{f['type_en']} / {f['type_ar']}" in only]
                st.caption(f"{len(rows)} difference(s). The Row column is the row number in the leaflet checklist.")
                st.dataframe(rows, use_container_width=True, hide_index=True)
            else:
                st.info("No differences in the leaflet points that could be read.")
        with t3:
            st.caption("Red: wording, spacing, punctuation, numbers or characters. Orange: bold, italic, underline, strikethrough, colour, size or font.")
            if not overlays:
                st.info("No differences to mark.")
            pages = sorted({int(k.split(" ")[0]) for k in overlays})
            for pg in pages:
                st.subheader(f"Page {pg}")
                ca, cb = st.columns(2)
                for col, label in ((ca, "Reference"), (cb, "Candidate")):
                    key = f"{pg} {label}"
                    if key in overlays:
                        ov, regions = overlays[key]
                        col.image(report.overlay_image(ov, regions), caption=f"{label}: {len(regions)} marked area(s)", use_container_width=True)
        with t4:
            st.dataframe(res["coverage"], use_container_width=True, hide_index=True)
            st.caption("Every row of the leaflet checklist is listed here with what was checked in this run.")
        with t5:
            st.download_button("Download leaflet findings (CSV)", leaflet.to_csv(res), "leaflet_findings.csv", "text/csv", key="lcsv")
            st.download_button("Download leaflet report (HTML)", leaflet.to_html(res, rn, cn, overlays), "leaflet_report.html", "text/html", key="lhtml")


tab_art, tab_leaf = st.tabs(["Artwork verification (full)", "Upload Leaflet"])
with tab_art:
    _artwork()
with tab_leaf:
    _leaflet_tab()

_footer()

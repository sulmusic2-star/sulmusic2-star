#!/usr/bin/env python3
"""Page numbers for alerts (crawler/watch351/pages.py): which page of an agenda PDF holds a hit.

Builds a small three-page PDF by hand, runs it through the crawler's own pdftotext extraction, and checks
that each item is found on its page. Also checks the plain-text cases (no page breaks, repeated text).
    python3 projects/351watch/tools/test_pages.py
"""
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "crawler"))

from watch351.extract import pdf_to_text  # noqa: E402
from watch351.pages import page_of, page_url  # noqa: E402


def tiny_pdf(pages: list[list[str]]) -> bytes:
    """A valid PDF with one Helvetica text line per string, one page per list."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        ops = ["BT /F1 11 Tf 50 750 Td 14 TL"] + [f"({ln}) Tj T*" for ln in lines] + ["ET"]
        stream = "\n".join(ops).encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content = len(objs)
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 3 0 R >> >> >>" % content)
        kids.append(len(objs))
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{k} 0 R" for k in kids).encode(), len(kids))
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


class PageOf(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not installed")
    def test_real_pdf(self):
        pdf = tiny_pdf([
            ["Town of Carver Planning Board", "Agenda for December 21, 2026", "1. Approve the minutes of December 7"],
            ["2. Public hearing: special permit for a battery energy storage system", "at 12 Main Street, Map 4 Lot 7"],
            ["3. Solar bylaw amendments, continued discussion", "4. Adjourn"],
        ])
        ex = pdf_to_text(pdf)
        self.assertIn("\f", ex.text)
        self.assertEqual(page_of(ex.text, "2. Public hearing: special permit for a battery energy storage system at 12 Main Street"), 2)
        self.assertEqual(page_of(ex.text, "3. Solar bylaw amendments, continued discussion 4. Adjourn"), 3)
        self.assertEqual(page_of(ex.text, "Agenda for December 21, 2026 1. Approve the minutes"), 1)

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not installed")
    def test_tool_reads_the_cache_and_keeps_old_pages(self):
        import json
        import tempfile
        from watch351.fetch import PoliteFetcher
        sys.path.insert(0, str(ROOT / "tools"))
        import hit_pages
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            url = "https://town.example.gov/agenda.pdf"
            body_p, meta_p = PoliteFetcher(tmp / "cache", offline=True)._cache_paths(url)
            body_p.parent.mkdir(parents=True, exist_ok=True)
            body_p.write_bytes(tiny_pdf([["Agenda", "1. Minutes"], ["2. Public hearing on the solar moratorium bylaw"]]))
            meta_p.write_text(json.dumps({"url": url, "final_url": url, "status": 200,
                                          "content_type": "application/pdf", "fetched_at": 0}))
            hits = [{"id": "h1", "source_url": url, "text_source": "pdf", "source": "agenda",
                     "snippet": "2. Public hearing on the solar moratorium bylaw"},
                    {"id": "h2", "source_url": "https://other.example.gov/x.pdf", "text_source": "pdf",
                     "source": "agenda", "snippet": "not cached"},
                    {"id": "h3", "source_url": url, "text_source": "pdf", "source": "agenda", "snippet": "kept"}]
            (tmp / "hits.json").write_text(json.dumps({"hits": hits}))
            (tmp / "out.json").write_text(json.dumps({"pages": {"h3": 7, "gone": 2}}))
            hit_pages.main(["--hits", str(tmp / "hits.json"), "--out", str(tmp / "out.json"), "--cache", str(tmp / "cache")])
            pages = json.loads((tmp / "out.json").read_text())["pages"]
            self.assertEqual(pages, {"h1": 2, "h3": 7})

    def test_no_page_breaks(self):
        self.assertIsNone(page_of("One page of text about solar", "about solar"))

    def test_same_words_on_two_pages_is_no_answer(self):
        raw = "Header: solar moratorium public hearing continued\fHeader: solar moratorium public hearing continued"
        self.assertIsNone(page_of(raw, "Header: solar moratorium public hearing continued"))

    def test_snippet_across_a_break(self):
        raw = "Intro text here\nItem 5 is a public hearing on the proposed\fdata center rezoning of 40 acres off Route 9\fEnd"
        self.assertEqual(page_of(raw, "Item 5 is a public hearing on the proposed data center rezoning of 40 acres off Route 9"), 2)

    def test_whitespace_and_ellipsis(self):
        raw = "a\fThe   board will   hear\nthe wind turbine application\nfrom Acme Wind LLC tonight\fz"
        self.assertEqual(page_of(raw, "The board will hear the wind turbine application from Acme…"), 2)

    def test_page_url(self):
        self.assertEqual(page_url("https://x.gov/a.pdf", 3), "https://x.gov/a.pdf#page=3")
        self.assertEqual(page_url("https://x.gov/a.pdf", None), "https://x.gov/a.pdf")
        self.assertEqual(page_url("https://x.gov/a.pdf#v", 3), "https://x.gov/a.pdf#v")


if __name__ == "__main__":
    unittest.main()

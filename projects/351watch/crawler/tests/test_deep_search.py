"""The deeper search (discover_place(..., deep=True)): a site whose agendas are linked from neither the homepage nor
its hub pages is found through its own sitemap. Offline."""
import contextlib
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watch351.discover_sites import discover_place  # noqa: E402
from watch351.fetch import Response  # noqa: E402

TODAY = date(2026, 12, 13)
O = "https://www.deeptown.org"
HOME = """<html><head><title>Deeptown, Ohio</title></head><body><h1>Welcome to Deeptown</h1>
<p>""" + "Deeptown is a village in Ohio with parks, a library and friendly people. " * 8 + """</p>
<a href="/parks">Parks</a> <a href="/contact">Contact us</a></body></html>"""
SITEMAP = f"""<?xml version="1.0"?><urlset><url><loc>{O}/parks</loc></url>
<url><loc>{O}/government/council-meeting-agendas</loc></url></urlset>"""
AGENDAS = """<html><head><title>Village Council Meeting Agendas</title></head><body><h1>Village Council Meeting Agendas</h1><ul>
<li><a href="/files/council-agenda-2026-12-15.pdf">Village Council Regular Meeting Agenda - December 15, 2026</a></li>
<li><a href="/files/council-agenda-2026-12-01.pdf">Village Council Regular Meeting Agenda - December 1, 2026</a></li>
<li><a href="/files/council-agenda-2026-11-17.pdf">Village Council Regular Meeting Agenda - November 17, 2026</a></li>
</ul></body></html>"""
PAGES = {O + "/": HOME, O + "/sitemap.xml": SITEMAP, O + "/government/council-meeting-agendas": AGENDAS}


class Site:
    def __init__(self):
        self.calls = []

    @contextlib.contextmanager
    def purpose(self, kind):
        yield

    def get(self, url, max_age=None, params=None, **kw):
        self.calls.append(url)
        if url.endswith(".pdf"):
            return Response(url=url, final_url=url, status=200, content_type="application/pdf", body=b"%PDF-1.4 agenda")
        body = PAGES.get(url)
        if body is None:
            return Response(url=url, final_url=url, status=404, content_type="text/html", body=b"not found")
        ct = "application/xml" if url.endswith(".xml") else "text/html"
        return Response(url=url, final_url=url, status=200, content_type=ct, body=body.encode())


ROW = {"town": "Deeptown", "state": "OH", "kind": "town", "website": O + "/"}
TRACKED = ["select_board", "planning_board", "zoning_board_of_appeals"]


class Deep(unittest.TestCase):
    def test_usual_search_misses_it(self):
        rec = discover_place(Site(), dict(ROW), "OH", TRACKED, today=TODAY)
        self.assertFalse(rec["automated"])

    def test_deeper_search_finds_it_through_the_sitemap(self):
        s = Site()
        rec = discover_place(s, dict(ROW), "OH", TRACKED, today=TODAY, deep=True)
        self.assertIn(O + "/sitemap.xml", s.calls)
        self.assertTrue(rec["automated"], rec.get("reason"))
        self.assertIn(O + "/government/council-meeting-agendas", [l["url"] for l in rec["listings"]])
        self.assertIn("deeper search", " ".join(rec["notes"]))
        self.assertLessEqual(rec["pages_fetched"], 70)


if __name__ == "__main__":
    unittest.main()

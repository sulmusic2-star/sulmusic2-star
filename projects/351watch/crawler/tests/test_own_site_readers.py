"""Own-site readers for places Legistar's API stopped serving (data/readers/legistar_replacements.json). Offline."""
import json, sys, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watch351.adapters.agenda_page import AgendaPageAdapter, range_start
from watch351.adapters.civicplus import CivicPlusAdapter
from watch351.fetch import Response
from watch351.models import Window

ROWS = {r["town"]: r for r in json.loads((Path(__file__).resolve().parents[2] / "data/readers/legistar_replacements.json")
                                         .read_text())["towns"]}
WIN = Window(date(2026, 8, 13), date(2027, 4, 10))

PG_HTML = """<html><head><title>Long-Range Agenda - Prince George's County Planning Board</title></head><body>
<h1>Long-Range Agenda</h1><h2>2026</h2><ul>
<li><a href="https://www.pgplanningboard.org/wp-content/uploads/2026/12/12102026.pdf">December 10 – December 31, 2026</a></li>
<li><a href="https://www.pgplanningboard.org/wp-content/uploads/2026/11/11262026.pdf">November 26 – December 17, 2026</a></li>
<li><a href="https://pgplanningboard.org/wp-content/uploads/2026/05/06042026.docx">June 4 – June 25, 2026</a></li>
</ul><a href="/participate/sign-up-to-speak/">Sign Up to Speak</a></body></html>"""

YK_HTML = """<html><body>
<div class="listing"><h2 aria-controls="category-panel-6">Planning Board</h2><table>
<tr class="catAgendaRow"><td><p><strong aria-label="Agenda for December 9, 2026">Dec 9, 2026</strong></p>
<p><a href="/AgendaCenter/ViewFile/Agenda/_12092026-1504">Planning Board Regular Meeting</a></p></td></tr></table></div>
<div class="listing"><h2 aria-controls="category-panel-2">Zoning Board of Appeals</h2><table>
<tr class="catAgendaRow"><td><p><strong aria-label="Agenda for December 2, 2026">Dec 2, 2026</strong></p>
<p><a href="/AgendaCenter/ViewFile/Agenda/_12022026-1506">Zoning Board of Appeals Meeting</a></p></td></tr></table></div>
<div class="listing"><h2 aria-controls="category-panel-3">Board of Contract and Supply (BOCS)</h2><table>
<tr class="catAgendaRow"><td><p><strong aria-label="Agenda for November 17, 2026">Nov 17, 2026</strong></p>
<p><a href="/AgendaCenter/ViewFile/Agenda/_11172026-1502">BOCS Regular Meeting</a></p></td></tr></table></div>
</body></html>"""


class Fake:
    def __init__(s, html): s.html, s.calls = html, []
    def get(s, url, **kw):
        s.calls.append((url, kw.get("params")))
        return Response(url=url, final_url=url, status=200, content_type="text/html", body=s.html.encode())


class T(unittest.TestCase):
    def test_range_start(self):
        self.assertEqual(range_start("December 10 – December 31, 2026"), date(2026, 12, 10))
        self.assertEqual(range_start("Dec 28 - Jan 18, 2027"), date(2026, 12, 28))
        self.assertEqual(range_start("June 4 – 25, 2026"), date(2026, 6, 4))
        self.assertIsNone(range_start("Planning Board Agenda"))

    def test_pg_long_range_agenda(self):
        row = ROWS["Prince George's County"]
        docs = AgendaPageAdapter(Fake(PG_HTML)).list_agendas(row, WIN)
        got = sorted((d.meeting_date, d.url.rsplit("/", 1)[-1]) for d in docs)
        self.assertEqual(got, [(date(2026, 11, 26), "11262026.pdf"), (date(2026, 12, 10), "12102026.pdf")])
        self.assertTrue(all(d.board_key == "planning_board" for d in docs))

    def test_yonkers_agenda_center(self):
        row = ROWS["Yonkers"]
        f = Fake(YK_HTML)
        docs = CivicPlusAdapter(f).list_agendas(row, WIN)
        got = sorted((d.board_key, d.meeting_date) for d in docs)
        self.assertEqual(got, [("planning_board", date(2026, 12, 9)), ("zoning_board_of_appeals", date(2026, 12, 2))])
        url, params = f.calls[0]
        self.assertEqual(url, "https://www.yonkersny.gov/AgendaCenter/Search/")
        self.assertEqual(params["CIDs"], "6,2,4,")

    def test_rows_are_automated_and_not_legistar(self):
        for r in ROWS.values():
            self.assertTrue(r["automated"])
            self.assertNotIn("legistar", json.dumps(r["listings"]))


if __name__ == "__main__":
    unittest.main()

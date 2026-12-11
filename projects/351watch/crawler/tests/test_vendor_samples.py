"""Vendor page samples kept for building readers (DISCOVER_SAMPLE_DIR). Offline."""
import sys, tempfile, unittest
from pathlib import Path
from datetime import date
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watch351 import discover_sites as D

class R:  # minimal response
    def __init__(s, status, text): s.status, s.text = status, text

class F:
    def __init__(s): s.calls = []
    def get(s, url, max_age=None): s.calls.append(url); return R(200, "<html>meetings</html>")

class T(unittest.TestCase):
    def test_saves_open_vendor_page_only(self):
        with tempfile.TemporaryDirectory() as d:
            st = D.SiteState(row={"town": "Hamburg Township"}, state="MI", fetcher=F(), today=date(2026, 12, 11), tracked=[])
            st.vendors = {"municode_meetings": {"urls": ["https://x.municodemeetings.com/"], "status": "open"},
                          "granicus": {"urls": ["https://x.granicus.com/ViewPublisher.php"], "status": "vendor_blocked"}}
            D.save_vendor_samples(st, d)
            files = list(Path(d).rglob("*.html"))
            self.assertEqual([f.parent.name for f in files], ["municode_meetings"])
            self.assertEqual(st.fetcher.calls, ["https://x.municodemeetings.com/"])
    def test_drive_regex(self):
        import re
        rx = dict(D.VENDOR_RX)["google_drive"]
        self.assertTrue(re.match(rx, "https://drive.google.com/drive/folders/1AbC"))
        self.assertFalse(re.match(rx, "https://docs.google.com/document/d/1"))
if __name__ == "__main__":
    unittest.main()

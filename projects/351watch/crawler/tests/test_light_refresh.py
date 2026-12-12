"""Monthly light refresh: which places are checked, and what counts as new, moved or broke. Offline.

    cd projects/351watch/crawler && python3 -m unittest tests.test_light_refresh
"""

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

CRAWLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CRAWLER))
sys.path.insert(0, str(CRAWLER / "experiments"))

import light_refresh as L  # noqa: E402
from watch351.fetch import FetchError  # noqa: E402


class Resp:
    def __init__(self, status):
        self.status = status
        self.ok = status == 200


class Fetcher:
    def __init__(self, bad=()):
        self.bad, self.calls = set(bad), []

    def get(self, url, max_age=None, params=None):
        self.calls.append(url)
        if url in self.bad:
            raise FetchError(f"{url}: connection refused")
        return Resp(200)


def row(town, **kw):
    return {"town": town, "state": "OH", **kw}


READ = row("Readtown", automated=True, listings=[{"url": "https://a.gov/agendas"}])
MOVED = row("Movedtown", automated=True, listings=[{"url": "https://m.gov/old"}])
BROKE = row("Broketown", automated=True, listings=[{"url": "https://b.gov/gone"}])
NOSITE = row("Nositetown", automated=False, reason_code="no_website")
NOSITE2 = row("Stillnone", automated=False, reason_code="no_website")
FLAKY = row("Flakytown", automated=False, reason_code="unreachable", website="https://f.gov/")
BLOCKED = row("Blockedtown", automated=False, reason_code="bot_challenge", website="https://x.gov/")
STALE = row("Staletown", automated=False, reason_code="no_recent_agendas", website="https://s.gov/")


def discover(fetcher, r, st, tracked):
    t = r["town"]
    if t == "Movedtown":
        return {**r, "automated": True, "reason_code": None, "listings": [{"url": "https://m.gov/new"}]}
    if t in ("Nositetown", "Flakytown"):
        return {**r, "automated": True, "reason_code": None, "listings": [{"url": f"https://{t}.gov/a"}]}
    return {**r, "automated": False, "reason_code": "no_agendas_found", "listings": []}


def resolve(fetcher, r, name, wd):
    if r["town"] == "Nositetown":
        return {**r, "website": "https://nositetown.gov/"}
    return {**r, "no_website_note": "none found"}


class Plan(unittest.TestCase):
    def test_what_is_touched(self):
        self.assertEqual(L.plan(READ), "check")
        self.assertEqual(L.plan(NOSITE), "website")
        self.assertEqual(L.plan(FLAKY), "retry")
        self.assertIsNone(L.plan(BLOCKED))   # never worked around
        self.assertIsNone(L.plan(STALE))     # no full re-read


class Gov(unittest.TestCase):
    SITES = {"OH|Staletown": ["staletown.gov"], "OH|Blockedtown": ["blocked.gov"], "OH|Govtown": ["govtown.gov"],
             "OH|Sametown": ["s.gov"]}

    def test_plan_wider(self):
        same = row("Sametown", automated=False, reason_code="no_agendas_found", website="https://www.s.gov/")
        self.assertEqual(L.plan(STALE, self.SITES, wider=True), "alt")
        self.assertIsNone(L.plan(STALE, self.SITES))                   # monthly refresh: no .gov retry
        self.assertIsNone(L.plan(BLOCKED, self.SITES, wider=True))     # blocked stays blocked
        self.assertIsNone(L.plan(same, self.SITES, wider=True))        # .gov is the site we already read

    def test_gov_address_used_first(self):
        seen = []

        def disc(fetcher, r, st, tracked):
            seen.append(r.get("website"))
            ok = r.get("website") in ("https://govtown.gov/", "https://staletown.gov/")
            return {**r, "automated": ok, "reason_code": None if ok else "no_agendas_found",
                    "listings": [{"url": r["website"] + "agendas"}] if ok else []}

        nosite = row("Govtown", automated=False, reason_code="no_website")
        new, ch = L.refresh_row(nosite, fetcher=Fetcher(), state="OH", state_name="Ohio", wd={}, discover=disc,
                                resolve=lambda *a: self.fail("no website search needed"), label="g", sites=self.SITES)
        self.assertTrue(new["automated"])
        self.assertEqual(new["website_source"], "dotgov")
        self.assertEqual(ch["change"], "new")
        new, ch = L.refresh_row(STALE, fetcher=Fetcher(), state="OH", state_name="Ohio", wd={}, discover=disc,
                                resolve=None, label="g", sites=self.SITES, wider=True)
        self.assertTrue(new["automated"])
        self.assertEqual(seen[-1], "https://staletown.gov/")


class Run(unittest.TestCase):
    def test_changes_and_resume(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "in", Path(d) / "out"
            src.mkdir()
            rows = [READ, MOVED, BROKE, NOSITE, NOSITE2, FLAKY, BLOCKED, STALE]
            (src / "towns_oh.json").write_text(json.dumps({"state": "OH", "towns": rows}))
            f = Fetcher(bad={"https://m.gov/old", "https://b.gov/gone"})
            a = Namespace(**{"in": str(src)}, out=str(out), state="OH", label="refresh-2027-01", workers=2,
                          time_limit=0)
            s = L.run(a, fetcher=f, discover=discover, resolve=resolve, wd={})
            self.assertEqual(s, {"new": 2, "moved": 1, "broke": 1, "website_found": 0})
            doc = json.loads((out / "towns_oh.json").read_text())
            by = {r["town"]: r for r in doc["towns"]}
            self.assertTrue(by["Nositetown"]["automated"])
            # a failed check keeps the last good row, marked, so one bad day does not drop the place
            self.assertTrue(by["Broketown"]["automated"])
            self.assertEqual(by["Broketown"]["listings"], BROKE["listings"])
            self.assertIn("b.gov/gone", by["Broketown"]["check_failed"])
            self.assertEqual(by["Broketown"]["check_failed_reason_code"], "no_agendas_found")
            self.assertEqual(by["Blockedtown"], BLOCKED)   # left exactly as it was
            self.assertEqual(by["Staletown"], STALE)
            # a second start with the same label checks nothing again
            f2 = Fetcher()
            L.run(a, fetcher=f2, discover=discover, resolve=resolve, wd={})
            self.assertEqual(f2.calls, [])
            rep = L.report(out, "refresh-2027-01")
            self.assertEqual(rep["totals"]["new"], 2)


class Restore(unittest.TestCase):
    def test_dropped_rows_come_back(self):
        dropped = {**BROKE, "automated": False, "listings": [], "reason_code": "bot_challenge", "refresh_label": "gapfill-1"}
        never = {**STALE, "refresh_label": "gapfill-1"}
        rows = L.restore_read([dropped, never, READ], {"towns": [BROKE, READ]})
        self.assertTrue(rows[0]["automated"])
        self.assertEqual(rows[0]["listings"], BROKE["listings"])
        self.assertEqual(rows[0]["check_failed_reason_code"], "bot_challenge")
        self.assertEqual(rows[1], never)   # never read in the full pass: left alone
        self.assertEqual(rows[2], READ)


if __name__ == "__main__":
    unittest.main()

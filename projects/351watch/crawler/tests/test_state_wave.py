"""Batches 2 to 4 (every other state): board names, place lists, website checks and gating. Offline.

    cd projects/351watch/crawler && python3 -m unittest tests.test_state_wave
"""

import csv
import re
import sys
import tempfile
import unittest
from pathlib import Path

CRAWLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CRAWLER))
sys.path.insert(0, str(CRAWLER / "experiments"))

import state_wave as W  # noqa: E402
from watch351 import state_profiles as sp  # noqa: E402
from watch351.boards import STATE_BOARD_PATTERNS, classify_board  # noqa: E402
from watch351.discover_sites import BOARD_NAME, BOARD_RX, default_label, slug_hint  # noqa: E402

LIVE = ("MI", "VA", "MD", "OH", "NY")


def matches(st, key, label):
    inc, exc = BOARD_RX[st][key]
    return bool(re.search(inc, label, re.I)) and not re.search(exc, label, re.I)


class Coverage(unittest.TestCase):
    def test_every_state_in_a_batch(self):
        ranked = set(sp.PROFILES) - {"OH", "MI", "PA", "GA", "NC", "IN"}
        main = {b: sts for b, sts in W.BATCHES.items() if b not in W.PLACES_ONLY}
        in_batches = {s for sts in main.values() for s in sts}
        self.assertEqual(ranked, in_batches)
        self.assertEqual(len(sp.PROFILES), 51)          # 50 states and DC
        self.assertEqual(sum(len(v) for v in main.values()), 45)

    def test_places_only_batch_covers_batch1_states(self):
        self.assertEqual(set(W.BATCHES[5]), {"OH", "MI", "PA", "GA", "NC", "IN"})
        self.assertEqual(W.PLACES_ONLY[5], 10000)

    def test_places_only_skips_listed_rows(self):
        listed = [{"town": "Allegheny County"}, {"town": "City of Pittsburgh"}, {"town": "Cranberry Township"}]
        places = [{"name": "Pittsburgh", "kind": "city", "pop": 303000, "fips": "4261000"},
                  {"name": "Cranberry", "kind": "township", "pop": 33000, "fips": "4201916976"},
                  {"name": "Lower Merion", "kind": "township", "pop": 63000, "fips": "4209144976"}]
        rows, todo = W.build_places_only("PA", listed, places, 5, 10000)
        self.assertEqual(todo, ["Lower Merion"])
        self.assertEqual(rows[0]["selection_reason"], "batch 5: population at or above 10,000")
        self.assertEqual(rows[0]["kind"], "township")

    def test_patterns_compile(self):
        for st in sp.ALL_STATES:
            if st in ("MA", "RI"):
                continue
            for key in ("select_board", "planning_board", "zoning_board_of_appeals"):
                inc, exc = BOARD_RX[st][key]
                re.compile(inc, re.I), re.compile(exc, re.I), re.compile(BOARD_NAME[st][key], re.I)
                re.compile(slug_hint(st, key), re.I)


class BoardNames(unittest.TestCase):
    CASES = [
        ("TX", "select_board", "Commissioners Court Regular Session"), ("TX", "select_board", "Commissioners' Court"),
        ("KY", "select_board", "Fiscal Court Meeting"), ("LA", "select_board", "Police Jury"),
        ("LA", "select_board", "Parish Council Agenda"), ("AR", "select_board", "Quorum Court"),
        ("DE", "select_board", "Levy Court"), ("IL", "select_board", "County Board Meeting"),
        ("AK", "select_board", "Borough Assembly"), ("OR", "select_board", "County Court"),
        ("WI", "planning_board", "Planning and Zoning Committee"), ("IL", "planning_board", "Regional Planning Commission"),
        ("FL", "planning_board", "Local Planning Agency"), ("NV", "planning_board", "Town Advisory Board"),
        ("TN", "planning_board", "Regional Planning Commission"), ("IA", "planning_board", "Planning and Zoning Commission"),
        ("WA", "zoning_board_of_appeals", "Hearing Examiner"), ("CA", "zoning_board_of_appeals", "Zoning Administrator"),
        ("TX", "zoning_board_of_appeals", "Zoning Board of Adjustment"), ("NH", "zoning_board_of_appeals",
                                                                          "Zoning Board of Adjustment"),
        ("VT", "zoning_board_of_appeals", "Development Review Board"), ("NH", "select_board", "Select Board"),
    ]
    NOT = [
        ("TX", "select_board", "Board of Health"), ("FL", "select_board", "School Board"),
        ("CO", "planning_board", "Regional Transportation Planning"), ("MN", "planning_board", "Finance Committee"),
        ("WA", "zoning_board_of_appeals", "Building Code Appeals"), ("KS", "select_board", "Board of Equalization"),
    ]

    def test_names(self):
        for st, key, label in self.CASES:
            self.assertTrue(matches(st, key, label), (st, key, label))
        for st, key, label in self.NOT:
            self.assertFalse(matches(st, key, label), (st, key, label))

    def test_classifier(self):
        self.assertEqual(classify_board("Commissioners Court", "TX"), "select_board")
        self.assertEqual(classify_board("Board of County Commissioners", "FL"), "select_board")
        self.assertEqual(classify_board("Board of Commissioners", "GA"), "select_board")
        self.assertEqual(classify_board("Fiscal Court", "KY"), "select_board")
        self.assertEqual(classify_board("Planning and Zoning Committee", "WI"), "planning_board")
        self.assertIsNone(classify_board("County Board Finance Committee", "IL"))

    def test_live_states_unchanged(self):
        # the live states and Massachusetts / Rhode Island keep their hand-written patterns (or the defaults)
        for st in LIVE:
            self.assertNotIn(st, sp.GENERATED)
            self.assertNotIn(st, sp.CLASSIFIED)
        for st in ("MA", "RI"):
            self.assertNotIn(st, BOARD_RX)
            self.assertNotIn(st, STATE_BOARD_PATTERNS)
        self.assertEqual(classify_board("Fiscal Court"), None)    # no state: Massachusetts callers unchanged

    def test_labels(self):
        self.assertEqual(default_label("TX", "county", "select_board"), "Commissioners Court")
        self.assertEqual(default_label("KY", "county", "select_board"), "Fiscal Court")
        self.assertEqual(default_label("WI", "county", "planning_board"), "Planning and Zoning Committee")
        self.assertEqual(default_label("NH", "town", "zoning_board_of_appeals"), "Zoning Board of Adjustment")


SUB_EST_HEADER = ["SUMLEV", "STATE", "COUNTY", "PLACE", "COUSUB", "CONCIT", "PRIMGEO_FLAG", "FUNCSTAT", "NAME",
                  "STNAME", "ESTIMATESBASE2020", "POPESTIMATE2020", "POPESTIMATE2021", "POPESTIMATE2022",
                  "POPESTIMATE2023", "POPESTIMATE2024"]


def sub_est(rows):
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="")
    w = csv.writer(f)
    w.writerow(SUB_EST_HEADER)
    for sumlev, state, county, place, cousub, funcstat, name, pop in rows:
        w.writerow([sumlev, state, county, place, cousub, "00000", "0", funcstat, name, "", pop, pop, pop, pop, pop, pop])
    f.close()
    return Path(f.name)


class Places(unittest.TestCase):
    def test_clean_place(self):
        self.assertEqual(W.clean_place("Salt Lake City city"), ("Salt Lake City", "city"))
        self.assertEqual(W.clean_place("Princeton municipality"), ("Princeton", "municipality"))
        self.assertEqual(W.clean_place("Nashville-Davidson metropolitan government (balance)"),
                         ("Nashville-Davidson", "city"))
        self.assertEqual(W.clean_place("Dover town"), ("Dover", "town"))

    def test_sub_est(self):
        path = sub_est([
            ("162", "48", "000", "35000", "00000", "A", "Houston city", "2390000"),
            ("162", "48", "000", "99999", "00000", "A", "Smallville city", "4000"),
            ("162", "48", "000", "88888", "00000", "S", "Some CDP", "90000"),
            ("157", "48", "201", "35000", "00000", "A", "Houston city", "2000000"),
            ("162", "06", "000", "44000", "00000", "A", "Los Angeles city", "3800000"),
            ("061", "33", "011", "00000", "45140", "A", "Manchester city", "116000"),
            ("162", "33", "000", "45140", "00000", "A", "Manchester city", "116000"),
            ("061", "33", "011", "00000", "12345", "A", "Bedford town", "23000"),
        ])
        tx = W.sub_est_places("TX", path, 50_000, False)
        self.assertEqual([p["name"] for p in tx], ["Houston"])
        self.assertEqual(tx[0]["fips"], "4835000")
        nh = W.sub_est_places("NH", path, 5_000, True)
        self.assertEqual(sorted(p["name"] for p in nh), ["Bedford", "Manchester"])
        self.assertEqual(next(p for p in nh if p["name"] == "Manchester")["sumlev"], "162")

    def test_counties(self):
        self.assertEqual(len(W.fips_counties("TX")), 254)
        self.assertEqual(len(W.fips_counties("DE")), 3)
        ak = W.fips_counties("AK")
        self.assertTrue(ak and all(re.search("Borough|Municipality", c["name"]) for c in ak))
        self.assertNotIn("Kalawao County", [c["name"] for c in W.fips_counties("HI")])
        self.assertNotIn("Kings County", [c["name"] for c in W.fips_counties("NY")])

    def test_build_state(self):
        rows, todo = W.build_state("TX", [], None, [{"name": "Houston", "kind": "city", "pop": 2_390_000,
                                                     "fips": "4835000"}])
        self.assertEqual(len(rows), 255)
        self.assertIn("Houston", todo)
        self.assertIn("Harris County", todo)
        harris = next(r for r in rows if r["town"] == "Harris County")
        self.assertEqual((harris["kind"], harris["fips"], harris["website"]), ("county", "48201", None))
        # New Hampshire: towns, no counties
        rows, todo = W.build_state("NH", [], None, [{"name": "Bedford", "kind": "town", "pop": 23_000, "fips": "3312345"}])
        self.assertEqual([r["town"] for r in rows], ["Bedford"])

    def test_existing_rows_kept(self):
        existing = [{"town": "Fairfax County", "kind": "county", "automated": True, "website": "https://x"},
                    {"town": "Alexandria", "kind": "city", "automated": False, "website": "https://y"}]
        rows, todo = W.build_state("VA", [], existing, None)
        self.assertEqual(rows[0], existing[0])
        self.assertNotIn("Fairfax County", todo)            # read already
        self.assertIn("Alexandria", todo)                   # not read yet: discovered again
        self.assertNotIn("Alexandria city", [r["town"] for r in rows])   # the Census county-equivalent is the same place
        rows, todo = W.build_state("MA", [], existing, [{"name": "Boston", "kind": "city", "pop": 1, "fips": "1"}])
        self.assertEqual((len(rows), todo), (2, []))        # complete: counted only

    def test_vermont_unorganized_skipped(self):
        rows, todo = W.build_state("VT", [], [{"town": "Avery's Gore", "kind": "gore"},
                                              {"town": "Barre", "kind": "city"}], None)
        self.assertEqual(todo, ["Barre"])


class Websites(unittest.TestCase):
    def test_guesses(self):
        g = W.guesses({"town": "St. Clair County", "county": "St. Clair", "state": "AL", "kind": "county"})
        self.assertIn("https://stclaircountyal.gov/", g)
        self.assertTrue(all(u.startswith("https://") for u in g))
        g = W.guesses({"town": "Jefferson Parish", "county": "Jefferson", "state": "LA", "kind": "county"})
        self.assertIn("https://jeffersonparish.gov/", g)
        g = W.guesses({"town": "Boise", "state": "ID", "kind": "city"})
        self.assertIn("https://www.cityofboise.org/", g)

    def test_names_place(self):
        row = {"town": "Ada County", "state": "ID", "kind": "county"}
        self.assertTrue(W.names_place("Welcome to Ada County, Idaho", row, "Idaho"))
        self.assertFalse(W.names_place("Welcome to Ada County, Oklahoma", row, "Idaho"))
        self.assertFalse(W.names_place("Domain for sale", row, "Idaho"))

    def test_resolve_prefers_wikidata(self):
        row = {"town": "Ada County", "state": "ID", "kind": "county", "fips": "16001", "website": None}
        out = W.resolve_row(None, row, "Idaho", {"16001": "https://adacounty.id.gov/"})
        self.assertEqual(out["website"], "https://adacounty.id.gov/")
        self.assertIn("Wikidata", out["website_source"])


class Gating(unittest.TestCase):
    def test_outputs_outside_data(self):
        for b in W.BATCHES:
            self.assertEqual(W.test_dir(b).parent.name, "test")
        self.assertIn('"gated": True', Path(W.__file__).read_text().replace("'", '"'))

    def test_towns_doc_gated(self):
        doc = W.towns_doc("TX", 2, [])
        self.assertTrue(doc["gated"])


if __name__ == "__main__":
    unittest.main()


class DiscoverTimeLimit(unittest.TestCase):
    """One hung site must not hold back the others, and --time-limit moves the batch on."""

    SCRIPT = r'''
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/experiments")
import state_wave as W
import batch1_wave as b1
from watch351 import discover_sites as D
W.DATA = Path(sys.argv[2])
d = W.test_dir(2); d.mkdir(parents=True)
rows = [{"town": n, "state": "TX", "kind": "county"} for n in ("A County", "Slow County", "C County")]
b1.save(d / "targets_tx.json", {"rows": rows, "to_discover": [r["town"] for r in rows]})
def fake(fetcher, t, st, boards):
    if t["town"] == "Slow County":
        time.sleep(60)
    return {**t, "status": "automated", "automated": True, "listings": []}
D.discover_place = fake
W.main(["discover", "--batch", "2", "--state", "TX", "--workers", "3", "--time-limit", "2"])
'''

    def test_time_limit(self):
        import subprocess, json, time
        with tempfile.TemporaryDirectory() as tmp:
            t0 = time.monotonic()
            out = subprocess.run([sys.executable, "-c", self.SCRIPT, str(CRAWLER), tmp], capture_output=True,
                                 text=True, timeout=30)
            self.assertLess(time.monotonic() - t0, 20)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("time limit", out.stdout)
            doc = json.loads((Path(tmp) / "test" / "batch2" / "towns_tx.json").read_text())
            status = {t["town"]: t.get("status") for t in doc["towns"]}
            self.assertEqual(status["A County"], "automated")
            self.assertEqual(status["C County"], "automated")   # finished after the hung one was submitted
            self.assertIsNone(status["Slow County"])            # left unchecked


class ResolveTimeLimit(unittest.TestCase):
    """A time limit on resolve keeps what was found, and a re-run skips rows already tried (California, Dec 2026)."""

    SCRIPT = r'''
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/experiments")
import state_wave as W
import batch1_wave as b1
W.DATA = Path(sys.argv[2])
d = W.test_dir(2); d.mkdir(parents=True, exist_ok=True)
p = d / "targets_tx.json"
if not p.exists():
    rows = [{"town": n, "state": "TX", "kind": "county"} for n in ("A County", "Slow County", "C County")]
    b1.save(p, {"rows": rows, "to_discover": [r["town"] for r in rows]})
W.wikidata_sites = lambda fetcher, kind: {}
seen = []
def fake(fetcher, r, name, wd):
    seen.append(r["town"])
    if r["town"] == "Slow County" and sys.argv[3] == "slow":
        time.sleep(60)
    return {**r, "website": "https://" + r["town"].split()[0].lower() + ".example.gov"}
W.resolve_row = fake
try:
    W.main(["resolve", "--batch", "2", "--state", "TX", "--workers", "3", "--time-limit", "2"])
finally:
    print("SEEN", sorted(seen), flush=True)
'''

    def test_time_limit_keeps_results_and_rerun_skips_them(self):
        import subprocess, json, time
        with tempfile.TemporaryDirectory() as tmp:
            t0 = time.monotonic()
            out = subprocess.run([sys.executable, "-c", self.SCRIPT, str(CRAWLER), tmp, "slow"], capture_output=True,
                                 text=True, timeout=30)
            self.assertLess(time.monotonic() - t0, 20)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("time limit", out.stdout)
            p = Path(tmp) / "test" / "batch2" / "targets_tx.json"
            sites = {r["town"]: r.get("website") for r in json.loads(p.read_text())["rows"]}
            self.assertTrue(sites["A County"])
            self.assertTrue(sites["C County"])
            self.assertIsNone(sites["Slow County"])
            out = subprocess.run([sys.executable, "-c", self.SCRIPT, str(CRAWLER), tmp, "fast"], capture_output=True,
                                 text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("SEEN ['Slow County']", out.stdout)
            sites = {r["town"]: r.get("website") for r in json.loads(p.read_text())["rows"]}
            self.assertTrue(all(sites.values()))


class DiscoverAfterLateWebsite(unittest.TestCase):
    """A place checked with no website is checked again once `resolve` finds one; others are left alone."""

    SCRIPT = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/experiments")
import state_wave as W
import batch1_wave as b1
from watch351 import discover_sites as D
W.DATA = Path(sys.argv[2])
d = W.test_dir(2); d.mkdir(parents=True)
rows = [{"town": "A County", "state": "TX", "kind": "county", "website": "https://a.example.gov"},
        {"town": "B County", "state": "TX", "kind": "county"},
        {"town": "C County", "state": "TX", "kind": "county", "website": "https://c.example.gov"}]
b1.save(d / "targets_tx.json", {"rows": rows, "to_discover": [r["town"] for r in rows]})
old = [{"town": "A County", "state": "TX", "kind": "county", "status": "not_automated", "reason_code": "no_website"},
       {"town": "B County", "state": "TX", "kind": "county", "status": "not_automated", "reason_code": "no_website"},
       {"town": "C County", "state": "TX", "kind": "county", "website": "https://c.example.gov",
        "status": "automated", "automated": True, "listings": []}]
b1.save(d / "towns_tx.json", {"towns": old})
seen = []
def fake(fetcher, t, st, boards):
    seen.append(t["town"])
    return {**t, "status": "automated", "automated": True, "listings": []}
D.discover_place = fake
W.main(["discover", "--batch", "2", "--state", "TX", "--workers", "2"])
print("SEEN", sorted(seen))
'''

    def test_rechecks_only_places_with_a_new_website(self):
        import subprocess, json
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, "-c", self.SCRIPT, str(CRAWLER), tmp], capture_output=True,
                                 text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("SEEN ['A County']", out.stdout)
            doc = json.loads((Path(tmp) / "test" / "batch2" / "towns_tx.json").read_text())
            st = {t["town"]: t.get("status") for t in doc["towns"]}
            self.assertEqual(st["A County"], "automated")
            self.assertEqual(st["B County"], "not_automated")

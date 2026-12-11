"""Batch 1 (OH, MI, PA, GA, NC, IN): board names, targets and gating. Offline: no network.

    cd projects/351watch/crawler && python3 -m unittest tests.test_batch1
"""

import re
import sys
import unittest
from pathlib import Path

CRAWLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CRAWLER))
sys.path.insert(0, str(CRAWLER / "experiments"))

import batch1_wave as W  # noqa: E402
from watch351 import current  # noqa: E402
from watch351.discover_sites import (BOARD_NAME, BOARD_RX, CLOSED, civicclerk_guesses,  # noqa: E402
                                     default_label, slug_hint)


def matches(st, key, label):
    inc, exc = BOARD_RX[st][key]
    return bool(re.search(inc, label, re.I)) and not re.search(exc, label, re.I)


class BoardNames(unittest.TestCase):
    CASES = {
        "PA": {"select_board": ["Board of Commissioners Meeting", "County Council Agenda", "Board of Supervisors"],
               "planning_board": ["County Planning Commission", "Planning Agency Meeting"],
               "zoning_board_of_appeals": ["Zoning Hearing Board", "ZHB Agenda"]},
        "GA": {"select_board": ["Board of Commissioners", "BOC Work Session", "Sole Commissioner Meeting"],
               "planning_board": ["Planning Commission", "Planning & Zoning Commission"],
               "zoning_board_of_appeals": ["Zoning Board of Appeals", "Board of Zoning Appeals"]},
        "NC": {"select_board": ["Board of Commissioners", "BOCC Regular Meeting"],
               "planning_board": ["Planning Board"],
               "zoning_board_of_appeals": ["Board of Adjustment", "Zoning Board of Adjustment"]},
        "IN": {"select_board": ["Board of Commissioners", "County Council"],
               "planning_board": ["Area Plan Commission", "Plan Commission", "APC Agenda"],
               "zoning_board_of_appeals": ["Board of Zoning Appeals", "BZA Meeting"]},
    }
    NOT = {
        "PA": {"select_board": ["Prison Board", "Salary Board", "Board of Elections", "Retirement Board"],
               "zoning_board_of_appeals": ["Assessment Appeals Board"]},
        "GA": {"select_board": ["Board of Education", "Development Authority", "Board of Tax Assessors"],
               "planning_board": ["Northeast Georgia Regional Commission"]},
        "NC": {"select_board": ["Board of Elections", "ABC Board", "Board of Equalization and Review"],
               "planning_board": ["Rural Planning Organization (RPO)"]},
        "IN": {"select_board": ["Drainage Board", "Board of Health", "Redevelopment Commission"],
               "planning_board": ["Board of Zoning Appeals"]},
    }

    def test_each_state_has_every_board(self):
        for st in W.STATES:
            for table in (BOARD_RX, BOARD_NAME):
                self.assertEqual(sorted(table[st]), sorted(W.ALL3), st)

    def test_labels_match(self):
        for st, boards in self.CASES.items():
            for key, labels in boards.items():
                for label in labels:
                    self.assertTrue(matches(st, key, label), f"{st} {key}: {label!r}")

    def test_other_bodies_excluded(self):
        for st, boards in self.NOT.items():
            for key, labels in boards.items():
                for label in labels:
                    self.assertFalse(matches(st, key, label), f"{st} {key} should not take {label!r}")

    def test_county_labels(self):
        self.assertEqual(default_label("NC", "county", "zoning_board_of_appeals"), "Board of Adjustment")
        self.assertEqual(default_label("PA", "county", "zoning_board_of_appeals"), "Zoning Hearing Board")
        self.assertEqual(default_label("IN", "county", "planning_board"), "Plan Commission")
        self.assertEqual(default_label("OH", "township", "select_board"), "Board of Trustees")

    def test_slug_hints(self):
        self.assertRegex("/government/zoning-hearing-board", slug_hint("PA", "zoning_board_of_appeals"))
        self.assertRegex("/departments/board-of-adjustment", slug_hint("NC", "zoning_board_of_appeals"))
        self.assertRegex("/area-plan-commission", slug_hint("IN", "planning_board"))

    def test_civicclerk_guesses(self):
        self.assertEqual(civicclerk_guesses({"town": "Wake County", "kind": "county"}, "NC"), ["wakecountync", "wakeconc"])
        self.assertIn("cherokeecountyga", civicclerk_guesses({"town": "Cherokee County", "kind": "county"}, "GA"))

    def test_boarddocs_stays_closed(self):
        self.assertIn("boarddocs", CLOSED)


CENSUS = [
    {"state": "NC", "jurisdiction": "Wake County", "kind": "county", "url_probed": "http://www.wakegov.com",
     "final_url": "https://www.wake.gov/", "coverage_bucket": "stock_adapter", "platform_or_block_reason": "legistar",
     "agenda_vendors_seen": "legistar=https://wake.legistar.com/Calendar.aspx"},
    {"state": "NC", "jurisdiction": "Ashe County", "kind": "county", "url_probed": "http://ashecountygov.com",
     "final_url": "", "coverage_bucket": "no_agenda_found", "platform_or_block_reason": "", "agenda_vendors_seen": ""},
]


class Targets(unittest.TestCase):
    def test_new_state_counties(self):
        rows, todo = W.build_targets("NC", CENSUS, None)
        self.assertEqual([r["town"] for r in rows], ["Wake County", "Ashe County"])
        self.assertEqual(todo, ["Wake County", "Ashe County"])
        self.assertEqual(rows[0]["legistar_client"], "wake")
        self.assertEqual(rows[0]["website"], "https://www.wake.gov/")
        self.assertEqual(rows[1]["website"], "http://ashecountygov.com")
        self.assertNotIn("attribute_townships", rows[0])   # NC counties zone directly

    def test_existing_rows_kept_and_unread_counties_redone(self):
        existing = [{"town": "Wake County", "kind": "county", "automated": True, "website": "https://x/"},
                    {"town": "Ashe County", "kind": "county", "automated": False, "website": None},
                    {"town": "Some Township", "kind": "township", "automated": False}]
        rows, todo = W.build_targets("PA", [dict(c, state="PA") for c in CENSUS], existing)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["website"], "https://x/")                # read county untouched
        self.assertEqual(rows[1]["website"], "http://ashecountygov.com")  # filled from the census
        self.assertTrue(rows[1]["attribute_townships"])                   # PA county planning reviews townships
        self.assertEqual(todo, ["Ashe County"])                           # townships are not rediscovered

    def test_census_has_every_county(self):
        expected = {"OH": 87, "MI": 83, "PA": 67, "GA": 159, "NC": 100, "IN": 92}
        for st, n in expected.items():
            self.assertEqual(len(W.census_counties(st)), n, st)


class Gating(unittest.TestCase):
    def test_batch_files_are_gated_and_outside_data(self):
        doc = W.towns_doc("PA", [])
        self.assertTrue(doc["gated"])
        self.assertEqual(W.TEST, W.DATA / "test" / "batch1")
        # the production run reads data/ only; nothing in data/ belongs to the batch
        self.assertFalse(current.gated_states(W.DATA) & {"PA", "GA", "NC", "IN"})


if __name__ == "__main__":
    unittest.main()

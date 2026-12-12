#!/usr/bin/env python3
"""Address watch, crawl side: finding a street address in an agenda item (never the meeting place) and putting
items on the map with tools/geocode_items.py, the geocoder stubbed.

    python3 projects/351watch/tools/test_addresses.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "crawler"))
sys.path.insert(0, str(ROOT / "tools"))

from watch351.addresses import item_addresses, item_parcels, place_for_geocoder  # noqa: E402
import geocode_items  # noqa: E402


class Addresses(unittest.TestCase):
    def test_item_address(self):
        self.assertEqual(item_addresses("Public hearing: special permit for a ground-mounted solar array at 125 Pond Street."),
                         ["125 Pond Street"])

    def test_route(self):
        self.assertEqual(item_addresses("Site plan review, battery storage, 2101 State Route 9"), ["2101 State Route 9"])

    def test_meeting_place_is_not_the_item(self):
        text = "The Planning Board will meet at Town Hall, 108 Main Street, at 7 PM."
        self.assertEqual(item_addresses(text), [])

    def test_header_address_left_out(self):
        header = "Town of Carver Planning Board 108 Main Street Carver MA"
        self.assertEqual(item_addresses("Discussion of 108 Main Street parking and 40 Elm Street solar", header),
                         ["40 Elm Street"])

    def test_parcels_kept_as_text(self):
        self.assertTrue(item_parcels("Solar on Map 12, Lot 4 off Rochester Road"))

    def test_place_names(self):
        self.assertEqual(place_for_geocoder("Augusta Charter Township"), "Augusta")
        self.assertEqual(place_for_geocoder("Town of Farmville"), "Farmville")
        self.assertEqual(place_for_geocoder("Carver"), "Carver")


class GeocodeTool(unittest.TestCase):
    def test_places_items_and_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            hits = [
                {"id": "a1", "state": "MA", "town": "Carver", "snippet": "Solar special permit at 125 Pond Street",
                 "source_url": "https://x.gov/a.pdf"},
                {"id": "b2", "state": "MA", "town": "Carver", "snippet": "Moratorium on battery storage",
                 "source_url": "https://x.gov/b.pdf"},
                {"id": "c3", "state": "MA", "town": "Carver", "snippet": "Solar at 9 Nowhere Lane",
                 "source_url": "https://x.gov/c.pdf"},
            ]
            (tmp / "hits.json").write_text(json.dumps({"hits": hits}))
            asked = []

            def fake(query):
                asked.append(query)
                return {"lat": 41.88, "lon": -70.76, "matched": "125 POND ST"} if "Pond" in query else None

            args = ["--hits", str(tmp / "hits.json"), "--out", str(tmp / "points.json"),
                    "--cache", str(tmp / "cache.json"), "--pause", "0"]
            geocode_items.main(args, lookup=fake)
            points = json.loads((tmp / "points.json").read_text())["points"]
            self.assertEqual(points, {"a1": [41.88, -70.76, "125 Pond Street"]})
            self.assertEqual(asked, ["125 Pond Street, Carver, MA", "9 Nowhere Lane, Carver, MA"])
            geocode_items.main(args, lookup=fake)  # second run: answers come from the cache
            self.assertEqual(len(asked), 2)

    def test_parse_census(self):
        doc = {"result": {"addressMatches": [{"matchedAddress": "125 POND ST, CARVER, MA, 02330",
                                              "coordinates": {"x": -70.76, "y": 41.88}}]}}
        got = geocode_items.parse_census(doc)
        self.assertEqual((got["lat"], got["lon"]), (41.88, -70.76))
        self.assertIsNone(geocode_items.parse_census({"result": {"addressMatches": []}}))


if __name__ == "__main__":
    unittest.main()

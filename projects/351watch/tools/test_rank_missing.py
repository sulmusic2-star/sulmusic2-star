"""Checks for tools/rank_missing.py: routes by reason, blocked places never get a way around, output shape."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rank_missing as R  # noqa: E402


class RankMissing(unittest.TestCase):
    def test_routes(self):
        self.assertEqual(R.route_of({"reason_code": "bot_challenge"}), "blocked")
        self.assertEqual(R.route_of({"reason_code": "vendor_blocked", "reason": "agendas on boarddocs"}), "blocked")
        self.assertEqual(R.route_of({"reason_code": "js_only"}), "new_reader")
        self.assertEqual(R.route_of({"reason_code": "no_website"}), "reader_thin")
        self.assertEqual(R.route_of({"reason_code": "no_agendas_found"}), "reader")
        self.assertEqual(R.route_of({"reason_code": "", "coverage": "via_county"}), "county")

    def test_blocked_route_is_lawful(self):
        text = R.ROUTES["blocked"][1]
        self.assertIn("legal notices", text)
        self.assertIn("needs Timothy's yes", text)

    def test_run(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "rank.json"
            note = R.NOTES / "rank_missing.md"
            before = note.read_text() if note.exists() else None
            try:
                res = R.main(["--out", str(out)])
            finally:
                if before is None:
                    note.unlink(missing_ok=True)
                else:
                    note.write_text(before)
            doc = json.loads(out.read_text())
            self.assertEqual(doc["places"], len(doc["rows"]))
            scores = [r["score"] for r in doc["rows"]]
            self.assertEqual(scores, sorted(scores, reverse=True))
            for r in doc["rows"][:50]:
                self.assertTrue(0 <= r["score"] <= 100)
                self.assertIn("buyer interest", r["estimated"])
            self.assertTrue(res["by_route"])


if __name__ == "__main__":
    unittest.main()

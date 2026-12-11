"""Legistar Web API key: sent only on API calls, kept out of logs and errors. Offline."""
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))

from watch351.adapters.legistar import LegistarAdapter  # noqa: E402
from watch351.fetch import redact  # noqa: E402
from watch351.models import Window  # noqa: E402
import legistar_recheck as LR  # noqa: E402


class Resp:
    def __init__(self, status, text="[]"):
        self.status, self.text, self.ok = status, text, status == 200


class Fetcher:
    def __init__(self, status=200, text="[]"):
        self.calls, self.status, self.text = [], status, text

    def get(self, url, max_age=None, params=None):
        self.calls.append((url, dict(params or {})))
        return Resp(self.status, self.text)


WIN = Window(date(2026, 12, 1), date(2027, 1, 31))


class Token(unittest.TestCase):
    def test_no_token_no_param(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            f = Fetcher()
            LegistarAdapter(f).events({"client": "hampton"}, WIN)
            self.assertNotIn("token", f.calls[0][1])

    def test_token_sent_on_api_only(self):
        with mock.patch.dict(os.environ, {"LEGISTAR_TOKEN": "abc123"}):
            f = Fetcher()
            LegistarAdapter(f).events({"client": "hampton"}, WIN)
            url, params = f.calls[0]
            self.assertTrue(url.startswith("https://webapi.legistar.com/v1/hampton/"))
            self.assertEqual(params["token"], "abc123")

    def test_403_message_has_no_token(self):
        with mock.patch.dict(os.environ, {"LEGISTAR_TOKEN": "abc123"}):
            with self.assertRaises(RuntimeError) as e:
                LegistarAdapter(Fetcher(403)).events({"client": "hampton"}, WIN)
            self.assertNotIn("abc123", str(e.exception))

    def test_redact(self):
        u = "https://webapi.legistar.com/v1/x/events?$orderby=EventDate&token=abc123"
        self.assertEqual(redact(u), "https://webapi.legistar.com/v1/x/events?$orderby=EventDate&token=REDACTED")
        self.assertEqual(redact("https://a.gov/x?y=1"), "https://a.gov/x?y=1")


class Recheck(unittest.TestCase):
    ROW = {"town": "City of Hampton", "state": "VA", "automated": False, "status": "not_automated",
           "vendors": {"legistar": {"client": "hampton", "status": "vendor_blocked", "detail": "403"}},
           "listings": [{"board": "City Council", "board_key": "select_board", "client": "hampton"}]}

    def test_finds_blocked_rows(self):
        self.assertEqual(len(LR.blocked_rows([self.ROW, {"town": "x", "listings": []}])), 1)

    def test_readable_when_agendas(self):
        text = '[{"EventBodyName": "City Council", "EventDate": "2026-12-15T00:00:00", "EventAgendaFile": "a.pdf"}]'
        with mock.patch.dict(os.environ, {"LEGISTAR_TOKEN": "abc123"}):
            res = LR.check_row(LegistarAdapter(Fetcher(200, text)), self.ROW, date(2026, 12, 11))
        self.assertTrue(res["readable"])
        self.assertEqual(res["boards"]["City Council"]["with_agenda"], 1)

    def test_refused(self):
        with mock.patch.dict(os.environ, {"LEGISTAR_TOKEN": "abc123"}):
            res = LR.check_row(LegistarAdapter(Fetcher(403)), self.ROW, date(2026, 12, 11))
        self.assertFalse(res["answers"])
        self.assertNotIn("abc123", str(res))

    def test_nothing_without_token(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(LR.main(["x.json", "--report", "/dev/null"]), 0)


if __name__ == "__main__":
    unittest.main()

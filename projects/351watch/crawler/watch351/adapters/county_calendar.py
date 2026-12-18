"""Dutchess County, New York calendar API (coverage push 2026-12): the county posts each Legislature
meeting as an event on its countywide calendar (https://www.dutchessny.gov/Calendar-Page.htm), and the
event's description is the agenda itself: the list of resolutions by number and title, each linked to
its PDF. The calendar page loads its events from a public JSON route:

    GET {api}/PublishedEvents?start=YYYY-MM-DD&end=YYYY-MM-DD
    -> [{activityID, subject, startDateTimeUtc "YYYY-MM-DDTHH:MM:SS", activityDescription (HTML, entity-
         escaped once), status, ...}]

An event is taken when its subject matches the listing's pattern, it is not cancelled and its
description holds at least 300 characters of text. The agenda text travels on the document itself
(extra["inline_html"], read by crawl.scan_document_full without another request). Its URL is the human
calendar page with a fragment keyed by the event id and the description's hash, so a description that
changes later is read again. Per listing in the town config:

    {"board": "County Legislature", "board_key": "select_board", "platform": "county_calendar",
     "url": "https://www.dutchessny.gov/Calendar-Page.htm",             # the human page
     "api": "https://apps.dutchessny.gov/CountyCalendarEventAPI",
     "subject_pattern": "^Legislative (?:Board|Committee)"}
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date, timedelta

from bs4 import BeautifulSoup

from ..models import AgendaDoc, Window
from .base import Adapter


def parse_events(payload) -> list[dict]:
    """[{id, subject, date, html, text, status}] from the PublishedEvents route."""
    out = []
    for e in payload if isinstance(payload, list) else []:
        if not isinstance(e, dict):
            continue
        try:
            d = date.fromisoformat(str(e.get("startDateTimeUtc") or "")[:10])
        except ValueError:
            continue
        raw = html.unescape(e.get("activityDescription") or "")
        out.append({"id": str(e.get("activityID") or "").strip(), "subject": " ".join((e.get("subject") or "").split()),
                    "date": d, "html": raw, "status": str(e.get("status") or ""),
                    "text": BeautifulSoup(raw, "lxml").get_text("\n", strip=True)})
    return out


class CountyCalendarAdapter(Adapter):
    platform = "county_calendar"

    def events(self, api: str, window: Window) -> list[dict]:
        # the start date is in UTC; a day either side keeps evening meetings inside the window
        resp = self.get_listing(f"{api}/PublishedEvents", params={
            "start": (window.start - timedelta(days=1)).isoformat(), "end": (window.end + timedelta(days=1)).isoformat()})
        if not resp.ok:
            raise RuntimeError(f"county calendar HTTP {resp.status}")
        return parse_events(json.loads(resp.text))

    def discover(self, cfg: dict) -> list[dict]:
        return cfg.get("listings", [])

    def list_agendas(self, cfg: dict, window: Window) -> list[AgendaDoc]:
        docs, cache = [], {}
        for listing in cfg.get("listings", []):
            api = listing["api"].rstrip("/")
            if api not in cache:
                cache[api] = self.events(api, window)
            rx = re.compile(listing.get("subject_pattern") or re.escape(listing["board"]), re.I)
            for ev in cache[api]:
                if ev["date"] not in window or not rx.search(ev["subject"]) or not ev["id"]:
                    continue
                if re.search(r"cancel", ev["subject"] + " " + ev["status"] + " " + ev["text"][:300], re.I):
                    continue
                if len(ev["text"]) < 300:
                    continue
                h = hashlib.sha256(ev["text"].encode("utf-8")).hexdigest()[:12]
                docs.append(AgendaDoc(
                    town=cfg["town"], board=listing["board"], board_key=listing["board_key"],
                    meeting_date=ev["date"], title=f"{ev['subject']} {ev['date'].isoformat()} agenda",
                    url=f"{listing['url']}#event-{ev['id']}-{h}",
                    listing_url=listing["url"], extra={"kind": "agenda", "inline_html": ev["html"]},
                ))
        return docs

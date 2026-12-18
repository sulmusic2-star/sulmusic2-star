"""WordPress "My Calendar" event agendas (coverage push 2026-12): Lansing Charter Township, Michigan,
posts each meeting as a calendar event whose description is the agenda
(https://lansingtwpmi.gov/mc-events/<slug>/). The plugin's public REST route lists the events of a
date range:

    GET {site}/wp-json/my-calendar/v1/events?from=YYYY-MM-DD&to=YYYY-MM-DD
    -> {"2026-12-15": [{event_title, event_begin, event_desc (HTML), event_post (post id), ...}], ...}

(a day's events can also come as an object keyed by occurrence id). An event is taken when its title
matches the listing's board pattern, it is not cancelled and its description holds an agenda (the word
"agenda" or numbered items); events that only carry the boilerplate notice are skipped. The document URL
is the event's own page ({site}/?p={event_post}, which WordPress redirects to /mc-events/<slug>/) with a
fragment keyed by the description's hash, so an agenda posted later into the same event is read again.
Per listing in the town config:

    {"board": "Planning Commission", "board_key": "planning_board", "platform": "my_calendar",
     "url": "https://lansingtwpmi.gov/planning-commission/",   # the human page
     "site": "https://lansingtwpmi.gov",                      # optional, default: url's origin
     "title_pattern": "^Planning Commission"}                 # regex on the event title
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ..models import AgendaDoc, Window
from .base import LISTING_MAX_AGE, Adapter

_AGENDA = re.compile(r"\bagenda\b|^\s*(?:\d{1,2}|[IVX]{1,4}|[A-H])[.)]\s+\S", re.I | re.M)


def _text(html: str) -> str:
    return BeautifulSoup(html or "", "lxml").get_text("\n", strip=True)


def parse_events(payload) -> list[dict]:
    """[{title, date, post, text}] from the events route, one per occurrence."""
    out = []
    if not isinstance(payload, dict):
        return out
    for day, evs in payload.items():
        try:
            d = date.fromisoformat(day[:10])
        except ValueError:
            continue
        for e in (evs.values() if isinstance(evs, dict) else evs or []):
            if not isinstance(e, dict):
                continue
            out.append({"title": " ".join((e.get("event_title") or "").split()), "date": d,
                        "post": str(e.get("event_post") or "").strip(), "text": _text(e.get("event_desc") or "")})
    return out


class MyCalendarAdapter(Adapter):
    platform = "my_calendar"

    def events(self, site: str, window: Window) -> list[dict]:
        url = f"{site}/wp-json/my-calendar/v1/events"
        resp = self.get_listing(url, params={"from": window.start.isoformat(), "to": window.end.isoformat()})
        if not resp.ok:
            raise RuntimeError(f"My Calendar events HTTP {resp.status}")
        return parse_events(json.loads(resp.text))

    def discover(self, cfg: dict) -> list[dict]:
        return cfg.get("listings", [])

    def list_agendas(self, cfg: dict, window: Window) -> list[AgendaDoc]:
        docs, cache = [], {}
        for listing in cfg.get("listings", []):
            p = urlsplit(listing["url"])
            site = (listing.get("site") or f"{p.scheme}://{p.netloc}").rstrip("/")
            if site not in cache:
                cache[site] = self.events(site, window)
            rx = re.compile(listing.get("title_pattern") or re.escape(listing["board"]), re.I)
            for ev in cache[site]:
                if ev["date"] not in window or not rx.search(ev["title"]) or not ev["post"].isdigit():
                    continue
                if re.search(r"\bcancel", ev["title"] + " " + ev["text"][:300], re.I):
                    continue
                if len(ev["text"]) < 400 or not _AGENDA.search(ev["text"]):
                    continue
                h = hashlib.sha256(ev["text"].encode("utf-8")).hexdigest()[:12]
                docs.append(AgendaDoc(
                    town=cfg["town"], board=listing["board"], board_key=listing["board_key"],
                    meeting_date=ev["date"], title=f"{ev['title']} {ev['date'].isoformat()} agenda",
                    url=f"{site}/?p={ev['post']}#agenda-{ev['date'].isoformat()}-{h}",
                    listing_url=listing["url"], extra={"kind": "agenda", "self_page": True},
                ))
        return docs

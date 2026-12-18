"""eSCRIBE published-meetings portal (https://pub-<client>.escribemeetings.com).

The portal home page is server-rendered and lists every upcoming meeting with
its type, date and published files. Each agenda file link carries an
aria-label such as

    "Agenda (PDF) for Town Board Regular Meeting 13 October 2026"
    -> /FileStream.ashx?DocumentId=10031          (the agenda PDF, plain GET)

Some portals (Bakersfield, CA) show no file links on the home page; their own
calendar page loads meetings with a read-only POST JSON call,
POST /MeetingsCalendarView.aspx/GetCalendarMeetings {"calendarStartDate": "YYYY-MM-DD",
"calendarEndDate": "YYYY-MM-DD"} -> {"d": [{MeetingName, StartDate "YYYY/MM/DD HH:MM:SS",
HasAgenda, MeetingDocumentLink: [{Format ".pdf"|"HTML", Type "Agenda"|..., Title, Url}]}]}.
Set "calendar": true on the listing to read that call too (for the crawl window). Per
listing in the town config:

    {"board": "Town Board", "board_key": "select_board",
     "url": "https://pub-southamptonny.escribemeetings.com/",
     "meeting_type": "^Town Board (Regular|Special)"}     # regex on the meeting type name

When a meeting has both "Agenda (PDF)" and "Agenda Full Package (PDF)", only the
agenda is taken (packages can run to hundreds of pages); a package is used when it
is the only agenda file.

Some eSCRIBE tenants put file downloads (FileStream.ashx) behind a "Verifying your
browser" challenge, which is never solved here. Set "format": "html" on the listing to
read the portal's own HTML agenda view instead (Meeting.aspx?Id=...&Agenda=Agenda, linked
on the portal as "Agenda ... (HTML)"); it is served without a challenge.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from ..models import AgendaDoc, Window
from .base import LISTING_MAX_AGE, Adapter

_LABEL = re.compile(r"^(Agenda(?: Full Package)?) \((PDF|HTML)\) for (.+?) (\d{1,2} [A-Z][a-z]+ 20\d\d)\s*$")


def parse_calendar(payload, portal: str, abs_url) -> list[dict]:
    """[{type, date, Agenda?, Agenda Full Package?, HTML?}] from a GetCalendarMeetings response."""
    rows = payload.get("d") if isinstance(payload, dict) else payload
    out = []
    for o in rows or []:
        try:
            when = datetime.strptime((o.get("StartDate") or "")[:10], "%Y/%m/%d").date()
        except ValueError:
            continue
        rec = {"type": " ".join((o.get("MeetingName") or "").split()), "date": when}
        for d in o.get("MeetingDocumentLink") or []:
            url, typ, title = d.get("Url") or "", d.get("Type") or "", d.get("Title") or ""
            if not url or typ != "Agenda" and "package" not in title.lower():
                continue
            if (d.get("Format") or "").upper() == "HTML":
                rec.setdefault("HTML", abs_url(portal, url))
            elif "package" in title.lower():
                rec.setdefault("Agenda Full Package", abs_url(portal, url))
            else:
                rec.setdefault("Agenda", abs_url(portal, url))
        if rec["type"] and len(rec) > 2:
            out.append(rec)
    return out


class EscribeAdapter(Adapter):
    platform = "escribe"

    def meetings(self, portal: str) -> list[dict]:
        resp = self.get_listing(portal)
        if not resp.ok:
            raise RuntimeError(f"eSCRIBE portal HTTP {resp.status}")
        found: dict[tuple[str, str], dict] = {}
        for a in self.soup(resp).select("a[href*='FileStream.ashx?DocumentId='], a[href*='Agenda=Agenda']"):
            m = _LABEL.match(" ".join((a.get("aria-label") or "").split()))
            if not m:
                continue
            kind, fmt, mtype, day = m.group(1), m.group(2), m.group(3).strip(), m.group(4)
            when = datetime.strptime(day, "%d %B %Y").date()
            rec = found.setdefault((mtype, day), {"type": mtype, "date": when})
            rec.setdefault(kind if fmt == "PDF" else "HTML", self.abs_url(portal, a["href"]))
        return list(found.values())

    def calendar_meetings(self, portal: str, window: Window) -> list[dict]:
        """Meetings in the window from the portal's calendar JSON call (the call its own calendar page makes)."""
        api = portal.rstrip("/") + "/MeetingsCalendarView.aspx/GetCalendarMeetings"
        resp = self.fetcher.post_json(api, {"calendarStartDate": window.start.isoformat(),
                                            "calendarEndDate": window.end.isoformat()}, max_age=LISTING_MAX_AGE)
        if not resp.ok:
            raise RuntimeError(f"eSCRIBE calendar HTTP {resp.status}")
        return parse_calendar(json.loads(resp.text), portal, self.abs_url)

    def discover(self, cfg: dict) -> list[dict]:
        return cfg.get("listings", [])

    def list_agendas(self, cfg: dict, window: Window) -> list[AgendaDoc]:
        docs = []
        by_portal: dict[str, list[dict]] = {}
        for listing in cfg.get("listings", []):
            portal = listing["url"]
            if portal not in by_portal:
                by_portal[portal] = self.meetings(portal)
            if listing.get("calendar") and (portal, "calendar") not in by_portal:
                by_portal[(portal, "calendar")] = []
                have = {(m["type"], m["date"]) for m in by_portal[portal]}
                for m in self.calendar_meetings(portal, window):
                    if (m["type"], m["date"]) not in have:
                        by_portal[portal].append(m)
            rx = re.compile(listing.get("meeting_type") or re.escape(listing["board"]), re.I)
            for mt in by_portal[portal]:
                if not rx.search(mt["type"]) or mt["date"] not in window:
                    continue
                if listing.get("format") == "html":
                    url = mt.get("HTML")
                else:
                    url = mt.get("Agenda") or mt.get("Agenda Full Package")
                if not url:
                    continue
                docs.append(AgendaDoc(
                    town=cfg["town"], board=listing["board"], board_key=listing["board_key"],
                    meeting_date=mt["date"], title=f"{mt['type']} {mt['date'].isoformat()} agenda",
                    url=url, listing_url=portal, extra={"meeting_type": mt["type"]},
                ))
        return docs

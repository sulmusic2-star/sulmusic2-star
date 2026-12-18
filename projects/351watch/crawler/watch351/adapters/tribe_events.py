"""WordPress "The Events Calendar" (Tribe) meetings (coverage push 2026-12): many county and town sites
post each meeting as a calendar event, with the agenda or packet PDF linked in the event's description
or, on some sites, the agenda typed into the description itself. The plugin's public REST route lists
the events of a date range:

    GET {site}/wp-json/tribe/events/v1/events?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD&per_page=50&page=N
    -> {"events": [{id, url, title, description (HTML), start_date "YYYY-MM-DD HH:MM:SS", ...}],
        "total": n, "total_pages": n}

An event is taken when its title matches the listing's pattern and it is not cancelled. Its documents
are the description's links to PDF/Word files whose link text or file name matches doc_pattern
(default: agenda, packet). An event with no such file whose description holds an agenda (300+
characters with the word "agenda" or numbered items) is read from that text (extra["inline_html"],
see crawl.scan_document_full), under the event's own URL plus a fragment keyed by the text's hash.
First user: the Rensselaer County Legislature (rensselaercounty.org). Per listing in the town config:

    {"board": "County Legislature", "board_key": "select_board", "platform": "tribe_events",
     "url": "https://www.rensselaercounty.org/events",     # the human calendar page
     "site": "https://www.rensselaercounty.org",          # optional, default: url's origin
     "title_pattern": "Regular Meeting|Special Meeting",  # regex on the event title
     "doc_pattern": "packet|agenda"}                      # optional
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from ..models import AgendaDoc, Window
from .base import Adapter

_FILE = re.compile(r"\.(?:pdf|docx?)(?:$|[?#])", re.I)
_AGENDA = re.compile(r"\bagenda\b|^\s*(?:\d{1,2}|[IVX]{1,4}|[A-H])[.)]\s+\S", re.I | re.M)
MAX_PAGES = 6


def parse_events(payload) -> list[dict]:
    """[{id, url, title, date, html, text, files: [(link text, abs url)]}] from one page of the route."""
    out = []
    for e in (payload or {}).get("events", []) if isinstance(payload, dict) else []:
        if not isinstance(e, dict):
            continue
        try:
            d = date.fromisoformat(str(e.get("start_date") or "")[:10])
        except ValueError:
            continue
        raw = e.get("description") or ""
        soup = BeautifulSoup(raw, "lxml")
        base = e.get("url") or ""
        files = []
        for a in soup.find_all("a", href=True):
            u = urljoin(base, a["href"].strip())
            if u.startswith("http") and _FILE.search(u):
                files.append((" ".join(a.get_text(" ", strip=True).split()), u))
        out.append({"id": str(e.get("id") or ""), "url": base, "date": d, "html": raw, "files": files,
                    "title": " ".join(html.unescape(e.get("title") or "").split()),
                    "text": soup.get_text("\n", strip=True)})
    return out


class TribeEventsAdapter(Adapter):
    platform = "tribe_events"

    def events(self, site: str, window: Window) -> list[dict]:
        out = []
        for page in range(1, MAX_PAGES + 1):
            resp = self.get_listing(f"{site}/wp-json/tribe/events/v1/events", params={
                "start_date": window.start.isoformat(), "end_date": window.end.isoformat(),
                "per_page": 50, "page": page})
            if resp.status == 404 and page > 1:
                break   # past the last page
            if not resp.ok:
                raise RuntimeError(f"Events Calendar HTTP {resp.status}")
            payload = json.loads(resp.text)
            out.extend(parse_events(payload))
            if page >= int(payload.get("total_pages") or 1):
                break
        return out

    def discover(self, cfg: dict) -> list[dict]:
        return cfg.get("listings", [])

    def list_agendas(self, cfg: dict, window: Window) -> list[AgendaDoc]:
        docs, cache, seen = [], {}, set()
        for listing in cfg.get("listings", []):
            p = urlsplit(listing["url"])
            site = (listing.get("site") or f"{p.scheme}://{p.netloc}").rstrip("/")
            if site not in cache:
                cache[site] = self.events(site, window)
            rx = re.compile(listing.get("title_pattern") or re.escape(listing["board"]), re.I)
            doc_rx = re.compile(listing.get("doc_pattern") or r"agenda|packet", re.I)
            for ev in cache[site]:
                if ev["date"] not in window or not rx.search(ev["title"]):
                    continue
                if re.search(r"\bcancel", ev["title"] + " " + ev["text"][:300], re.I):
                    continue
                files = [(t, u) for t, u in ev["files"]
                         if doc_rx.search(t) or doc_rx.search(unquote(urlsplit(u).path.rsplit("/", 1)[-1]))]
                common = dict(town=cfg["town"], board=listing["board"], board_key=listing["board_key"],
                              meeting_date=ev["date"], listing_url=listing["url"])
                for t, u in files:
                    if u in seen:
                        continue
                    seen.add(u)
                    docs.append(AgendaDoc(title=f"{ev['title']}: {t or u.rsplit('/', 1)[-1]}", url=u,
                                          extra={"kind": "agenda"}, **common))
                if files or not ev["url"] or len(ev["text"]) < 300 or not _AGENDA.search(ev["text"]):
                    continue
                h = hashlib.sha256(ev["text"].encode("utf-8")).hexdigest()[:12]
                docs.append(AgendaDoc(title=f"{ev['title']} {ev['date'].isoformat()} agenda",
                                      url=f"{ev['url']}#agenda-{ev['date'].isoformat()}-{h}",
                                      extra={"kind": "agenda", "inline_html": ev["html"]}, **common))
        return docs

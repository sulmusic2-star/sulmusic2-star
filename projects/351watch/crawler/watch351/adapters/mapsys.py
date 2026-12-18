"""MapSys CRMS public agenda portals (coverage push 2026-12): Licking County, Ohio, posts the
commissioners' tentative agendas at https://crms-licking-public.poweredbymapsys.com/agenda.

The portal page is an Angular app. It reads its agenda list from a public search API that its own page
calls: POST {api}/api/public/searchAgendas with a JSON body {"page": 0, "pageSize": N} (page is
0-based, newest first) returning {"data": {"results": [{agendaId, agendaName, agendaDescription,
agendaDate "MM/DD/YYYY"}], "total": N}, "success": true}. Each agenda's PDF is at
{api}/documents/agendas/{agendaId} (what the page's "View Agenda" opens). Per listing in the town config:

    {"board": "Board of Commissioners", "board_key": "select_board", "platform": "mapsys_crms",
     "url": "https://crms-licking-public.poweredbymapsys.com/agenda",   # the human page
     "api": "https://crms-licking-public.poweredbymapsys.com",          # optional, default: url's origin
     "name_pattern": "Commissioner",                                    # optional regex on agendaName
     "page_size": 25}                                                   # optional

One POST per portal per run (25 newest agendas covers more than the crawl window for a weekly board).
Every request goes through PoliteFetcher (robots.txt, per-host interval, cache).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from urllib.parse import urlsplit

from ..models import AgendaDoc, Window
from .base import LISTING_MAX_AGE, Adapter


def _origin(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def parse_results(payload: dict) -> list[dict]:
    """[{id, name, date}] from a searchAgendas response; rows without an id or a readable date dropped."""
    data = (payload or {}).get("data") or {}
    out = []
    for r in data.get("results") or []:
        aid = (r.get("agendaId") or "").strip()
        raw = (r.get("agendaDate") or "").strip()
        when = None
        for fmt in ("%m/%d/%Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                when = datetime.strptime(raw[:19] if "T" in raw else raw, fmt).date()
                break
            except ValueError:
                continue
        if aid and when:
            out.append({"id": aid, "name": " ".join((r.get("agendaName") or "").split()), "date": when})
    return out


class MapSysCRMSAdapter(Adapter):
    platform = "mapsys_crms"

    def agendas(self, api: str, page_size: int = 25) -> list[dict]:
        resp = self.fetcher.post_json(api.rstrip("/") + "/api/public/searchAgendas",
                                      {"page": 0, "pageSize": page_size}, max_age=LISTING_MAX_AGE)
        if not resp.ok:
            raise RuntimeError(f"MapSys searchAgendas HTTP {resp.status}")
        return parse_results(json.loads(resp.text))

    def discover(self, cfg: dict) -> list[dict]:
        return cfg.get("listings", [])

    def list_agendas(self, cfg: dict, window: Window) -> list[AgendaDoc]:
        docs = []
        for listing in cfg.get("listings", []):
            api = (listing.get("api") or _origin(listing["url"])).rstrip("/")
            rx = re.compile(listing.get("name_pattern") or ".", re.I)
            for a in self.agendas(api, int(listing.get("page_size") or 25)):
                if a["date"] not in window or not rx.search(a["name"]):
                    continue
                if re.search(r"\bcancel", a["name"], re.I):
                    continue
                docs.append(AgendaDoc(
                    town=cfg["town"], board=listing["board"], board_key=listing["board_key"],
                    meeting_date=a["date"], title=a["name"] or f"Agenda {a['date'].isoformat()}",
                    url=f"{api}/documents/agendas/{a['id']}", listing_url=listing["url"],
                    extra={"kind": "agenda", "mapsys_id": a["id"]},
                ))
        return docs

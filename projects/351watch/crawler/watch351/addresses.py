"""Street addresses named in an agenda item, for the address watch (alerts for items near a home or a site).

An item's address is the property the item is about: "Public hearing ... special permit for a ground-mounted
solar array at 243 Riverneck Road". The meeting's own address (the town hall in the agenda's header, "Town
Hall, 1 Main Street") is not, so an address that also appears in the document's header, or right after a
meeting-place word, is left out. Parcel numbers ("Map 4 Lot 7") are kept as text only: turning them into a
point needs each county's parcel map, which we don't have yet.
"""
from __future__ import annotations

import re

SUFFIX = (r"Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Way|Highway|Hwy|Boulevard|Blvd|Place|Pl|Turnpike|Tpke|"
          r"Circle|Cir|Court|Ct|Pike|Parkway|Pkwy|Trail|Terrace|Ter|Extension|Ext")
# "243 Riverneck Road", "1400 Marlin Road", "2928 Parkersburg Turnpike", "8970 N. Whittaker Rd", "0 Wareham Street"
ADDRESS = re.compile(
    rf"\b(\d{{1,6}}[A-Z]?(?:-\d+)?)\s+((?:(?:North|South|East|West|N|S|E|W)\.?\s+)?(?:[A-Z][A-Za-z'’]+\.?\s+){{1,3}}(?:{SUFFIX}))\b\.?")
ROUTE = re.compile(r"\b(\d{1,6})\s+((?:State\s+)?(?:Route|Rte|US Route|Highway|Hwy)\.?\s+\d{1,4}[A-Z]?)\b")
PARCEL = re.compile(r"\b(?:Map\s+\d+[A-Z]?\s*,?\s*(?:Lot|Parcel)\s+\d+[\w.-]*|(?:Parcel|PIN|Tax Map|Assessor'?s? (?:Map|Parcel))"
                    r"\s*(?:ID|No\.?|Number|#)?\s*:?\s*[\dA-Z][\dA-Z.-]{3,})", re.I)
VENUE = re.compile(r"(?:town hall|city hall|municipal (?:building|center|offices?)|meeting room|library|senior center|"
                   r"community center|held at|located at the|auditorium|chambers?|zoom|webinar|office)[^.]{0,40}$", re.I)


def _norm(a: str) -> str:
    return re.sub(r"\s+", " ", a).strip(" .,").lower()


def item_addresses(text: str, header: str = "") -> list[str]:
    """Street addresses in an item's text, in order, without the meeting place's. `header` is the start of the
    agenda (where the meeting place is printed)."""
    head = _norm(header or "")
    out, seen = [], set()
    for rx in (ADDRESS, ROUTE):
        for m in rx.finditer(text or ""):
            num, street = m.group(1), " ".join(m.group(2).split())
            addr = f"{num} {street}".rstrip(".")
            key = _norm(addr)
            if key in seen or (head and key in head):
                continue
            if VENUE.search((text or "")[max(0, m.start() - 60):m.start()]):
                continue  # "...at Town Hall, 1 Main Street": where the meeting is held
            seen.add(key)
            out.append(re.sub(r"^0\s+", "", addr))
    return out


def item_parcels(text: str) -> list[str]:
    return list(dict.fromkeys(" ".join(m.group(0).split()) for m in PARCEL.finditer(text or "")))


def place_for_geocoder(town: str) -> str:
    """The city part of a geocoder query: "Augusta Charter Township" -> "Augusta", "Town of Farmville" -> "Farmville",
    "Goochland County" stays as it is (a county is a fine place to search in)."""
    t = re.sub(r"\(.*?\)", "", town or "")
    t = re.sub(r"^(?:Town|City|Village|Borough) of\s+", "", t.strip(), flags=re.I)
    t = re.sub(r"\s+(?:Charter\s+)?Township$", "", t, flags=re.I)
    return t.strip()

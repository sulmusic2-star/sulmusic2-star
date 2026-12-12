#!/usr/bin/env python3
"""Put agenda items on the map for the address watch: data/item_points.json ({hit id: [lat, lon, address]}).

Run where the daily crawl runs, after current.py (it needs the network: the US Census Bureau's free geocoder,
no key). For each current hit whose item names a street address (crawler/watch351/addresses.py: the item's
own words plus the agenda text just after them, never the meeting place), it asks the geocoder for
"<address>, <town>, <state>" and keeps the point when the geocoder matched it. A point more than 15 miles from
the town's centre (geo/town_points.json, where we have it) is dropped as a wrong match. Answers are cached in
data/geocode_cache.json, so a run only asks about new addresses.

Items with no address, or none the geocoder could place, are not in the file: the address watch matches them
on their town instead.

    python3 tools/geocode_items.py               # new items
    python3 tools/geocode_items.py --limit 100   # a quick check
    python3 tools/geocode_items.py --dry-run     # list the addresses found, ask nothing
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "crawler"))

from watch351.addresses import item_addresses, place_for_geocoder  # noqa: E402

DATA = ROOT / "data"
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
MAX_MILES = 15.0


def miles(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def census_lookup(query: str, session=None) -> dict | None:
    """{lat, lon, matched} for a one-line address, or None. The Census geocoder's documented JSON shape:
    result.addressMatches[].coordinates {x: lon, y: lat} and matchedAddress."""
    import requests
    s = session or requests
    r = s.get(CENSUS, params={"address": query, "benchmark": "Public_AR_Current", "format": "json"}, timeout=30)
    r.raise_for_status()
    return parse_census(r.json())


def parse_census(doc: dict) -> dict | None:
    matches = ((doc or {}).get("result") or {}).get("addressMatches") or []
    if not matches:
        return None
    m = matches[0]
    c = m.get("coordinates") or {}
    if not isinstance(c.get("x"), (int, float)) or not isinstance(c.get("y"), (int, float)):
        return None
    return {"lat": round(c["y"], 6), "lon": round(c["x"], 6), "matched": m.get("matchedAddress") or ""}


def item_text(h: dict, docs_text: dict) -> str:
    """The item's words plus the 300 characters after them in the agenda (where the address often is)."""
    snip = h.get("snippet") or ""
    full = docs_text.get(h.get("source_url") or "") or ""
    probe = " ".join(snip.split())[:80]
    at = full.find(probe) if probe else -1
    return full[at:at + len(snip) + 300] if at >= 0 else snip


def load_docs_text() -> dict:
    out = {}
    for path in sorted((DATA / "search").glob("*/*.jsonl")):
        with path.open(encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if d.get("url"):
                    out[d["url"]] = d.get("text") or ""
    return out


def main(argv=None, lookup=census_lookup) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, default=0, help="ask about at most this many new addresses")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--hits", type=Path, default=DATA / "hits_current.json")
    ap.add_argument("--out", type=Path, default=DATA / "item_points.json")
    ap.add_argument("--cache", type=Path, default=DATA / "geocode_cache.json")
    ap.add_argument("--pause", type=float, default=0.3, help="seconds between geocoder calls")
    args = ap.parse_args(argv)

    hits = json.loads(args.hits.read_text())["hits"]
    cache = json.loads(args.cache.read_text()) if args.cache.exists() else {}
    centers = {}
    tp = ROOT / "geo" / "town_points.json"
    if tp.exists():
        centers = json.loads(tp.read_text()).get("points", {})
    docs_text = load_docs_text() if (DATA / "search").exists() else {}

    points, asked, stats = {}, 0, {"items_with_address": 0, "placed": 0, "no_match": 0, "too_far": 0, "errors": 0}
    for h in hits:
        if h.get("source", "agenda") != "agenda":
            continue
        header = (docs_text.get(h.get("source_url") or "") or "")[:600]
        addrs = item_addresses(item_text(h, docs_text), header)
        if not addrs:
            continue
        stats["items_with_address"] += 1
        addr = addrs[0]
        query = f"{addr}, {place_for_geocoder(h['town'])}, {h['state']}"
        if args.dry_run:
            print(f"{h['id']}  {query}")
            continue
        if query not in cache:
            if args.limit and asked >= args.limit:
                continue
            try:
                cache[query] = lookup(query)
            except Exception as err:  # noqa: BLE001 - one bad answer must not stop the run
                stats["errors"] += 1
                print(f"geocoder error for {query!r}: {err}", file=sys.stderr)
                continue
            asked += 1
            time.sleep(args.pause)
        got = cache.get(query)
        if not got:
            stats["no_match"] += 1
            continue
        center = centers.get(f"{h['state']}:{h['town']}")
        if center and miles(center, (got["lat"], got["lon"])) > MAX_MILES:
            stats["too_far"] += 1
            continue
        points[h["id"]] = [got["lat"], got["lon"], addr]
        stats["placed"] += 1

    if not args.dry_run:
        args.cache.write_text(json.dumps(cache, indent=0, sort_keys=True) + "\n")
        args.out.write_text(json.dumps({
            "_about": "Map point of each current item that names a street address: [lat, lon, address]. "
                      "From tools/geocode_items.py (US Census Bureau geocoder). Items not listed match on their town.",
            "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "points": dict(sorted(points.items())),
        }, separators=(",", ":")) + "\n")
    print(f"geocode_items: {stats}; asked the geocoder {asked} times")
    return 0


if __name__ == "__main__":
    sys.exit(main())

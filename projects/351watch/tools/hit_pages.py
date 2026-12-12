#!/usr/bin/env python3
"""Find the PDF page of every current hit and write data/hit_pages.json ({hit id: page}).

Run on the machine that runs the daily crawl, after current.py has written data/hits_current.json. It reads
agendas from the crawler's fetch cache only (no network: the crawl has already downloaded every document it
cites), re-extracts the text with its page breaks and records the page that holds each hit's snippet. Hits
already in the file are kept, so a run only does the new ones; ids no longer current are dropped.

    python3 tools/hit_pages.py            # new hits only
    python3 tools/hit_pages.py --all      # redo every hit
    python3 tools/hit_pages.py --limit 50 # a quick check

The site build copies the file to site/data/hit_pages.json; the pages and the alert API read it from there.
A hit without an entry simply links to the agenda's first page, as before.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "crawler"))

from watch351.extract import extract  # noqa: E402
from watch351.fetch import FetchError, PoliteFetcher  # noqa: E402
from watch351.pages import looks_pdf, page_of  # noqa: E402

DATA = ROOT / "data"
OUT = DATA / "hit_pages.json"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="redo hits that already have a page")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many documents")
    ap.add_argument("--hits", type=Path, default=DATA / "hits_current.json")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--cache", type=Path, default=None, help="fetch cache folder (default: the crawler's)")
    args = ap.parse_args(argv)

    hits = json.loads(args.hits.read_text())["hits"]
    old = {} if args.all or not args.out.exists() else json.loads(args.out.read_text()).get("pages", {})
    current = {h["id"] for h in hits}
    pages = {k: v for k, v in old.items() if k in current}
    todo: dict[str, list[dict]] = {}
    for h in hits:
        if h["id"] in pages or h.get("source", "agenda") != "agenda":
            continue
        url = h.get("source_url") or ""
        if looks_pdf(url, h.get("text_source")):
            todo.setdefault(url, []).append(h)

    fetcher = PoliteFetcher(args.cache, offline=True) if args.cache else PoliteFetcher(offline=True)
    stats = {"documents": 0, "not_cached": 0, "no_breaks": 0, "found": 0, "not_found": 0}
    for n, (url, group) in enumerate(sorted(todo.items())):
        if args.limit and n >= args.limit:
            break
        try:
            ex = extract(fetcher.get(url))
        except FetchError:
            stats["not_cached"] += 1
            continue
        stats["documents"] += 1
        if "\f" not in (ex.text or ""):
            stats["no_breaks"] += 1
            continue
        for h in group:
            p = page_of(ex.text, h.get("snippet") or "")
            if p:
                pages[h["id"]] = p
                stats["found"] += 1
            else:
                stats["not_found"] += 1

    args.out.write_text(json.dumps({
        "_about": "PDF page of each current hit's snippet (1-based), from tools/hit_pages.py. "
                  "Agenda links open at #page=N; hits not listed open at page 1.",
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pages": dict(sorted(pages.items())),
    }, indent=0, sort_keys=False) + "\n")
    print(f"hit_pages: {len(pages)} hits with a page; this run {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

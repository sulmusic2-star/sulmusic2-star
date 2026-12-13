"""Monthly light refresh of one state's towns file: no full re-read.

For each place in the towns file from the last full pass (or the last refresh):
  read places      fetch each agenda listing once; only if one fails (gone, moved, error) is the place discovered
                   again, and the result is recorded as moved (read again at a new page) or broke (no longer read;
                   the last good row is kept, marked check_failed, so one bad day does not drop the place)
  no website       look for its official website again (Wikidata, then the usual government domains); when one is
                   found, discover the place, and record it as new if it now reads cleanly
  failed to load   places that were unreachable or answered with a server error last time are discovered once more,
                   since those failures are often temporary
--deep (the second gap fill): read places are left as they are (the first gap fill just checked them); places whose
site gave no agendas are discovered again with the deeper search (more pages, the site's sitemap, common agenda
addresses) and then at their official addresses; places with no website are tried only at addresses not tried
before (seed sites, --seeds), with the deeper search; places that failed to load get a longer timeout.
Every other place (blocked on purpose, needs a new reader, no recent agendas) is left exactly as it was: nothing here
gets around a block. No alerts are sent and nothing is crawled for agenda items; this only keeps the towns list
current. Rows already checked by this refresh (refresh_label) are skipped, so a restart carries on where it stopped.

    python3 experiments/light_refresh.py --in DIR --out DIR --state OH --label refresh-2027-01 [--time-limit 2700]
Writes OUT/towns_<st>.json (same shape as the input) and OUT/changes_<st>.json (new, moved, broke, websites found).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

RETRY = {"unreachable", "http_error", "tls_error", "undecodable_response", "discovery_error"}
# --wider (the gap fill): places whose site gave no agendas are tried again at their official .gov address when that
# differs from the site we read. Blocked places are never in here: nothing gets around a block.
ALT = {"no_agendas_found", "website_mismatch", "no_recent_agendas", "agendas_stale_or_undated", "no_agenda_listing_found"}
NO_SITE = {"no_website"}
TRACKED = ["select_board", "planning_board", "zoning_board_of_appeals"]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def save(path: Path, doc) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1) + "\n")
    os.replace(tmp, path)


def host_of(url: str | None) -> str:
    from urllib.parse import urlsplit
    h = (urlsplit(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def gov_sites(row: dict, sites: dict | None) -> list[str]:
    """Official addresses for this place (the public .gov domain list, and seed sites), other than the site already
    read. An entry is a domain or a full https address."""
    if not sites:
        return []
    cur = host_of(row.get("website"))
    out = []
    for d in sites.get(f"{row.get('state', '')}|{row.get('town', '')}", []):
        url = d if d.startswith("https://") else f"https://{d}/"
        h = host_of(url)
        if h and h != cur and not cur.endswith("." + h) and url not in out:
            out.append(url)
    return out


def plan(row: dict, sites: dict | None = None, wider: bool = False, deep: bool = False,
         seeds: dict | None = None) -> str | None:
    """What this refresh does with a row: 'check', 'website', 'retry', 'alt' or None (left as it is)."""
    if row.get("automated"):
        return "check" if row.get("listings") and not deep else None
    code = (row.get("reason_code") or "").lower()
    if code in NO_SITE or (not row.get("website") and not code):
        if deep:   # the first gap fill already searched for a website: only new seed addresses, or .gov again deeper
            return "website" if gov_sites(row, seeds) or gov_sites(row, sites) else None
        return "website"
    if code in RETRY:
        return "retry"
    if deep and code in ALT and row.get("website"):
        return "alt"
    if wider and code in ALT and gov_sites(row, sites):
        return "alt"
    return None


def listings_ok(fetcher, row: dict) -> tuple[bool, str]:
    """One request per listing. A robots refusal counts as broken here too: the place is then discovered again,
    and discovery itself decides what is allowed."""
    from watch351.fetch import FetchError
    for li in row.get("listings") or []:
        url = li.get("url")
        if not url:
            continue
        try:
            resp = fetcher.get(url, max_age=6 * 3600)
        except FetchError as e:
            return False, f"{url}: {str(e)[:80]}"
        if not resp.ok:
            return False, f"{url}: HTTP {resp.status}"
    return True, ""


def restore_read(rows: list, full) -> list:
    """Rows that read cleanly in the full pass but were dropped by an earlier refresh's failed check come back as
    they were in the full pass, marked check_failed, so this refresh checks them again instead of losing them."""
    if not full:
        return rows
    good = {r["town"]: r for r in (full.get("towns", []) if isinstance(full, dict) else full) if r.get("automated")}
    out = []
    for r in rows:
        g = good.get(r["town"])
        if g and not r.get("automated") and r.get("refresh_label"):
            out.append({**g, "check_failed": f"dropped by {r['refresh_label']}: {r.get('reason_code')}",
                        "check_failed_reason_code": r.get("reason_code")})
        else:
            out.append(r)
    return out


def try_gov(row: dict, *, fetcher, state: str, discover, sites: dict | None) -> dict | None:
    """Discover the place at each of its official .gov addresses; the first that reads cleanly, else None."""
    for site in gov_sites(row, sites):
        new = discover(fetcher, {**row, "website": site, "listings": []}, state, TRACKED)
        new.pop("_posted_rows", None)
        if new.get("automated"):
            return {**new, "website_source": "dotgov"}
    return None


def refresh_row(row: dict, *, fetcher, state: str, state_name: str, wd: dict, discover, resolve, label: str,
                sites: dict | None = None, wider: bool = False, deep: bool = False,
                seeds: dict | None = None) -> tuple[dict, dict | None]:
    """(new row, change or None)."""
    what = plan(row, sites, wider, deep, seeds)
    if deep and seeds:   # seed addresses first, then the .gov list
        merged = dict(sites or {})
        k = f"{row.get('state', '')}|{row.get('town', '')}"
        merged[k] = list(seeds.get(k, [])) + list((sites or {}).get(k, []))
        sites = merged
    base = {"town": row["town"], "state": state}
    if what == "check":
        ok, why = listings_ok(fetcher, row)
        if ok:
            return {**row, "refresh_label": label}, None
        new = discover(fetcher, {**row, "listings": []}, state, TRACKED)
        new.pop("_posted_rows", None)
        if new.get("automated"):
            old = sorted(li.get("url", "") for li in row.get("listings") or [])
            cur = sorted(li.get("url", "") for li in new.get("listings") or [])
            kind = "unchanged" if old == cur else "moved"
            change = None if kind == "unchanged" else {**base, "change": "moved", "was": why}
            return {**new, "refresh_label": label}, change
        # Keep the last good row: one failed check (often a passing bot check or a slow robots.txt) must not
        # drop a place that read cleanly before. The failure is recorded on the row and in the changes file.
        kept = {**row, "refresh_label": label, "check_failed": why[:200],
                "check_failed_reason_code": new.get("reason_code")}
        return kept, {**base, "change": "broke", "was": why, "reason_code": new.get("reason_code")}
    if what == "website":
        gov = try_gov(row, fetcher=fetcher, state=state, discover=discover, sites=sites)
        if gov:
            return {**gov, "refresh_label": label}, {**base, "change": "new", "website": gov["website"],
                                                     "was": row.get("reason_code")}
        if deep:
            return {**row, "refresh_label": label}, None
        found = resolve(fetcher, {k: v for k, v in row.items() if k != "no_website_note"}, state_name, wd)
        if not found.get("website"):
            return {**row, "refresh_label": label}, None
        new = discover(fetcher, found, state, TRACKED)
        new.pop("_posted_rows", None)
        change = {**base, "change": "new" if new.get("automated") else "website_found",
                  "website": found["website"], "reason_code": new.get("reason_code")}
        return {**new, "refresh_label": label}, change
    if what == "retry":
        new = discover(fetcher, row, state, TRACKED)
        new.pop("_posted_rows", None)
        if new.get("automated"):
            return {**new, "refresh_label": label}, {**base, "change": "new", "was": row.get("reason_code")}
        gov = try_gov(row, fetcher=fetcher, state=state, discover=discover, sites=sites) if wider else None
        if gov:
            return {**gov, "refresh_label": label}, {**base, "change": "new", "website": gov["website"],
                                                     "was": row.get("reason_code")}
        return {**new, "refresh_label": label}, None
    if what == "alt":
        if deep:   # the same site again, searched deeper
            new = discover(fetcher, {**row, "listings": []}, state, TRACKED)
            new.pop("_posted_rows", None)
            if new.get("automated"):
                return {**new, "refresh_label": label}, {**base, "change": "new", "was": row.get("reason_code"),
                                                         "found_by": "deeper search"}
        gov = try_gov(row, fetcher=fetcher, state=state, discover=discover, sites=sites)
        if gov:
            return {**gov, "refresh_label": label}, {**base, "change": "new", "website": gov["website"],
                                                     "was": row.get("reason_code")}
        return {**row, "refresh_label": label}, None
    return row, None


def run(args, *, fetcher=None, discover=None, resolve=None, wd=None) -> dict:
    st = args.state.upper()
    src = Path(getattr(args, "in")) / f"towns_{st.lower()}.json"
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"towns_{st.lower()}.json"
    ch_path = out_dir / f"changes_{st.lower()}.json"
    doc = load(out) or load(src)
    if not doc:
        sys.exit(f"no towns file for {st}: {src}")
    rows = doc.get("towns", []) if isinstance(doc, dict) else doc
    restore = getattr(args, "restore_from", None)
    if restore and not load(out):
        rows[:] = restore_read(rows, load(Path(restore) / f"towns_{st.lower()}.json"))
    changes = (load(ch_path) or {}).get("changes", [])
    deep = bool(getattr(args, "deep", False))
    if fetcher is None:
        from watch351.fetch import PoliteFetcher
        fetcher = PoliteFetcher(timeout=(20, 90)) if deep else PoliteFetcher()
    if discover is None:
        from watch351.discover_sites import discover_place as discover
        if deep:
            from functools import partial
            discover = partial(discover, deep=True)
    import state_wave as sw
    if resolve is None:
        resolve = sw.resolve_row
    state_name = sw.state_names().get(st, st)
    sites = load(Path(args.sites)) if getattr(args, "sites", None) else None
    wider = bool(getattr(args, "wider", False))
    seeds = load(Path(args.seeds)) if getattr(args, "seeds", None) else None
    todo = [i for i, r in enumerate(rows) if r.get("refresh_label") != args.label and plan(r, sites, wider, deep, seeds)]
    if wd is None:
        wd = {}
        if not deep and any(plan(rows[i], sites, wider) == "website" and not gov_sites(rows[i], sites) for i in todo):
            wd.update(sw.wikidata_sites(fetcher, "county"))
            wd.update(sw.wikidata_sites(fetcher, "place"))

    def write() -> None:
        if isinstance(doc, dict):
            doc["towns"] = rows
            doc["refreshed"] = now_iso()
            doc["refresh_label"] = args.label
            save(out, doc)
        else:
            save(out, rows)
        save(ch_path, {"state": st, "label": args.label, "generated": now_iso(), "changes": changes})

    def one(i):
        try:
            return i, *refresh_row(rows[i], fetcher=fetcher, state=st, state_name=state_name, wd=wd,
                                   discover=discover, resolve=resolve, label=args.label, sites=sites, wider=wider,
                                   deep=deep, seeds=seeds)
        except Exception as e:  # noqa: BLE001 - one site must not stop the state
            logging.exception("refresh crashed for %s", rows[i].get("town"))
            return i, {**rows[i], "refresh_label": args.label, "refresh_error": f"{type(e).__name__}: {str(e)[:120]}"}, None

    t0 = time.monotonic()
    deadline = t0 + args.time_limit if args.time_limit else None
    pool = ThreadPoolExecutor(max_workers=args.workers)
    futures = [pool.submit(one, i) for i in todo]
    done = 0
    try:
        for f in as_completed(futures, timeout=(deadline - time.monotonic()) if deadline else None):
            i, row, change = f.result()
            rows[i] = row
            if change:
                changes.append({**change, "at": now_iso()})
            done += 1
            if done % 10 == 0:
                write()
    except FuturesTimeout:
        write()
        print(f"{st}: time limit reached; {done} of {len(todo)} checked, the rest wait for the next start", flush=True)
        sys.stdout.flush()
        os._exit(0)
    pool.shutdown()
    write()
    summary = {k: sum(1 for c in changes if c["change"] == k) for k in ("new", "moved", "broke", "website_found")}
    print(f"{st}: {len(todo)} checked; {summary}")
    return summary


def report(out_dir: Path, label: str) -> dict:
    """Counts across every state's changes file: what the refresh found."""
    rep = {"label": label, "generated": now_iso(), "states": {}}
    for p in sorted(out_dir.glob("changes_*.json")):
        d = load(p) or {}
        cs = d.get("changes", [])
        rep["states"][d.get("state") or p.stem.split("_")[1].upper()] = {
            k: sum(1 for c in cs if c["change"] == k) for k in ("new", "moved", "broke", "website_found")}
    rep["totals"] = {k: sum(s[k] for s in rep["states"].values()) for k in ("new", "moved", "broke", "website_found")}
    save(out_dir / "report.json", rep)
    return rep


def main(argv=None) -> int:
    logging.basicConfig(level=logging.WARNING)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("state")
    r.add_argument("--in", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--state", required=True)
    r.add_argument("--label", required=True)
    r.add_argument("--workers", type=int, default=8)
    r.add_argument("--time-limit", type=int, default=0)
    r.add_argument("--sites", help="JSON {\"ST|town\": [domain, ...]} from the public .gov domain list")
    r.add_argument("--wider", action="store_true", help="gap fill: also try .gov addresses for places with no agendas")
    r.add_argument("--deep", action="store_true", help="second gap fill: deeper search, seed sites, longer timeout")
    r.add_argument("--seeds", help="JSON {\"ST|town\": [domain or https address, ...]}: official sites not in the .gov list")
    r.add_argument("--restore-from", dest="restore_from",
                   help="full pass towns dir: restore places an earlier refresh dropped after one failed check")
    q = sub.add_parser("report")
    q.add_argument("--out", required=True)
    q.add_argument("--label", required=True)
    a = p.parse_args(argv)
    if a.cmd == "state":
        run(a)
    else:
        print(json.dumps(report(Path(a.out), a.label)["totals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

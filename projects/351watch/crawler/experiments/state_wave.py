#!/usr/bin/env python3
"""AgendaPing expansion, batches 2 to 4 (2026-12): every state after the first six, in the order of what is at
stake (research_notes/Expansion/where_it_pays_2026.md, total score).

    batch 2: VA TX IL NY WI UT CA MD NJ FL          (scores 35 to 28)
    batch 3: MA MN AZ IA KY NV NM OR WA CO SC       (27 to 24)
    batch 4: CT KS LA AR MO OK TN MS NE RI DE ME VT AL NH WV DC ID MT ND WY SD HI AK   (23 to 13)

Everything is a test run, as in batch 1: towns files live in data/test/batch<N>/ (gated) and nothing writes
data/towns_*.json, data/hits_current.json, data/state/ or data/sources/. No alerts or email are sent.

    cd projects/351watch/crawler
    python3 experiments/state_wave.py targets --batch 2 [--sub-est sub-est2024.csv]
    python3 experiments/state_wave.py resolve --batch 2 --state TX     # websites for rows without one
    python3 experiments/state_wave.py discover --batch 2 --state TX
    python3 experiments/state_wave.py crawl --batch 2
    python3 experiments/state_wave.py report --batch 2

Places, per state (watch351/state_profiles.py says which kind each state reads)
- Counties (boroughs in Alaska, parishes in Louisiana): every county with a government. Websites come from the
  October county census (Wikidata-sourced) for its 26 states; the rest are resolved at run time.
- Cities and towns at or above the state's population floor (50,000 by default; 15,000 in New Jersey; 5,000
  New England towns where counties have no land-use role), from the Census Bureau's Vintage 2024 sub-county
  population estimates (sub-est2024.csv, active governments only).
- States with a towns file already (VA, MD, NY live; CT, VT gated tests; MA, RI live and complete): their rows
  are copied as they are, the counties and towns not read yet are discovered again, and missing places added.
  Massachusetts and Rhode Island are complete already and only counted.

Websites, for rows that have none (`resolve`): first Wikidata's official website (P856) by Census FIPS code
(P882 for counties, P774 for places), then a short list of the usual government domain patterns, each kept only
if its homepage names the place and the state. All requests go through watch351.fetch.PoliteFetcher.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import batch1_wave as b1  # noqa: E402
from watch351 import state_profiles as sp  # noqa: E402

DATA = b1.DATA
REF = DATA / "reference"
ALL3 = b1.ALL3
BATCHES = {
    2: ("VA", "TX", "IL", "NY", "WI", "UT", "CA", "MD", "NJ", "FL"),
    3: ("MA", "MN", "AZ", "IA", "KY", "NV", "NM", "OR", "WA", "CO", "SC"),
    4: ("CT", "KS", "LA", "AR", "MO", "OK", "TN", "MS", "NE", "RI", "DE", "ME", "VT", "AL", "NH", "WV", "DC",
        "ID", "MT", "ND", "WY", "SD", "HI", "AK"),
    5: ("OH", "MI", "PA", "GA", "NC", "IN"),   # batch 1 states again: cities and townships only
}
# Batches that add cities and townships only, at this population floor, to states whose counties an earlier
# batch read. Rows already in the daily towns file or the earlier batch's towns file are left out.
PLACES_ONLY = {5: int(os.environ.get("PLACES_FLOOR", "10000"))}
PLACES_ONLY_AFTER = {5: 1}         # the batch whose towns files are checked for rows already listed
DAILY_FILES = {"OH": "towns_oh.json", "MI": "towns_mi.json"}
EXISTING = {"VA": "towns_va.json", "MD": "towns_md.json", "NY": "towns_ny.json", "CT": "towns_ct.json",
            "VT": "towns_vt.json", "MA": "towns_ma_all.json", "RI": "towns_ri.json"}
COMPLETE = {"MA", "RI"}            # every city and town listed and read already; counted, not rediscovered
ATTRIBUTE_TOWNSHIPS = {"NJ", "NY", "WI", "MN", "IL", "KS", "MO", "ND", "SD", "NE"}   # county bodies naming townships
SUB_EST_URL = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv"
WIKIDATA = "https://query.wikidata.org/sparql"
NO_GOVERNMENT = {("HI", "Kalawao County"), ("NY", "Bronx County"), ("NY", "Kings County"), ("NY", "New York County"),
                 ("NY", "Queens County"), ("NY", "Richmond County")}   # no county government
NO_GOVERNMENT_KINDS = {"gore", "unincorporated town", "grant", "location"}   # Vermont's unorganized places
GATE_NOTE = ("Test state (AgendaPing expansion, 2026-12): not part of the production daily run or the site. Crawled "
             "only by `python3 experiments/state_wave.py crawl`, with --data-dir and --output-dir data/test/batch<N>.")


def test_dir(batch: int) -> Path:
    return DATA / "test" / f"batch{batch}"


def batch_of(st: str) -> int:
    for n, sts in BATCHES.items():
        if st in sts:
            return n
    raise KeyError(st)


# ------------------------------------------------------------------------------------ reference lists
def state_fips() -> dict[str, str]:
    with open(REF / "us_states.csv", newline="") as f:
        return {r["postal"]: r["fips"] for r in csv.DictReader(f)}


def state_names() -> dict[str, str]:
    with open(REF / "us_states.csv", newline="") as f:
        return {r["postal"]: r["name"] for r in csv.DictReader(f)}


def fips_counties(st: str) -> list[dict]:
    """Every county-equivalent in the 2020 Census list for the state, as {name, fips}."""
    code = state_fips()[st]
    with open(REF / "us_counties_2020.csv", newline="") as f:
        rows = [{"name": r["name"], "fips": r["statefp"] + r["countyfp"]} for r in csv.DictReader(f)
                if r["statefp"] == code]
    if st == "AK":   # census areas have no government
        rows = [r for r in rows if re.search(r"Borough|Municipality", r["name"])]
    return [r for r in rows if (st, r["name"]) not in NO_GOVERNMENT]


# Census descriptors are lower case ("Salt Lake City city", "Nashville-Davidson metropolitan government
# (balance)"); a capitalized City or Town is part of the name.
PLACE_SUFFIX = re.compile(r"\s+(?:city and borough|city|town|village|borough|township|municipality|CDP|plantation|"
                          r"charter township|unified government|consolidated government|metropolitan government|"
                          r"metro government|urban county|corporation)(?:\s+\(balance\))?$")


def clean_place(name: str) -> tuple[str, str]:
    """('Salt Lake City city') -> ('Salt Lake City', 'city'); ('Princeton municipality') -> ('Princeton', 'municipality')."""
    m = PLACE_SUFFIX.search(name)
    if not m:
        return name.strip(), "city"
    word = m.group(0).strip().split(" (")[0]
    kind = word if word in ("city", "town", "village", "borough", "township", "municipality") else "city"
    return name[:m.start()].strip(), kind


def sub_est_places(st: str, path: Path, floor: int, new_england: bool) -> list[dict]:
    """Incorporated places (SUMLEV 162) and, where towns are minor civil divisions (New England, New Jersey,
    Pennsylvania, New York, the Midwest), county subdivisions (SUMLEV 061) with an active government at or
    above the population floor. Deduplicated by name."""
    code = state_fips()[st]
    out: dict[str, dict] = {}
    with open(path, newline="", encoding="latin-1") as f:
        for r in csv.DictReader(f):
            if r["STATE"] != code or r.get("FUNCSTAT") not in ("A", "B", "C"):
                continue
            if r["SUMLEV"] not in ("162", "061"):
                continue
            if r["SUMLEV"] == "061" and not (new_england or st in ("NJ", "NY", "PA", "MI", "WI", "MN", "OH")):
                continue
            try:
                pop = int(r["POPESTIMATE2024"])
            except (KeyError, ValueError):
                continue
            if pop < floor:
                continue
            base, kind = clean_place(r["NAME"])
            key = base.lower()
            fips = r["STATE"] + (r["PLACE"] if r["SUMLEV"] == "162" else r["COUSUB"])
            prev = out.get(key)
            if prev is None or (prev["sumlev"] == "061" and r["SUMLEV"] == "162") or pop > prev["pop"]:
                out[key] = {"name": base, "kind": kind, "pop": pop, "fips": fips, "sumlev": r["SUMLEV"],
                            "county_fips": r["STATE"] + r["COUNTY"]}
    return sorted(out.values(), key=lambda x: -x["pop"])


# ------------------------------------------------------------------------------------ targets
def county_row(st: str, c: dict, census_row: dict | None) -> dict:
    name = c["name"]
    county = re.sub(r"\s+(County|Parish|Borough|City and Borough|Municipality)$", "", name)
    row = {"town": name, "state": st, "county": county, "kind": "county", "fips": c["fips"],
           "website": None, "selection_group": "county", "selection_source": b1.PAYS,
           "selection_reason": f"batch {batch_of(st)} statewide county list; county boards first"}
    if census_row:
        row["website"] = census_row["final_url"] or census_row["url_probed"] or None
        row["website_source"] = b1.CENSUS_SOURCE
        row["census_oct_2026"] = {"bucket": census_row["coverage_bucket"],
                                  "platform_or_block": census_row["platform_or_block_reason"][:60],
                                  "vendors": census_row["agenda_vendors_seen"][:160]}
        lg = b1.legistar_client(census_row)
        if lg:
            row["legistar_client"] = lg
    if st in ATTRIBUTE_TOWNSHIPS:
        row["attribute_townships"] = True
    return row


def place_row(st: str, p: dict, batch: int | None = None, floor: int | None = None) -> dict:
    batch = batch or batch_of(st)
    floor = sp.PROFILES[st].city_min if floor is None else floor
    return {"town": p["name"], "state": st, "kind": p["kind"], "fips": p["fips"], "pop_2024_est": p["pop"],
            "website": None, "selection_group": "city", "selection_source": "Census Vintage 2024 sub-county estimates",
            "selection_reason": f"batch {batch}: population at or above {floor:,}"}


def build_places_only(st: str, listed: list[dict], places: list[dict] | None, batch: int, floor: int
                      ) -> tuple[list[dict], list[str]]:
    """Cities and townships not already listed for the state. Listed rows (counties and places an earlier
    batch or the daily file holds) are only used to skip duplicates; they are not copied or rediscovered."""
    seen = {norm(r["town"]) for r in listed or []}
    rows, todo = [], []
    for p in places or []:
        k = norm(p["name"])
        if k in seen:
            continue
        rows.append(place_row(st, p, batch, floor))
        todo.append(p["name"])
        seen.add(k)
    return rows, todo


def listed_rows(st: str, batch: int) -> list[dict]:
    out = []
    for path in (DATA / DAILY_FILES[st] if st in DAILY_FILES else None,
                 test_dir(PLACES_ONLY_AFTER[batch]) / f"towns_{st.lower()}.json",
                 test_dir(PLACES_ONLY_AFTER[batch]) / f"targets_{st.lower()}.json"):
        if path and path.exists():
            d = b1.load(path) or {}
            out.extend(d.get("towns") or d.get("rows") or [])
    return out


def norm(name: str) -> str:
    n = PLACE_SUFFIX.sub("", name.strip())
    n = re.sub(r"^(?:city|town|village|township|borough)\s+of\s+", "", n.lower())
    n = re.sub(r"\s+(?:county|parish|borough|city|town|village|township)$", "", n) if not n.endswith(" county") else n
    return re.sub(r"[^a-z0-9]", "", n)


def build_state(st: str, census: list[dict], existing: list[dict] | None, places: list[dict] | None
                ) -> tuple[list[dict], list[str]]:
    """Target rows and the names to discover for one state."""
    prof = sp.PROFILES[st]
    by_name = {r["jurisdiction"]: r for r in census}
    rows, todo, seen = [], [], set()
    complete = st in COMPLETE
    for old in existing or []:
        row = dict(old)
        rows.append(row)
        seen.add(norm(row["town"]))
        if complete or row.get("automated") or row.get("kind") in NO_GOVERNMENT_KINDS:
            continue
        c = by_name.get(row["town"])
        if c and not row.get("website"):
            row["website"] = c["final_url"] or c["url_probed"] or None
            row["website_source"] = b1.CENSUS_SOURCE
        todo.append(row["town"])
    if complete:
        return rows, todo
    if prof.counties:
        for c in fips_counties(st):
            if norm(c["name"]) in seen:
                continue
            rows.append(county_row(st, c, by_name.get(c["name"])))
            todo.append(c["name"])
            seen.add(norm(c["name"]))
    for p in places or []:
        if norm(p["name"]) in seen:
            continue
        rows.append(place_row(st, p))
        todo.append(p["name"])
        seen.add(norm(p["name"]))
    return rows, todo


def sub_est_path(arg: str | None) -> Path | None:
    for cand in (arg, os.environ.get("SUB_EST_CSV"), str(REF / "sub-est2024.csv")):
        if cand and Path(cand).exists():
            return Path(cand)
    return None


def cmd_targets(args) -> None:
    sub = sub_est_path(args.sub_est)
    if not sub:
        print(f"no sub-est2024.csv (pass --sub-est or set SUB_EST_CSV; source {SUB_EST_URL}): counties only")
    for st in states_of(args):
        prof = sp.PROFILES[st]
        if args.batch in PLACES_ONLY:
            floor = PLACES_ONLY[args.batch]
            places = sub_est_places(st, sub, floor, False) if sub else None
            rows, todo = build_places_only(st, listed_rows(st, args.batch), places, args.batch, floor)
            b1.save(test_dir(args.batch) / f"targets_{st.lower()}.json",
                    {"state": st, "generated": b1.now_iso(), "to_discover": todo, "rows": rows})
            print(f"{st}: {len(rows)} new cities and townships at or above {floor:,}")
            continue
        existing = None
        if st in EXISTING and (DATA / EXISTING[st]).exists():
            existing = (b1.load(DATA / EXISTING[st]) or {}).get("towns")
        census = b1.census_counties(st) if b1.CENSUS_CSV.exists() else []
        new_england = not prof.counties
        places = (sub_est_places(st, sub, prof.city_min, new_england) if sub and st not in COMPLETE else None)
        rows, todo = build_state(st, census, existing, places)
        b1.save(test_dir(args.batch) / f"targets_{st.lower()}.json",
                {"state": st, "generated": b1.now_iso(), "to_discover": todo, "rows": rows})
        print(f"{st}: {len(rows)} rows ({dict(Counter(r.get('kind') for r in rows))}), {len(todo)} to discover")


# ------------------------------------------------------------------------------------ resolve websites
def slug(name: str) -> str:
    n = name.lower().replace("saint ", "st ").replace("st. ", "st ")
    return re.sub(r"[^a-z0-9]", "", n)


def guesses(row: dict) -> list[str]:
    st = row["state"].lower()
    if row.get("kind") == "county":
        base = slug(row.get("county") or row["town"])
        word = "parish" if row["state"] == "LA" else ("borough" if row["state"] == "AK" else "county")
        hosts = [f"{base}{word}{st}.gov", f"{base}{word}.gov", f"www.{base}{word}.org", f"www.co.{base}.{st}.us",
                 f"www.{base}{word}{st}.org", f"www.{base}{word}.us", f"www.{base}co{st}.gov", f"www.{base}{word}.com"]
    else:
        base = slug(row["town"])
        hosts = [f"www.{base}{st}.gov", f"www.cityof{base}.org", f"www.{base}.gov", f"www.townof{base}.org",
                 f"www.cityof{base}.com", f"www.{base}{st}.org", f"www.ci.{base}.{st}.us", f"www.{base}.org",
                 f"www.townof{base}{st}.gov", f"www.{base}{st}.us"]
    return ["https://" + h.removeprefix("https://") + "/" for h in hosts]


def names_place(text: str, row: dict, state_name: str) -> bool:
    """The homepage names the place (its county word too, for a county) and the state."""
    t = re.sub(r"\s+", " ", text)
    place = row["town"] if row.get("kind") == "county" else row["town"]
    if not re.search(re.escape(place).replace(r"\ ", r"\s+"), t, re.I):
        return False
    return bool(re.search(re.escape(state_name), t, re.I) or re.search(rf"\b{row['state']}\b", t))


def wikidata_sites(fetcher, kind: str) -> dict[str, str]:
    """FIPS code -> official website, from Wikidata. kind 'county' uses P882, 'place' P774."""
    prop = "P882" if kind == "county" else "P774"
    q = f"SELECT ?f ?site WHERE {{ ?x wdt:{prop} ?f; wdt:P856 ?site. }}"
    try:
        resp = fetcher.get(WIKIDATA, params={"query": q, "format": "json"}, max_age=7 * 86400)
        data = json.loads(resp.text) if resp.ok else {}
    except Exception as e:  # noqa: BLE001 - fall back to domain patterns
        logging.warning("wikidata %s lookup failed: %s", kind, e)
        return {}
    out: dict[str, str] = {}
    for b in data.get("results", {}).get("bindings", []):
        f = re.sub(r"\D", "", b["f"]["value"])
        out.setdefault(f, b["site"]["value"])
    return out


def resolve_row(fetcher, row: dict, state_name: str, wd: dict[str, str]) -> dict:
    from watch351.fetch import FetchError
    if row.get("website"):
        return row
    site = wd.get(row.get("fips") or "")
    if site:
        return {**row, "website": site, "website_source": "Wikidata official website (P856), by Census FIPS code"}
    tried = []
    for url in guesses(row):
        try:
            resp = fetcher.get(url, max_age=7 * 86400)
        except FetchError as e:
            tried.append(f"{url}: {str(e)[:40]}")
            continue
        if resp.ok and names_place(resp.text[:200_000], row, state_name):
            return {**row, "website": resp.final_url or url,
                    "website_source": "usual government domain, checked: the homepage names the place and state"}
        tried.append(f"{url}: HTTP {resp.status}" if not resp.ok else f"{url}: does not name the place")
    return {**row, "no_website_note": f"no official website found (Wikidata and {len(tried)} usual domains)"}


def cmd_resolve(args) -> None:
    from watch351.fetch import PoliteFetcher
    st = args.state.upper()
    path = test_dir(args.batch) / f"targets_{st.lower()}.json"
    tgt = b1.load(path)
    if not tgt:
        sys.exit(f"run `targets` first: {path} is missing")
    t0 = time.monotonic()
    fetcher = PoliteFetcher()
    # Rows already tried (no_website_note) are not tried again, so a restart picks up where the last run stopped.
    want = [r for r in tgt["rows"] if r["town"] in set(tgt["to_discover"]) and not r.get("website")
            and not r.get("no_website_note")]
    if not want:
        print(f"{st}: every row to discover has a website or was already tried")
        return
    wd = {}
    if any(r.get("kind") == "county" for r in want):
        wd.update(wikidata_sites(fetcher, "county"))
    if any(r.get("kind") != "county" for r in want):
        wd.update(wikidata_sites(fetcher, "place"))
    name = state_names()[st]
    done: dict[str, dict] = {}

    def save() -> None:
        tgt["rows"] = [done.get(r["town"], r) for r in tgt["rows"]]
        b1.save(path, tgt)

    # Saved as rows finish (every 10, and at the end), so a time limit or a killed run keeps what was found: a
    # 30-minute limit once threw away every California website (2026-12-12). With --time-limit the file is saved
    # and the process exits at once (worker threads can't be stopped); discover then runs on what was found.
    deadline = t0 + args.time_limit if args.time_limit else None
    pool = ThreadPoolExecutor(max_workers=args.workers)
    futures = [pool.submit(resolve_row, fetcher, r, name, wd) for r in want]
    try:
        for f in as_completed(futures, timeout=(deadline - time.monotonic()) if deadline else None):
            r = f.result()
            done[r["town"]] = r
            if len(done) % 10 == 0:
                save()
    except FuturesTimeout:
        save()
        found = sum(1 for r in done.values() if r.get("website"))
        print(f"{st}: time limit of {args.time_limit}s reached; websites for {found} of {len(done)} rows tried, "
              f"{len(want) - len(done)} left for the next run", flush=True)
        sys.stdout.flush()
        os._exit(0)
    pool.shutdown()
    save()
    found = sum(1 for r in done.values() if r.get("website"))
    print(f"{st}: websites for {found} of {len(want)} rows without one")


# ------------------------------------------------------------------------------------ discover, crawl, report
def towns_doc(st: str, batch: int, rows: list[dict]) -> dict:
    prof = sp.PROFILES[st]
    mapping = {"select_board": prof.county_labels[0] if prof.counties else prof.city_labels[0],
               "planning_board": prof.county_labels[1] if prof.counties else prof.city_labels[1],
               "zoning_board_of_appeals": prof.county_labels[2] if prof.counties else prof.city_labels[2]}
    return {"_about": f"AgendaPing expansion batch {batch}, {st} (2026-12, gated test file). Built by "
                      "`python3 experiments/state_wave.py discover`." + (f" {prof.note}." if prof.note else ""),
            "generated": b1.now_iso(), "state": st, "gated": True, "gate_note": GATE_NOTE,
            "boards_tracked": ALL3, "board_key_mapping": {v: k for k, v in mapping.items()},
            "evidence_rule": "a board is automated only if its listing shows >=1 agenda/packet/notice dated within "
                             "[today-120d, today+120d] and the first such document is fetchable under robots.txt",
            "count": len(rows), "automated": sum(1 for r in rows if r.get("automated")), "towns": rows}


def cmd_discover(args) -> None:
    from watch351.discover_sites import discover_place
    from watch351.fetch import PoliteFetcher
    st = args.state.upper()
    d = test_dir(args.batch)
    tgt = b1.load(d / f"targets_{st.lower()}.json")
    if not tgt:
        sys.exit(f"run `targets` first for {st}")
    towns_file = d / f"towns_{st.lower()}.json"
    prev = {t["town"]: t for t in (b1.load(towns_file) or {}).get("towns", [])}
    tmap = {r["town"]: r for r in tgt["rows"]}

    def found_since(n: str) -> bool:  # checked before without a website, and `resolve` has found one since
        return n in prev and not prev[n].get("website") and bool(tmap.get(n, {}).get("website"))

    rows = {r["town"]: (r if found_since(r["town"]) else prev.get(r["town"], r)) for r in tgt["rows"]}
    todo = [rows[n] for n in tgt["to_discover"]
            if args.redo or n not in prev or "status" not in prev[n] or found_since(n)]
    fetcher = PoliteFetcher()
    t0 = time.monotonic()

    def one(t):
        try:
            return discover_place(fetcher, t, st, list(ALL3))
        except Exception as e:  # noqa: BLE001 - one site must not stop the batch
            logging.exception("discovery crashed for %s", t["town"])
            return {**t, "status": "not_automated", "reason_code": "discovery_error", "automated": False,
                    "reason": f"{type(e).__name__}: {str(e)[:160]}", "listings": []}

    order = [r["town"] for r in tgt["rows"]]
    b1.save(towns_file, towns_doc(st, args.batch, [rows[n] for n in order]))
    # Results are saved as each place finishes (not in submission order), so one slow or hung site can't hold back
    # the rest. With --time-limit, places still unfinished at the deadline stay unchecked: the file is saved and
    # the process exits at once (worker threads can't be stopped), so the batch moves on to the next state.
    deadline = t0 + args.time_limit if args.time_limit else None
    done = 0
    pool = ThreadPoolExecutor(max_workers=args.workers)
    futures = [pool.submit(one, t) for t in todo]
    try:
        for f in as_completed(futures, timeout=(deadline - time.monotonic()) if deadline else None):
            r = f.result()
            r.pop("_posted_rows", None)
            rows[r["town"]] = r
            done += 1
            b1.save(towns_file, towns_doc(st, args.batch, [rows[n] for n in order]))
    except FuturesTimeout:
        print(f"{st}: time limit of {args.time_limit}s reached; {done} of {len(todo)} discovered, "
              f"{len(todo) - done} left unchecked; fetcher {fetcher.stats}", flush=True)
        sys.stdout.flush()
        os._exit(0)
    pool.shutdown()
    print(f"{st}: {len(todo)} discovered in {time.monotonic() - t0:.0f}s; fetcher {fetcher.stats}")


def cmd_crawl(args) -> None:
    d = test_dir(args.batch)
    have = [s for s in states_of(args) if (d / f"towns_{s.lower()}.json").exists()]
    if not have:
        sys.exit("no batch towns files yet: run `discover` first")
    cmd = [sys.executable, "-m", "watch351.daily", "--states", ",".join(have), "--data-dir", str(d),
           "--output-dir", str(d), "--hits-name", f"hits_batch{args.batch}.json", "--workers", str(args.workers),
           "--request-log", str(d / f"requests_{args.label}.tsv")]
    print(" ".join(cmd))
    print(f"exit {subprocess.run(cmd, cwd=b1.CRAWLER).returncode}")


def cmd_report(args) -> None:
    d = test_dir(args.batch)
    rep = {}
    for st in BATCHES[args.batch]:
        towns = (b1.load(d / f"towns_{st.lower()}.json") or {}).get("towns")
        rows = towns or (b1.load(d / f"targets_{st.lower()}.json") or {}).get("rows") or []
        census = b1.census_counties(st) if b1.CENSUS_CSV.exists() else []
        r = rep[st] = b1.state_report(st, rows, census)
        r["cities_and_towns"] = sum(1 for x in rows if x.get("kind") not in ("county",))
        r["no_website"] = sum(1 for x in rows if not x.get("website") and not x.get("automated"))
        print(f"{st}: {r['read']} of {r['places']} places read ({r['counties_read']} of {r['counties']} counties); "
              f"not read: {r['not_read']}")
    b1.save(d / "report.json", {"generated": b1.now_iso(), "batch": args.batch, "states": rep})


def states_of(args) -> list[str]:
    if getattr(args, "states", None):
        return [s.strip().upper() for s in args.states.split(",")]
    if getattr(args, "state", None):
        return [args.state.upper()]
    return list(BATCHES[args.batch])


def main(argv=None) -> int:
    logging.basicConfig(level=logging.WARNING)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("targets", "resolve", "discover", "crawl", "report"):
        s = sub.add_parser(name)
        s.add_argument("--batch", type=int, required=True, choices=sorted(BATCHES))
        if name in ("resolve", "discover"):
            s.add_argument("--state", required=True)
            s.add_argument("--workers", type=int, default=8)
        if name == "discover":
            s.add_argument("--redo", action="store_true")
        if name in ("resolve", "discover"):
            s.add_argument("--time-limit", type=int, default=0, help="seconds; unfinished rows are left for later")
        if name in ("targets", "crawl"):
            s.add_argument("--states")
        if name == "targets":
            s.add_argument("--sub-est")
        if name == "crawl":
            s.add_argument("--label", default="run1")
            s.add_argument("--workers", type=int, default=8)
    args = p.parse_args(argv)
    {"targets": cmd_targets, "resolve": cmd_resolve, "discover": cmd_discover, "crawl": cmd_crawl,
     "report": cmd_report}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

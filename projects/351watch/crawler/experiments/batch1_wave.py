#!/usr/bin/env python3
"""Agenda Ahead expansion, batch 1 (2026-12): finish Ohio and Michigan, add Pennsylvania, Georgia,
North Carolina and Indiana, county governments first.

Everything here is a test run. Nothing writes data/towns_*.json, data/hits_current.json, data/state/ or
data/sources/: the batch's towns files live in data/test/batch1/ (gated), so the production daily run and
the live site never see them until they are promoted by hand.

    cd projects/351watch/crawler
    python3 experiments/batch1_wave.py targets                    # data/test/batch1/targets_<st>.json
    python3 experiments/batch1_wave.py discover --state PA        # -> data/test/batch1/towns_pa.json (gated)
    python3 experiments/batch1_wave.py discover --state OH --places "Butler County,Clark County"
    python3 experiments/batch1_wave.py crawl --label run1         # daily --states <batch> --data-dir data/test/batch1
    python3 experiments/batch1_wave.py report                     # places read / not read, by state and reason

Targets
- Counties come from the October county census (research_notes/Meeting monitor national expansion/
  coverage_county_census.csv, Wikidata-sourced websites): all of each state's counties.
- Ohio already has every county and 130 townships in data/towns_oh.json; Michigan has 24 counties, 279
  townships and 5 cities in data/towns_mi.json. Their rows are copied as they are; Michigan gains the
  counties it lacks, and the Ohio and Michigan counties that are not read yet are discovered again with the
  county-board reading below.
- A Legistar client named by the census (DeKalb and Fulton GA; Ashe, Gaston and Wake NC) goes on the row.

County-board reading
- Board names per state are in watch351/discover_sites.py (BOARD_RX, BOARD_NAME, STATE_SLUG_HINTS,
  STATE_BOARD_LABELS): Pennsylvania county commissioners or council, county planning commission, zoning
  hearing board; Georgia board of commissioners, planning commission or planning and zoning, zoning board of
  appeals; North Carolina board of commissioners, planning board, board of adjustment; Indiana board of
  commissioners, plan commission or area plan commission, board of zoning appeals.
- In Ohio, Michigan, Pennsylvania and Indiana the county planning body reviews township zoning changes
  (ORC 519.12, MCL 125.3307, MPC 609, IC 36-7-4), so county rows there carry "attribute_townships": true and
  their hits are filed under the township each agenda item names (watch351/attribution.py).

Closed vendors (Granicus ViewPublisher, iQM2, PrimeGov, Diligent / iCompass, BoardDocs, Destiny) are
recorded as vendor_blocked and never crawled; BoardDocs answers 403 to the crawler and is not worked around.
All network access goes through watch351.fetch.PoliteFetcher (AgendaAheadBot UA, robots.txt on every hop,
<= 1 request/second/host, crawl-delay honoured up to the cap, no logins, no POSTs, no challenge solving).
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRAWLER = HERE.parent
sys.path.insert(0, str(CRAWLER))

DATA = CRAWLER.parent / "data"
TEST = DATA / "test" / "batch1"
HITS_NAME = "hits_batch1.json"
CENSUS_CSV = Path(os.environ.get("BATCH1_CENSUS_CSV") or CRAWLER.parent.parent.parent / "research_notes"
                  / "Meeting monitor national expansion" / "coverage_county_census.csv")
STATES = ("OH", "MI", "PA", "GA", "NC", "IN")
EXISTING = ("OH", "MI")           # states with a live towns file whose rows are copied, not rebuilt
ATTRIBUTE_TOWNSHIPS = {"OH", "MI", "PA", "IN"}
ALL3 = ["select_board", "planning_board", "zoning_board_of_appeals"]
PAYS = "research_notes/Expansion/where_it_pays_2026.md"
CENSUS_SOURCE = "October county census (Wikidata)"

BOARD_MAPPING = {
    "OH": {"Board of County Commissioners, Township Trustees": "select_board",
           "County / Regional Planning Commission, Township Zoning Commission": "planning_board",
           "Board of Zoning Appeals": "zoning_board_of_appeals"},
    "MI": {"Board of Commissioners, Township Board": "select_board",
           "County Planning Commission, Township Planning Commission": "planning_board",
           "Zoning Board of Appeals": "zoning_board_of_appeals"},
    "PA": {"Board of Commissioners / County Council, Board of Supervisors, Borough Council": "select_board",
           "County Planning Commission": "planning_board", "Zoning Hearing Board": "zoning_board_of_appeals"},
    "GA": {"Board of Commissioners": "select_board", "Planning Commission, Planning and Zoning": "planning_board",
           "Zoning Board of Appeals": "zoning_board_of_appeals"},
    "NC": {"Board of Commissioners": "select_board", "Planning Board": "planning_board",
           "Board of Adjustment": "zoning_board_of_appeals"},
    "IN": {"Board of Commissioners, County Council": "select_board", "Plan Commission, Area Plan Commission": "planning_board",
           "Board of Zoning Appeals": "zoning_board_of_appeals"},
}
GATE_NOTE = ("Test state (batch 1, 2026-12): not part of the production daily run or the site. Crawled only by "
             "`python3 experiments/batch1_wave.py crawl`, which runs watch351.daily with --data-dir and --output-dir "
             "data/test/batch1.")
# Census buckets, in plain words (coverage_county_census.csv, Oct 2026)
BUCKET_WORDS = {
    "readable_stock_adapter": "agendas on a platform the crawler already reads",
    "readable_generic_hand_listing": "agendas on the county's own pages",
    "agenda_links_no_recent_date": "agenda links, none dated since August",
    "no_agenda_found": "no agendas found within two clicks",
    "blocked": "site turns the crawler away",
    "unreachable": "site did not answer",
    "vendor_closed": "agendas on a closed vendor portal",
    "slow_crawl_delay": "site asks for a crawl delay over the cap",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")   # written whole, then renamed: a reader never sees half a file
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def load(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------------------------ targets
def census_counties(st: str, path: Path = CENSUS_CSV) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["state"] == st and r["kind"] == "county"]


def legistar_client(census_row: dict) -> str | None:
    from watch351.discover_sites import legistar_client_of
    for part in (census_row.get("agenda_vendors_seen") or "").split(";"):
        key, _, url = part.partition("=")
        if key.strip() == "legistar" and legistar_client_of(url.strip()):
            return legistar_client_of(url.strip())
    return None


def county_target(st: str, r: dict) -> dict:
    name = r["jurisdiction"]
    row = {"town": name, "state": st, "county": name[:-len(" County")] if name.endswith(" County") else name,
           "kind": "county", "website": r["final_url"] or r["url_probed"] or None,
           "selection_group": "county", "selection_source": PAYS,
           "selection_reason": "batch 1 statewide county list; county boards first",
           "website_source": CENSUS_SOURCE,
           "census_oct_2026": {"bucket": r["coverage_bucket"], "platform_or_block": r["platform_or_block_reason"][:60],
                               "vendors": r["agenda_vendors_seen"][:160]}}
    lg = legistar_client(r)
    if lg:
        row["legistar_client"] = lg
    if st in ATTRIBUTE_TOWNSHIPS:
        row["attribute_townships"] = True
    return row


def build_targets(st: str, census: list[dict], existing: list[dict] | None) -> tuple[list[dict], list[str]]:
    """The state's target rows and the names to discover. Existing rows are kept as they are; a county the
    existing file lacks is added from the census, and an existing county that is not read yet is rediscovered
    (its website filled from the census when it has none)."""
    by_name = {r["jurisdiction"]: r for r in census}
    rows, todo = [], []
    seen = set()
    for old in existing or []:
        row = dict(old)
        seen.add(row["town"])
        if row.get("kind") == "county" and not row.get("automated"):
            c = by_name.get(row["town"])
            if c and not row.get("website"):
                row["website"] = c["final_url"] or c["url_probed"] or None
                row["website_source"] = CENSUS_SOURCE
            if c and not row.get("legistar_client") and legistar_client(c):
                row["legistar_client"] = legistar_client(c)
            if st in ATTRIBUTE_TOWNSHIPS:
                row.setdefault("attribute_townships", True)
            todo.append(row["town"])
        rows.append(row)
    for c in census:
        if c["jurisdiction"] not in seen:
            rows.append(county_target(st, c))
            todo.append(c["jurisdiction"])
    return rows, todo


def cmd_targets(args) -> None:
    for st in STATES:
        existing = (load(DATA / f"towns_{st.lower()}.json") or {}).get("towns") if st in EXISTING else None
        rows, todo = build_targets(st, census_counties(st), existing)
        save(TEST / f"targets_{st.lower()}.json", {"state": st, "generated": now_iso(), "to_discover": todo, "rows": rows})
        print(f"{st}: {len(rows)} rows ({Counter(r.get('kind') for r in rows)}), {len(todo)} to discover")


# ------------------------------------------------------------------------------------ discover
def towns_doc(st: str, rows: list[dict]) -> dict:
    return {
        "_about": (f"Agenda Ahead batch 1, {st} (2026-12, gated test file): every county from the October county census"
                   + (", plus the live file's townships and cities copied as they are" if st in EXISTING else "")
                   + ". Built by `python3 experiments/batch1_wave.py discover`."),
        "generated": now_iso(), "state": st, "gated": True, "gate_note": GATE_NOTE,
        "boards_tracked": ALL3, "board_key_mapping": BOARD_MAPPING[st],
        "evidence_rule": "a board is automated only if its listing shows >=1 agenda/packet/notice dated within "
                         "[today-120d, today+120d] and the first such document is fetchable under robots.txt",
        "count": len(rows), "automated": sum(1 for r in rows if r.get("automated")), "towns": rows,
    }


def cmd_discover(args) -> None:
    from watch351.discover_sites import discover_place
    from watch351.fetch import PoliteFetcher

    st = args.state.upper()
    tgt = load(TEST / f"targets_{st.lower()}.json")
    if not tgt:
        sys.exit(f"run `targets` first: {TEST / f'targets_{st.lower()}.json'} is missing")
    towns_file = TEST / f"towns_{st.lower()}.json"
    prev = {t["town"]: t for t in (load(towns_file) or {}).get("towns", [])}
    rows = {r["town"]: prev.get(r["town"], r) for r in tgt["rows"]}
    wanted = {p.strip().lower() for p in args.places.split(",")} if args.places else None
    todo = [rows[n] for n in tgt["to_discover"]
            if (wanted is None or n.lower() in wanted) and (args.redo or n not in prev or wanted)]
    fetcher = PoliteFetcher()
    t0 = time.monotonic()

    def one(t):
        try:
            return discover_place(fetcher, t, st, list(ALL3))
        except Exception as e:  # noqa: BLE001 - one site must not stop the batch
            logging.exception("discovery crashed for %s", t["town"])
            return {**t, "status": "not_automated", "reason_code": "discovery_error", "automated": False,
                    "reason": f"{type(e).__name__}: {str(e)[:160]}", "listings": []}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for r in pool.map(one, todo):
            r.pop("_posted_rows", None)
            rows[r["town"]] = r
            save(towns_file, towns_doc(st, [rows[n["town"]] for n in tgt["rows"]]))   # save as it goes
    print(f"{st}: {len(todo)} discovered in {time.monotonic() - t0:.0f}s; fetcher {fetcher.stats}")


# ------------------------------------------------------------------------------------ crawl
def cmd_crawl(args) -> None:
    states = [s.strip().upper() for s in (args.states or ",".join(STATES)).split(",")]
    have = [s for s in states if (TEST / f"towns_{s.lower()}.json").exists()]
    if not have:
        sys.exit("no batch towns files yet: run `discover` first")
    cmd = [sys.executable, "-m", "watch351.daily", "--states", ",".join(have), "--data-dir", str(TEST),
           "--output-dir", str(TEST), "--hits-name", HITS_NAME, "--workers", str(args.workers),
           "--request-log", str(TEST / f"requests_{args.label}.tsv")]
    print(" ".join(cmd))
    proc = subprocess.run(cmd, cwd=CRAWLER)
    print(f"exit {proc.returncode}")


# ------------------------------------------------------------------------------------ report
def state_report(st: str, rows: list[dict], census: list[dict]) -> dict:
    """Places read and not read, by reason. Before discovery, the census buckets stand in (marked)."""
    counties = [r for r in rows if r.get("kind") == "county"]
    discovered = [r for r in rows if "status" in r]
    out = {"state": st, "places": len(rows), "counties": len(counties),
           "discovered": len(discovered), "read": sum(1 for r in rows if r.get("automated")),
           "counties_read": sum(1 for r in counties if r.get("automated")),
           "not_read": dict(Counter(r.get("reason_code") or "not_checked" for r in rows if not r.get("automated"))),
           "census_buckets": dict(Counter(c["coverage_bucket"] for c in census))}
    return out


def cmd_report(args) -> None:
    rep = {}
    for st in STATES:
        towns = (load(TEST / f"towns_{st.lower()}.json") or {}).get("towns")
        rows = towns or (load(TEST / f"targets_{st.lower()}.json") or {}).get("rows") or []
        rep[st] = state_report(st, rows, census_counties(st))
        r = rep[st]
        print(f"{st}: {r['read']} of {r['places']} places read ({r['counties_read']} of {r['counties']} counties); "
              f"discovered {r['discovered']}; not read: {r['not_read']}")
    save(TEST / "report.json", {"generated": now_iso(), "states": rep})


def main(argv=None) -> int:
    logging.basicConfig(level=logging.WARNING)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("targets")
    d = sub.add_parser("discover")
    d.add_argument("--state", required=True, choices=[s for s in STATES] + [s.lower() for s in STATES])
    d.add_argument("--places")
    d.add_argument("--redo", action="store_true", help="discover places already in the batch file again")
    d.add_argument("--workers", type=int, default=6)
    c = sub.add_parser("crawl")
    c.add_argument("--label", default="run1")
    c.add_argument("--states")
    c.add_argument("--workers", type=int, default=6)
    sub.add_parser("report")
    args = p.parse_args(argv)
    {"targets": cmd_targets, "discover": cmd_discover, "crawl": cmd_crawl, "report": cmd_report}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

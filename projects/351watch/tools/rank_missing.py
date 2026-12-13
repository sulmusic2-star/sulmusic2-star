"""Which places that we don't read cleanly to work on first.

Every place on a towns list that isn't read (today's states, and the all-states run once its towns files are
copied in) gets a 0 to 100 score from four parts, and a route that says how we would get it:

  stake   (0-40)  money at stake. Counted: regional news naming the place and a siting subject (last 45 days),
                  a data-center measure in our ledger, a town action in our tracker, neighbors we read with siting
                  items on their agendas. Estimated: the state's Demand score in
                  research_notes/Expansion/where_it_pays_2026.md (0-10).
  people  (0-20)  population, counted from the towns file or a Census file when one is given; otherwise a middle
                  value marked estimated (counties and townships without a population on file).
  buyers  (0-20)  how much likely buyers would care. Estimated: the state's Customers score in the same note
                  (solar and storage pipeline, planned data centers, land-use bar), plus which subjects the place's
                  signals are about. Replace with the buyer research when it lands (BUYER_SUBJECT below).
  reach   (x0.2-1.0) how hard it is to get in, from why the place isn't read:
                  reader fix (our work) 1.0, new reader for an agenda system or a browser-only page 0.8,
                  blocked on purpose 0.6 (we never get around a block: the route is a lawful alternative, such as
                  county newspaper legal notices, the place's own email list or a state notice portal, or asking
                  the place for permission, which needs Timothy's yes), decided by the county 0.2.

Each place carries which parts were counted and which were estimated.

    python3 tools/rank_missing.py                               # today's towns lists
    python3 tools/rank_missing.py --run-dir path/to/run --census sub-est2024.csv --print 25
Writes data/rank_missing.json and research_notes/Expansion/rank_missing.md.
"""
import argparse
import csv
import json
import math
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
NOTES = HERE.parent.parent / "research_notes" / "Expansion"
SITING = {"data_center", "battery_storage", "solar", "wind", "moratorium", "clean_energy_siting",
          "40b_comprehensive_permit", "wireless_telecom", "housing", "warehouse"}
# How much likely buyers care about each subject (0-1). Estimated until the buyer research lands.
BUYER_SUBJECT = {"data_center": 1.0, "battery_storage": 0.9, "solar": 0.9, "moratorium": 0.8, "wind": 0.7,
                 "clean_energy_siting": 0.7, "warehouse": 0.6, "40b_comprehensive_permit": 0.5, "housing": 0.5,
                 "wireless_telecom": 0.3}

READER_FIX = {"no_agenda_listing_found", "agendas_stale_or_undated", "no_recent_agendas", "no_agendas_found",
              "no_website", "unreachable", "http_error", "tls_error", "undecodable_response", "not_listed",
              "no_agendas_online", ""}
NEW_READER = {"no_adapter", "js_only"}
BLOCKED = {"bot_challenge", "waf_block", "robots_disallow", "robots_disallow_site", "vendor_blocked",
           "vendor_robots_disallow", "documents_blocked", "crawl_delay_exceeds_cap", "boarddocs"}
COUNTY_HANDLED = {"county_handles_zoning", "zoning_by_county"}

# Regions where fights and buyers meet, in order, from research_notes/Expansion/where_it_pays_2026.md Section 2
# (sourced public news, Nov 2026). A county here adds to stake (estimated); its towns get half.
HOTSPOTS = [
    ("VA", ["Loudoun", "Prince William", "Fauquier", "Culpeper", "Louisa"]),
    ("MD", ["Prince George's", "Montgomery", "Frederick", "Calvert", "Charles", "Harford", "Baltimore", "Washington"]),
    ("MI", ["Washtenaw", "Livingston", "Oakland", "Macomb", "Ingham", "Jackson", "Kalamazoo"]),
    ("OH", ["Licking", "Union", "Franklin", "Delaware", "Logan", "Champaign", "Clermont", "Butler", "Warren"]),
    ("GA", ["DeKalb", "Coweta", "Douglas", "Fayette", "Clayton", "Paulding", "Henry", "Newton", "Spalding", "Troup",
            "Monroe"]),
    ("NY", ["Dutchess", "Putnam", "Westchester", "Rockland", "Orange", "Saratoga", "Rensselaer", "Nassau", "Suffolk"]),
    ("IN", ["Marion", "Hendricks", "Hancock", "Boone", "Morgan", "Johnson", "Howard", "Marshall"]),
    ("IL", ["Will", "Kane", "DuPage", "DeKalb", "McHenry", "Lake", "Champaign"]),
    ("NC", ["Rowan", "Davie", "Davidson", "Stokes", "Durham", "Chatham", "Orange", "Wake", "Vance", "Person"]),
    ("PA", ["Bucks", "Chester", "Montgomery", "Luzerne", "Carbon", "Monroe", "Butler", "Westmoreland", "Indiana"]),
    ("WI", ["Ozaukee", "Racine", "Dane", "Dodge", "Brown", "Outagamie", "Rock"]),
    ("MN", ["Dakota", "Scott", "Washington", "Hennepin", "Goodhue", "Pine", "St. Louis"]),
    ("AZ", ["Maricopa", "Pinal", "Pima"]),
    ("TX", ["Hood", "Hill", "Johnson", "Hunt"]),   # near miss: most money, but Texas counties don't zone
]
HOT = {}
for rank, (st, counties) in enumerate(HOTSPOTS):
    for c in counties:
        HOT.setdefault((st, c.lower()), 15 - 0.6 * rank)

ROUTES = {
    "reader": (0.9, "our work: fix the reader (find the agenda page or its dated agendas)"),
    "reader_thin": (0.7, "our work: find where it posts agendas (no website or no recent agendas found)"),
    "new_reader": (0.8, "our work: a reader for its agenda system or a browser-only page"),
    "blocked": (0.7, "blocked on purpose: use county legal notices, its email list or a state notice portal; "
                     "or ask it for permission (needs Timothy's yes)"),
    "county": (0.2, "decided by the county: read the county instead"),
}


def route_of(row):
    code = (row.get("reason_code") or "").lower()
    why = (row.get("reason") or row.get("why") or "").lower()
    if "boarddocs" in why or "boarddocs" in (row.get("agenda_vendor") or "").lower():
        return "blocked"
    if code in COUNTY_HANDLED or t_cov(row) or "through the county" in why:
        return "county"
    if code in BLOCKED or "block" in code:
        return "blocked"
    if code in NEW_READER:
        return "new_reader"
    if code in {"no_website", "no_recent_agendas", "no_agendas_online", "not_listed"}:
        return "reader_thin"
    return "reader"


def t_cov(row):
    return row.get("coverage") == "via_county"


def state_scores():
    """State Demand and Customers (0-10 each), estimated in where_it_pays_2026.md, Section 1."""
    out = {}
    path = NOTES / "where_it_pays_2026.md"
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        m = re.match(r"\|\s*([A-Z]{2})\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", line)
        if m:
            st, demand, _c, _n, _crawl, customers, _gap = m.groups()
            out.setdefault(st, {"demand": int(demand), "customers": int(customers)})
    return out


def census_pops(path):
    """{(state postal, place name lowercased, without its kind word): population} from sub-est2024.csv."""
    pops = {}
    if not path:
        return pops
    fips = {}
    ref = DATA / "reference" / "us_states.csv"
    if ref.exists():
        fips = {r["fips"]: r["postal"] for r in csv.DictReader(ref.open())}
    with open(path, encoding="latin-1") as f:
        for r in csv.DictReader(f):
            st = fips.get(r["STATE"])
            if not st or r["SUMLEV"] not in ("050", "061", "162"):
                continue
            name = re.sub(r"\s+(city|town|village|township|borough|charter township|municipality)$", "",
                          r["NAME"].strip(), flags=re.I).lower()
            pops.setdefault((st, name), int(r.get("POPESTIMATE2024") or 0))
    return pops


def load_rows(dirs):
    rows = {}
    for d in dirs:
        for path in sorted(Path(d).glob("towns_*.json")):
            doc = json.loads(path.read_text())
            for t in (doc.get("towns", []) if isinstance(doc, dict) else doc):
                if not isinstance(t, dict) or not t.get("town"):
                    continue
                st = (t.get("state") or path.stem.split("_")[1][:2]).upper()
                if path.stem in ("towns_ct", "towns_vt") and not t.get("reason_code"):
                    continue   # reference lists, never tried
                rows[f"{st}:{t['town']}"] = {**t, "state": st}   # later dirs (the run) win
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--run-dir", action="append", default=[], help="folder with the run's towns_<st>.json files")
    p.add_argument("--health", default=str(DATA / "state" / "town_health.json"),
                   help="town_health.json: places on the list that have failed 3+ runs in a row count as unread")
    p.add_argument("--census", default=None, help="Census sub-est2024.csv for populations")
    p.add_argument("--print", dest="show", type=int, default=0)
    p.add_argument("--out", default=str(DATA / "rank_missing.json"))
    a = p.parse_args(argv)

    rows = load_rows([DATA, *a.run_dir])
    health = json.loads(Path(a.health).read_text()) if a.health and Path(a.health).exists() else {}
    for key, h in health.items():
        t = rows.get(key)
        if not t or not (t.get("automated") or t.get("monitored")):
            continue
        if h.get("status") == "failed" and (h.get("consecutive_failures") or 0) >= 3:
            err = h.get("last_error") or ""
            code = "vendor_blocked" if "403" in err else "unreachable"
            rows[key] = {**t, "automated": False, "monitored": False, "reason_code": code,
                         "reason": f"failing since {(h.get('last_success') or '')[:10]}: {err}"}
    states = state_scores()
    pops = census_pops(a.census)
    news = json.loads((DATA / "news" / "matches.json").read_text()) if (DATA / "news" / "matches.json").exists() else {}
    news_towns = news.get("towns", {})
    ledger = json.loads((DATA / "data_center_ledger.json").read_text()) if (DATA / "data_center_ledger.json").exists() else []
    ledger = ledger.get("rows", []) if isinstance(ledger, dict) else ledger
    led = {f"{r.get('state')}:{r.get('town')}" for r in ledger}
    tracker = json.loads((DATA / "tracker.json").read_text()).get("items", []) if (DATA / "tracker.json").exists() else []
    trk = defaultdict(set)
    for it in tracker:
        trk[f"{it.get('state', 'MA')}:{it.get('town')}"].add(it.get("topic") or it.get("subject") or "")
    neighbors = {k: v for k, v in (json.loads((DATA / "neighbors.json").read_text()) if (DATA / "neighbors.json").exists() else {}).items() if not k.startswith("_")}
    hits = json.loads((DATA / "hits_current.json").read_text()) if (DATA / "hits_current.json").exists() else {}
    hit_rows = hits.get("hits", hits) if isinstance(hits, dict) else hits
    agenda_topics = defaultdict(set)
    for h in hit_rows if isinstance(hit_rows, list) else []:
        key = f"{h.get('state', 'MA')}:{h.get('town')}"
        for tp in h.get("topics") or [h.get("topic")]:
            if tp in SITING:
                agenda_topics[key].add(tp)

    out = []
    for key, t in rows.items():
        if t.get("automated") or t.get("monitored"):
            continue
        st = t["state"]
        counted, estimated, why, subjects = [], [], [], set()

        arts = [x for x in news_towns.get(key, []) if set(x.get("topics", [])) & SITING]
        for x in arts:
            subjects |= set(x.get("topics", [])) & SITING
        wave = [n for n in neighbors.get(key, []) if agenda_topics.get(n if ":" in n else f"{st}:{n}")]
        for n in wave:
            subjects |= agenda_topics.get(n if ":" in n else f"{st}:{n}", set())
        local = 6 * min(3, len(arts)) + 8 * (key in led) + 4 * bool(trk.get(key)) + 1 * min(5, len(wave))
        local = min(25, local)
        if key in led:
            subjects.add("data_center")
        counted.append("local signals")
        if arts:
            why.append(f"in the news {len(arts)}x ({', '.join(sorted({x.get('source', '') for x in arts}))[:60]})")
        if key in led:
            why.append("data-center measure on record")
        if wave:
            why.append(f"{len(wave)} neighbors we read have siting items on agendas")
        s = states.get(st)
        state_part = 1.5 * s["demand"] if s else 7.5
        estimated.append("state demand")
        county = re.sub(r"\s+(County|Parish|Borough)$", "", (t.get("county") or "").strip())
        own = re.sub(r"\s+(County|Parish|Borough)$", "", t["town"]) if t.get("kind") == "county" or \
            t["town"].endswith(" County") else None
        hot = HOT.get((st, (own or "").lower())) if own else None
        if hot is None and HOT.get((st, county.lower())):
            hot = HOT[(st, county.lower())] / 2
        if hot:
            estimated.append("hotspot region")
            why.append("in a hotspot region (" + (own or county) + " County)")
        stake = min(40.0, local + state_part + (hot or 0))

        pop = t.get("pop_2024_est") or t.get("pop_2020")
        if not pop and pops:
            name = re.sub(r"^(city|town|village) of\s+", "", t["town"], flags=re.I)
            name = re.sub(r"\s+(city|town|village|township|charter township|borough)$", "", name, flags=re.I).lower()
            pop = pops.get((st, name))
        if pop:
            people = min(20.0, 20 * math.log10(max(pop, 1000) / 1000) / math.log10(1000))   # 1k -> 0, 1M -> 20
            counted.append("population")
        else:
            people = 8.0 if t.get("kind") == "county" else 4.0
            estimated.append("population")

        cust = s["customers"] if s else 5
        subj = max((BUYER_SUBJECT.get(x, 0.3) for x in subjects), default=0.4)
        buyers = 1.2 * cust + 8 * subj
        estimated.append("buyer interest")

        route = route_of(t)
        reach, route_text = ROUTES[route]
        score = round((stake + people + buyers) * reach, 1)
        why.append({"reader": "reader fix", "reader_thin": "find its agendas", "new_reader": "needs a new reader", "blocked": "blocked on purpose",
                    "county": "county decides"}[route])
        out.append({"id": key, "state": st, "town": t["town"], "kind": t.get("kind"), "score": score,
                    "parts": {"stake": round(stake, 1), "people": round(people, 1), "buyers": round(buyers, 1),
                              "reach": reach},
                    "population": pop or None, "route": route, "route_text": route_text,
                    "reason_code": t.get("reason_code") or "", "counted": counted, "estimated": estimated,
                    "why": why})
    out.sort(key=lambda x: (-x["score"], x["state"], x["town"]))
    result = {"generated": date.today().isoformat(), "places": len(out),
              "by_route": {r: sum(1 for x in out if x["route"] == r) for r in ROUTES}, "rows": out}
    Path(a.out).write_text(json.dumps(result, indent=1) + "\n")
    write_note(result)
    for i, x in enumerate(out[: a.show], 1):
        print(f"{i:>3}. [{x['score']:5.1f}] {x['town']}, {x['state']} ({x['route']}): {'; '.join(x['why'])}")
    return result


def write_note(result):
    lines = [f"# Places to work on first ({result['generated']})", "",
             "Made by `python3 projects/351watch/tools/rank_missing.py`. Score 0 to 100 = (stake + people + buyers) "
             "x reach. Counted: local news, ledger, tracker, neighbor agendas, population where on file. "
             "Estimated: state demand and customers (where_it_pays_2026.md), buyer interest by subject, population "
             "where none is on file. Blocked places are never worked around; their route is a lawful alternative.",
             "", f"{result['places']} places not read: " +
             ", ".join(f"{v} {k}" for k, v in result["by_route"].items()), "",
             "| # | Place | Score | Route | Why |", "|---|---|---|---|---|"]
    for i, x in enumerate(result["rows"][:100], 1):
        lines.append(f"| {i} | {x['town']}, {x['state']} | {x['score']} | {x['route']} | {'; '.join(x['why'])} |")
    (NOTES / "rank_missing.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()

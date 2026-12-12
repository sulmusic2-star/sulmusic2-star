"""Render the static site from the data/ files (the product name is SITE_NAME below).

Inputs (data/): hits_current.json (the alert-data contract in ARCHITECTURE.md; falls back to
agenda_hits_ma_all.json), towns_*.json (one per state), tracker.json, ag_decisions.json,
ma_census_summary.json, leadtime_ma_all.json and, when present, state/town_health.json.
geo/town_points.json holds each town's Census centroid for the dot maps.

Usage: python3 build.py          (SITE_STATES=MA python3 build.py publishes only the listed states)
Writes site/: index, towns, <state>/<town-slug> for every town, topics, topics/<slug>, search,
watch (alert setup), w (alert list viewer), how-it-works, attorney-general, pricing, redirect pages
for the old /proof, /privacy and /bot URLs, maps/*.svg, sitemap.xml, robots.txt, data/towns.json
(the town index the API validates against) and data/lines.json (item lines for the alert pages). The deploy step copies these plus data/hits_current.json.

Site structure, built around what visitors come to do:
  /               what's coming up in your town: town box, the biggest stories this week, map
  /trending       the biggest stories coming up (data/trending.json), "For you" re-ranked in the browser
  /upcoming       every upcoming meeting about solar, batteries, data centers, zoning, housing or cell towers
  /<st>/<town>    one town: the next 7 days, what's coming up, earlier meetings, nearby towns, boards read
  /watch          residents' alerts: a town, the towns next to it, subjects, email; /w/<key> shows them
  /alerts-for-groups  the same, plus Slack, Teams or Discord webhooks, names and per-town choices
  /search         full-text search over every agenda (site/search.js fills the results)
  /how-it-works   coverage, timing, the Attorney General record, the crawler, privacy, contact
"""

import csv
import io
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from html import escape, unescape as html_unescape
import sys
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

import trending as TR  # the Trending page's classifier: one reading of each agenda item for every page
import briefs as BR  # written briefs: storage, loading and the verifier (tools/verify_briefs.py)

ROOT = Path(__file__).parent
DATA = ROOT / "data"
# SITE_OUT=DIR writes the pages somewhere else (a preview build); the published site is site/.
SITE = Path(os.environ["SITE_OUT"]) if os.environ.get("SITE_OUT") else ROOT / "site"
GEO = ROOT / "geo"
# Canonical base for links, sitemaps and canonical tags: the Cloudflare address until agenda-ping.com is set up.
BASE_URL = "https://agendaping.pulse-tracker.workers.dev"
# The product name, used everywhere it appears (titles, wordmark, copy). A new name is being chosen;
# change it here. The wordmark in styles.css (.brand) fits any short name.
SITE_NAME = "AgendaPing"
# Who runs the site (the owner's choice; still to come). While OWNER_NAME is the placeholder the line
# isn't shown anywhere. OWNER_TOWN is optional ("Carver").
OWNER_NAME = "OWNER_NAME_TBD"
OWNER_TOWN = ""
OWNER_LINE = ("" if OWNER_NAME.endswith("_TBD") else
              f"{SITE_NAME} is run by {OWNER_NAME}{' in ' + OWNER_TOWN if OWNER_TOWN else ''}, Massachusetts. "
              "It isn’t part of any town government, developer or advocacy group.")


def owner_html(cls="owner"):
    return f'<p class="{cls}">{escape(OWNER_LINE)}</p>' if OWNER_LINE else ""
# The crawler's name and the User-Agent it sends (shown on How it works, #crawler).
BOT_NAME = "AgendaAheadBot"
BOT_UA = "AgendaAheadBot/0.1 (+https://agendaahead.vercel.app/bot)"

STATE_NAMES = {
    "MA": "Massachusetts", "NY": "New York", "RI": "Rhode Island", "CT": "Connecticut", "NH": "New Hampshire",
    "VT": "Vermont", "ME": "Maine", "NJ": "New Jersey", "PA": "Pennsylvania",
    "VA": "Virginia", "MD": "Maryland", "MI": "Michigan", "OH": "Ohio",
    "GA": "Georgia", "NC": "North Carolina", "IN": "Indiana", "TX": "Texas",
    "IL": "Illinois", "WI": "Wisconsin", "UT": "Utah", "CA": "California",
    "FL": "Florida", "MN": "Minnesota", "AZ": "Arizona", "IA": "Iowa", "KY": "Kentucky",
    "NV": "Nevada", "NM": "New Mexico", "OR": "Oregon", "WA": "Washington", "CO": "Colorado", "SC": "South Carolina", "LA": "Louisiana",
    "OK": "Oklahoma", "TN": "Tennessee",
    "MO": "Missouri", "NE": "Nebraska", "KS": "Kansas",
    "MT": "Montana", "AL": "Alabama", "ID": "Idaho", "AR": "Arkansas", "WV": "West Virginia",
    "MS": "Mississippi", "DE": "Delaware", "ND": "North Dakota", "WY": "Wyoming",
    "SD": "South Dakota", "HI": "Hawaii",
}

STATUS_GROUPS = {
    "active": ({"Adopted", "Approved by AG", "Enacted", "In effect"}, "In effect or adopted"),
    "pending": ({"Proposed", "Hearing held", "On warrant", "Pending at Legislature"}, "Pending"),
    "cleared": ({"Rejected", "Withdrawn", "Expired", "Disapproved by AG", "Sent to study"}, "Not in effect"),
}

# Topic names as people say them. The keys are the data contract (ARCHITECTURE.md).
TOPIC_LABELS = {
    "solar": "Solar",
    "battery_storage": "Battery storage",
    "data_center": "Data centers",
    "moratorium": "Moratoriums",
    "clean_energy_siting": "Clean-energy permit rules",
    "zoning_amendment": "Zoning changes",
    "40b_comprehensive_permit": "Affordable housing (40B)",
    "wireless_telecom": "Cell towers",
    "wetlands_filing": "Wetlands permits",
    # Used by the gated Vermont feed so far; the forms list them once a state we show has items on them.
    "extraction": "Quarries and gravel pits",
    "large_development": "Large developments",
}
GATED_TOPICS = {"extraction", "large_development"}
# The same topics inside a sentence: (phrase, plural?)
TOPIC_PHRASES = {
    "solar": ("solar", False),
    "battery_storage": ("battery storage", False),
    "data_center": ("data centers", True),
    "moratorium": ("a moratorium", False),
    "clean_energy_siting": ("clean-energy permit rules", True),
    "zoning_amendment": ("a zoning change", False),
    "40b_comprehensive_permit": ("affordable housing", False),
    "wireless_telecom": ("cell towers", True),
    "wetlands_filing": ("a wetlands filing", False),
    "extraction": ("a quarry or gravel pit", False),
    "large_development": ("a large development", False),
}
TOPIC_ORDER = list(TOPIC_LABELS)
DEFAULT_TOPICS = ["solar", "battery_storage", "data_center", "moratorium", "clean_energy_siting"]
HERO_TOPICS = set(DEFAULT_TOPICS)

BOARD_NAMES = {
    "planning_board": "Planning board",
    "zoning_board_of_appeals": "Zoning board of appeals",
    "conservation_commission": "Conservation commission",
    "select_board": "Select board or city council",
    "town_meeting": "Town Meeting",
}

# Why we can't check a town's agendas, said plainly ({town} is filled in; "the town" when no town is named).
REASON_TEXT = {
    "bot_challenge": "{town}’s website shows a check meant to stop programs like ours, and we don’t get around it",
    "waf_block": "{town}’s website turns away programs like ours",
    "robots_disallow_site": "{town}’s website asks programs like ours to stay away, and we respect that",
    "vendor_blocked": "The company that hosts {town}’s agendas turns away programs like ours",
    "vendor_robots_disallow": "The company that hosts {town}’s agendas asks programs like ours to stay away, and we respect that",
    "js_only": "{town}’s agenda page only works in a full web browser, which our program can’t use yet",
    "no_adapter": "{town} posts agendas on a system our program can’t open yet",
    "no_agenda_listing_found": "We couldn’t find where {town} posts its agendas",
    "agendas_stale_or_undated": "{town}’s website has no recent agendas with dates on them",
    "crawl_delay_exceeds_cap": "{town}’s website asks programs like ours to visit less than once a day",
    # the codes the discovery writes for Virginia, Maryland, Michigan and Ohio
    "robots_disallow": "{town}’s website asks programs like ours to stay away, and we respect that",
    "no_agendas_found": "We couldn’t find where {town} posts its agendas",
    "no_recent_agendas": "{town}’s website has no recent agendas with dates on them",
    "documents_blocked": "{town}’s website lists its agendas but turns away programs like ours when they open the documents",
    "document_store": "{town} keeps its agendas in a document system our program can’t open yet",
    "website_mismatch": "The website listed for {town} turned out to belong to another place, so we have none to read yet",
    "unreachable": "{town}’s website didn’t answer when our program tried to reach it",
    "http_error": "{town}’s website answered with an error when our program tried to read it",
    "no_website": "We couldn’t find a website for {town}",
}
REASON_LABELS = {k: v.replace("{town}’s", "the town’s").replace("{town}", "the town") for k, v in REASON_TEXT.items()}
# The short form, for a list: "(can’t read yet: its site blocks programs)".
REASON_SHORT = {
    "bot_challenge": "its site runs a bot check",
    "waf_block": "its site turns away programs",
    "robots_disallow_site": "its site asks programs to stay away",
    "vendor_blocked": "its agenda host turns away programs",
    "vendor_robots_disallow": "its agenda host asks programs to stay away",
    "js_only": "its agenda page needs a full browser",
    "no_adapter": "an agenda system no program can open yet",
    "no_agenda_listing_found": "no agenda listing found",
    "agendas_stale_or_undated": "no dated agendas on its site",
    "crawl_delay_exceeds_cap": "its site allows fewer visits than one a day",
    "robots_disallow": "its site asks programs to stay away",
    "no_agendas_found": "no agenda listing found",
    "no_recent_agendas": "no dated agendas on its site",
    "documents_blocked": "its site turns away programs that open the documents",
    "document_store": "a document system no program can open yet",
    "website_mismatch": "the website listed for it belongs to another place",
    "unreachable": "its site didn’t answer",
    "http_error": "its site answered with an error",
    "no_website": "no website found",
}


def reason_text(code, town):
    return REASON_TEXT.get(code, "Our program can’t read {town}’s agenda pages yet").replace("{town}", town)



# Agenda platforms as readers know them (town configs store the crawler's adapter names).
PLATFORM_NAMES = {
    "civicplus": "CivicPlus Agenda Center",
    "civicclerk": "CivicClerk",
    "legistar": "Legistar",
    "escribe": "eSCRIBE",
    "generic": "the {kind} website",
    "generic_ny": "the {kind} website",
    "ri_sos": "the Rhode Island Secretary of State's open meetings portal",
}

# Topic landing pages: slug to data topic key, plus how to pick related tracker and AG rows.
TOPIC_PAGES = [
    {"slug": "solar", "key": "solar", "name": "Solar",
     "matches": "solar or photovoltaic (PV) projects and bylaws",
     "tracker": lambda i: "solar" in i.get("topic", "").lower(),
     "ag": lambda r: r.get("technology") in ("solar", "both")},
    {"slug": "battery-storage", "key": "battery_storage", "name": "Battery storage",
     "matches": "battery energy storage (BESS)",
     "tracker": lambda i: "battery" in i.get("topic", "").lower(),
     "ag": lambda r: r.get("technology") in ("BESS", "both") or "BESS" in r.get("technology", "")},
    {"slug": "data-centers", "key": "data_center", "name": "Data centers",
     "matches": "data centers, hyperscale facilities or cryptocurrency mining",
     "tracker": lambda i: False,
     "ag": lambda r: "data cent" in (r.get("summary", "") + r.get("article", "")).lower()},
    {"slug": "moratoria", "key": "moratorium", "name": "Moratoriums",
     "matches": "a moratorium of any kind",
     "tracker": lambda i: "moratorium" in i.get("action", "").lower(),
     "ag": lambda r: r.get("bylaw_type") == "moratorium"},
    {"slug": "consolidated-permit", "key": "clean_energy_siting", "name": "Clean-energy permit rules",
     "matches": "the state's new consolidated local permit for small clean-energy projects (225 CMR 29.00)",
     "tracker": lambda i: i.get("action") == "Consolidated permit",
     "ag": lambda r: r.get("bylaw_type") == "consolidated permit bylaw"},
    {"slug": "zoning", "key": "zoning_amendment", "name": "Zoning changes",
     "matches": "changes to a town's zoning bylaw or zoning map",
     "tracker": lambda i: False,
     "ag": lambda r: r.get("bylaw_type") == "zoning regulation"},
    {"slug": "40b-housing", "key": "40b_comprehensive_permit", "name": "Affordable housing (40B)",
     "matches": "comprehensive permits under Chapter 40B, the state law that lets a housing project with affordable homes "
                "skip some local zoning rules",
     "tracker": lambda i: False, "ag": lambda r: False},
    {"slug": "cell-towers", "key": "wireless_telecom", "name": "Cell towers",
     "matches": "cell towers and other wireless antennas",
     "tracker": lambda i: False, "ag": lambda r: False},
    {"slug": "wetlands", "key": "wetlands_filing", "name": "Wetlands permits",
     "matches": "Conservation Commission hearings and state wetlands filings for energy and data-center projects",
     "tracker": lambda i: False, "ag": lambda r: False,
     # the Conservation Commission's hearings are the wetlands permits people go to, not only the state filings
     "hits": lambda h: "wetlands_filing" in h.get("topics", []) or (
         h.get("board_key") == "conservation_commission" and set(h.get("topics", [])) & {"solar", "battery_storage", "data_center"})},
]
TOPIC_PAGE_BY_KEY = {tp["key"]: tp for tp in TOPIC_PAGES}

TRACER_LANE = "2022-06-02"
# G.L. c. 40A, § 3 protects solar by statute. Battery storage has that protection only through Land Court
# (trial court) rulings, so it is not settled law for batteries. Used on /attorney-general and /how-it-works.
LAW_SOLAR = ("State zoning law (G.L. c. 40A, § 3, ninth paragraph) says no zoning bylaw or ordinance may prohibit or unreasonably "
             "regulate solar energy systems, or the structures that facilitate collecting solar energy, except where necessary to "
             "protect public health, safety or welfare. It binds cities as well as towns.")
LAW_BATTERY = ("Battery storage has that protection only through Land Court rulings that read a battery as a structure that "
               "facilitates collecting solar energy, and the Land Court is a trial court, so for batteries this isn’t settled law the "
               "way it is for solar. The rulings are NextSun Energy LLC v. Fernandes (Norton, May 9, 2023), Duxbury Energy Storage, LLC "
               "v. Town of Duxbury Zoning Board of Appeals (June 23, 2025) and Town of Wendell v. Campbell (March 12, 2026), which "
               "upheld the Attorney General’s disapproval of a licensing bylaw for battery storage; all three follow the Supreme Judicial "
               "Court’s reasoning in Tracer Lane II Realty, LLC v. City of Waltham (2022).")
e = escape


# ---------------------------------------------------------------- helpers

def load_clerks():
    """Town clerk phone numbers, {"MA:Hadley": "(413) 586-0221"}, from ref/ma_town_clerks.csv (town,phone) when
    someone has added it. The Secretary of the Commonwealth's clerk directory is the source to copy from."""
    path = ROOT / "ref" / "ma_town_clerks.csv"
    if not path.exists():
        return {}
    import csv
    with path.open() as f:
        return {f"MA:{r['town'].strip()}": r["phone"].strip() for r in csv.DictReader(f) if r.get("town") and r.get("phone")}


CLERKS = {}
CITIES = set()  # "MA:Pittsfield": a city, which adopts ordinances and has no Town Meeting
REP_TM = set()  # "MA:Dartmouth": a Representative Town Meeting, where elected members vote
PLACES = {}  # "VA:Loudoun County": the place's row (kind, county, coverage, zoning_power), filled by Ctx

# ---------------------------------------------------------------- kinds of place
# Massachusetts, New York and Rhode Island rows are towns and cities. Virginia and Maryland add counties and
# independent cities; Michigan and Ohio add townships and county planning bodies. The shared copy says "town"
# where the kind is unknown and the kind's own noun where a row is known; a county is "Loudoun County", a
# township "Pittsfield Township", a chartered place "the City of Manassas".
KIND_NOUN = {"county": "county", "city": "city", "town": "town", "township": "township", "village": "village",
             "borough": "borough",
             "municipality": "municipality"}
# Maryland counties governed by a board of county commissioners; the others have a county council.
MD_COMMISSIONERS = {"Allegany", "Calvert", "Caroline", "Carroll", "Charles", "Garrett", "Kent", "Queen Anne's",
                    "Queen Anne’s", "St. Mary's", "St. Mary’s", "Somerset", "Washington", "Worcester"}
# Montgomery and Prince George's: the Planning Board recommends and the Council sits as the District Council.
MD_DISTRICT_COUNCIL = {"Montgomery", "Prince George's", "Prince George’s"}
# The states whose rows carry kinds beyond town and city; their shared wording is picked by kind.
KIND_STATES = ("VA", "MD", "MI", "OH", "GA", "NC", "IN", "PA", "TX", "IL", "WI", "UT", "CA", "NJ", "FL", "MN", "AZ", "IA", "KY", "NV", "NM", "OR", "WA", "CO", "SC", "LA", "OK", "TN", "MO", "NE", "KS", "MT", "AL", "ID", "AR", "WV", "MS", "DE", "ND", "WY", "SD", "HI")
COUNTY_BODY = re.compile(r"\b(?:County|Regional|Metropolitan)\b")


def place(state, town):
    return PLACES.get(f"{state}:{town}") or {}


def place_kind(t):
    """county, city, town, township, village or municipality (town when the row says nothing)."""
    return (t or {}).get("kind") or "town"


def place_name(t):
    """The name without a disambiguating county: "Fairfield Township" for "Fairfield Township (Lenawee County)"."""
    return re.sub(r"\s*\([^()]*County\)$", "", (t or {}).get("town") or "")


def place_paren(t):
    """The county a same-named township carries in its row name, or ""."""
    m = re.search(r"\(([^()]*County)\)$", (t or {}).get("town") or "")
    return m.group(1) if m else ""


def the_place(t, cap=False):
    """"Loudoun County", "Pittsfield Township", "the City of Manassas", "Carver": the place inside a sentence."""
    name = place_name(t)
    if re.match(r"^(?:City|Town|Village|Borough) of ", name) or re.search(r"\b(?:Commission|Board|Council|Authority)$", name):
        return ("The " if cap else "the ") + name
    return name


def bare_name(t):
    """"Culpeper" for both Culpeper County and the Town of Culpeper; "Pittsfield" for Pittsfield Charter Township."""
    n = place_name(t)
    n = re.sub(r"^(?:City|Town|Village|Borough) of ", "", n)
    n = re.sub(r"\s+(?:Charter Township|Township|County|City)$", "", n)
    return n


def place_noun(t):
    return KIND_NOUN.get(place_kind(t), "town")


def md_commissioners(t):
    """A Maryland county run by county commissioners rather than a council (the row's listing says, else the list)."""
    boards = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
    if re.search(r"commissioner", boards, re.I):
        return True
    if re.search(r"\bcouncil\b", boards, re.I):
        return False
    return (t.get("county") or "") in MD_COMMISSIONERS


def clerk_phrase(t):
    """Who holds the dates: the town clerk, the city clerk, the township clerk, or for a county the office that does."""
    kind, st = place_kind(t), t.get("state")
    if kind == "county":
        if st == "VA":
            return "the Clerk to the Board of Supervisors"
        if st == "MD":
            return "the County Commissioners’ office" if md_commissioners(t) else "the Council’s office"
        return "the county planning office"
    if kind in ("township", "village", "city"):
        return f"the {kind} clerk"
    return "the town clerk"


def hall_phrase(t):
    """Where the meetings are, when the agenda doesn't say: Town Hall, City Hall, the Township Hall, the county building."""
    kind, st = place_kind(t), t.get("state")
    if kind == "county":
        return "the County Administration Building" if st == "VA" else ("the county government center" if st == "MD" else "the county offices")
    if kind == "township":
        return "the Township Hall"
    if kind == "city":
        return "City Hall"
    if kind == "village":
        return "the Village Hall"
    if kind == "borough":
        return "Borough Hall"
    return "Town Hall"


def county_row(ctx, t):
    """The county row a town, city or township sits in ("VA:Loudoun County"), or {} (an independent city has none)."""
    if not t or not t.get("county") or place_kind(t) == "county":
        return {}
    return ctx.town_by_id.get(f"{t['state']}:{t['county']} County") or {}


def shown_town(m, the=False):
    """A meeting's place as a page shows it: the row name for Massachusetts, New York and Rhode Island; the display
    name ("Fairfield Township", "the City of Manassas") for the states whose rows carry kinds."""
    t = place(m["state"], m["town"])
    if not t or t.get("state") not in KIND_STATES:
        return m["town"]
    return the_place(t) if the else place_name(t)


def county_meeting(m):
    """A meeting filed under a town or township but held by a county or regional body (its zoning changes reach us
    through the county's agenda). The county row's own meetings are not."""
    t = place(m["state"], m["town"])
    return bool(t) and place_kind(t) != "county" and bool(COUNTY_BODY.search(m.get("board") or ""))


# Board labels in the state's own words, where the shared keys (ARCHITECTURE.md) stand for different bodies.
STATE_BOARD_NAMES = {
    "VA": {"select_board": "Board of Supervisors or council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "MD": {"select_board": "County Council or Commissioners", "planning_board": "Planning Commission or Planning Board",
           "zoning_board_of_appeals": "Board of Appeals"},
    "MI": {"select_board": "Township Board or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Zoning Board of Appeals"},
    "OH": {"select_board": "Board of Trustees, council or County Commissioners",
           "planning_board": "Zoning Commission or Planning Commission", "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "GA": {"select_board": "Board of Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "NC": {"select_board": "Board of Commissioners or town council", "planning_board": "Planning Board",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "IN": {"select_board": "Board of Commissioners, County Council or town council", "planning_board": "Plan Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "PA": {"select_board": "Board of Commissioners, County Council or borough council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Zoning Hearing Board"},
    "TX": {"select_board": "Commissioners Court or city council", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Zoning Board of Adjustment"},
    "IL": {"select_board": "County Board or village board", "planning_board": "Planning Commission or Plan Commission",
           "zoning_board_of_appeals": "Zoning Board of Appeals"},
    "WI": {"select_board": "County Board or city council", "planning_board": "Planning and Zoning Committee or Plan Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "UT": {"select_board": "County Commission, County Council or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "CA": {"select_board": "Board of Supervisors or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Zoning Administrator"},
    "NJ": {"select_board": "Board of County Commissioners, township committee or council", "planning_board": "Planning Board",
           "zoning_board_of_appeals": "Zoning Board of Adjustment"},
    "FL": {"select_board": "Board of County Commissioners or city council",
           "planning_board": "Planning and Zoning Board or Local Planning Agency", "zoning_board_of_appeals": "Board of Adjustment"},
    "MN": {"select_board": "County Board of Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "AZ": {"select_board": "Board of Supervisors or city council", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "IA": {"select_board": "Board of Supervisors or city council", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "KY": {"select_board": "Fiscal Court or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "NV": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "NM": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "OR": {"select_board": "Board of Commissioners, County Court or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "WA": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Hearing Examiner or Board of Adjustment"},
    "CO": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "SC": {"select_board": "County Council or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "LA": {"select_board": "Police Jury, Parish Council or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Adjustment"},
    "CT": {"select_board": "Board of Selectmen, Town Council or city council",
           "planning_board": "Planning and Zoning Commission", "zoning_board_of_appeals": "Zoning Board of Appeals"},
    "NH": {"select_board": "Select Board, Town Council or city council", "planning_board": "Planning Board",
           "zoning_board_of_appeals": "Zoning Board of Adjustment"},
    "ME": {"select_board": "Select Board or Town Council", "planning_board": "Planning Board",
           "zoning_board_of_appeals": "Board of Appeals"},
    "OK": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "TN": {"select_board": "County Commission or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "MO": {"select_board": "County Commission or city council", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "NE": {"select_board": "Board of Commissioners or County Board", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "KS": {"select_board": "Board of County Commissioners or County Commission", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "MT": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Board",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "AL": {"select_board": "County Commission or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Adjustment"},
    "ID": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment or Hearing Examiner"},
    "AR": {"select_board": "Quorum Court or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Adjustment"},
    "WV": {"select_board": "County Commission or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Zoning Appeals"},
    "MS": {"select_board": "Board of Supervisors or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "DE": {"select_board": "Levy Court, County Council or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "ND": {"select_board": "Board of County Commissioners or City Commission", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "WY": {"select_board": "Board of County Commissioners or city council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "VT": {"select_board": "Selectboard", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Development Review Board or Zoning Board of Adjustment"},
    "SD": {"select_board": "Board of County Commissioners or County Commission", "planning_board": "Planning and Zoning Commission",
           "zoning_board_of_appeals": "Board of Adjustment"},
    "HI": {"select_board": "County Council", "planning_board": "Planning Commission",
           "zoning_board_of_appeals": "Board of Variances and Appeals"},
}

# Pennsylvania's home-rule counties with an elected council in place of three commissioners.
PA_COUNTY_COUNCIL = {"Allegheny", "Delaware", "Erie", "Lackawanna", "Lehigh", "Luzerne", "Northampton"}


def board_for_place(key, t):
    """The body a shared key names for one place: a Virginia county's select_board is its Board of Supervisors, an
    Ohio township's planning_board its Zoning Commission. "" when the state's table has nothing to say."""
    st, kind = (t or {}).get("state"), place_kind(t)
    if st not in STATE_BOARD_NAMES:
        return ""
    if key == "select_board":
        if st == "VA":
            return {"county": "Board of Supervisors", "city": "City Council"}.get(kind, "Town Council")
        if st == "MD":
            if kind == "county":
                return "Board of County Commissioners" if md_commissioners(t) else "County Council"
            return "City Council" if kind == "city" else "Town Council"
        if st == "MI":
            return {"city": "City Council", "county": "Board of Commissioners"}.get(kind, "Township Board")
        if st == "OH":
            return {"city": "City Council", "village": "Village Council", "county": "Board of County Commissioners"}.get(kind, "Board of Trustees")
        if st == "GA":
            return {"county": "Board of Commissioners"}.get(kind, "City Council")
        if st == "NC":
            return {"county": "Board of Commissioners"}.get(kind, "Town Council")
        if st == "IN":
            return {"county": "Board of Commissioners", "city": "City Council"}.get(kind, "Town Council")
        if st == "PA":
            if kind == "county":
                return "County Council" if (t.get("county") or "") in PA_COUNTY_COUNCIL else "Board of Commissioners"
            return {"city": "City Council", "township": "Board of Supervisors"}.get(kind, "Borough Council")
        if st == "TX":
            return "Commissioners Court" if kind == "county" else "City Council"
        if st == "IL":
            return {"county": "County Board", "village": "Village Board"}.get(kind, "City Council")
        if st == "WI":
            return {"county": "County Board"}.get(kind, "City Council")
        if st == "UT":
            if kind == "county":
                gov = [l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board"]
                return "County Council" if any("Council" in b for b in gov) else "County Commission"
            return "City Council"
        if st == "CA":
            return "Board of Supervisors" if kind == "county" else "City Council"
        if st == "NJ":
            if kind == "county":
                return "Board of County Commissioners"
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if "Committee" in gov:
                return "Township Committee"
            return {"city": "City Council", "borough": "Borough Council", "township": "Township Council"}.get(kind, "Town Council")
        if st == "FL":
            return "Board of County Commissioners" if kind == "county" else "City Council"
        if st == "MN":
            return "County Board of Commissioners" if kind == "county" else "City Council"
        if st in ("AZ", "IA"):
            return "Board of Supervisors" if kind == "county" else "City Council"
        if st == "KY":
            return "Fiscal Court" if kind == "county" else "City Council"
        if st in ("NV", "NM", "WA", "CO"):
            return "Board of County Commissioners" if kind == "county" else "City Council"
        if st == "SC":
            return "County Council" if kind == "county" else "City Council"
        if st == "LA":
            if kind != "county":
                return "City Council"
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            return "Police Jury" if "Police Jury" in gov else "Parish Council"
        if st == "OR":
            if kind != "county":
                return "City Council"
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            return "County Court" if "County Court" in gov else "Board of Commissioners"
        if st == "OK":
            return "Board of County Commissioners" if kind == "county" else "City Council"
        if st == "TN":
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if kind == "county":
                return "Board of County Commissioners" if "Board of County Commissioners" in gov else "County Commission"
            return "Town Council" if kind == "town" else "City Council"
        if st == "VT":
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            return "Select Board" if "Select Board" in gov else "Selectboard"
        if st in ("SD", "HI"):
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if st == "HI":
                return "County Council"
            if kind != "county":
                return "City Council"
            return "County Commission" if gov.strip() == "County Commission" else "Board of County Commissioners"
        if st in ("MS", "DE", "ND", "WY"):
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if kind == "county":
                if st == "MS":
                    return "Board of Supervisors"
                if st == "DE":
                    return "Levy Court" if "Levy Court" in gov else "County Council"
                if st == "ND" and gov.strip() == "County Commission":
                    return "County Commission"
                return "Board of County Commissioners"
            if st == "ND":
                return "Board of City Commissioners" if "Board of City Commissioners" in gov else "City Commission"
            return "City Council"
        if st in ("MT", "AL", "ID", "AR", "WV"):
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if kind != "county":
                return "Board of Directors" if "Board of Directors" in gov else "City Council"
            return {"MT": "County Commission" if gov.strip() == "County Commission" else "Board of County Commissioners",
                    "AL": "County Commission", "ID": "Board of County Commissioners",
                    "AR": "Quorum Court", "WV": "County Commission"}[st]
        if st == "MO":
            return "County Commission" if kind == "county" else "City Council"
        if st in ("NE", "KS"):
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            if st == "NE":
                return "County Board" if "County Board" in gov else "Board of Commissioners"
            if kind != "county":
                return "City Council"
            return "Board of County Commissioners" if "Board of County Commissioners" in gov else "County Commission"
        if st in ("CT", "NH", "ME"):
            gov = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "select_board")
            for name in ("Board of Mayor and Aldermen", "City Council", "Town Council", "Board of Selectmen", "Select Board"):
                if name in gov:
                    return name
            return "City Council" if kind == "city" else ("Board of Selectmen" if st == "CT" else "Select Board")
    if key == "planning_board":
        if st == "MD" and kind == "county" and (t.get("county") or "") in MD_DISTRICT_COUNCIL:
            return "Planning Board"
        if st == "OH":
            return "Zoning Commission" if kind == "township" else "Planning Commission"
        if st in ("NC", "NJ"):
            return "Planning Board"
        if st == "FL":
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            return "Planning Commission" if "Commission" in pl else "Planning and Zoning Board"
        if st in ("AZ", "IA"):
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            if st == "IA" and kind == "county" and pl.startswith("Zoning Commission"):
                return "Zoning Commission"
            return "Planning Commission" if pl == "Planning Commission" else "Planning and Zoning Commission"
        if st == "IN":
            return "Plan Commission"
        if st in ("NM", "LA"):
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            return "Planning and Zoning Commission" if "Zoning" in pl else "Planning Commission"
        if st == "TX":
            return "Planning and Zoning Commission"
        if st in ("NH", "ME"):
            return "Planning Board"
        if st == "TN":
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            return "Regional Planning Commission" if "Regional" in pl else "Planning Commission"
        if st == "SD":
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            return "Planning and Zoning Commission" if "Zoning" in pl else "Planning Commission"
        if st in ("ND", "WY"):
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            return "Planning and Zoning Commission" if "Zoning" in pl else "Planning Commission"
        if st in ("MT", "AR", "ID"):
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            if "Land Use Board" in pl:
                return "Consolidated Land Use Board"
            if st == "MT" or "Planning Board" in pl:
                return "Planning Board"
            if st == "ID" and "Zoning" in pl:
                return "Planning and Zoning Commission"
            return "Planning Commission"
        if st == "MO":
            pl = " ".join(l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board")
            if "Plan Commission" in pl:
                return "Plan Commission"
            return "Planning and Zoning Commission" if "Zoning" in pl else "Planning Commission"
        if st == "CT":
            pl = [l.get("board") or "" for l in (t.get("listings") or []) if l.get("board_key") == "planning_board"]
            if len(pl) > 1:
                return "Planning Commission and Zoning Commission"
            return "Planning and Zoning Commission" if any("Zoning" in b for b in pl) else "Planning Commission"
        if st == "WI":
            return "Planning and Zoning Committee" if kind == "county" else "Plan Commission"
        return "Planning Commission"
    if key == "zoning_board_of_appeals":
        if st == "FL" and any("Hearing Examiner" in (l.get("board") or "") for l in (t.get("listings") or [])
                               if l.get("board_key") == key):
            return "Hearing Examiner"
        if st == "WA" and any("Hearing Examiner" in (l.get("board") or "") for l in (t.get("listings") or [])
                               if l.get("board_key") == key):
            return "Hearing Examiner"
        return {"VA": "Board of Zoning Appeals", "MD": "Board of Appeals", "MI": "Zoning Board of Appeals",
                "OH": "Board of Zoning Appeals", "GA": "Board of Zoning Appeals",
                "NC": "Board of Adjustment", "IN": "Board of Zoning Appeals", "PA": "Zoning Hearing Board",
                "TX": "Zoning Board of Adjustment", "IL": "Zoning Board of Appeals", "WI": "Board of Adjustment",
                "UT": "Board of Adjustment", "CA": "Zoning Administrator", "NJ": "Zoning Board of Adjustment",
                "FL": "Board of Adjustment", "MN": "Board of Adjustment", "AZ": "Board of Adjustment",
                "IA": "Board of Adjustment", "KY": "Board of Adjustment", "NV": "Board of Adjustment",
                "NM": "Board of Adjustment", "OR": "Board of Adjustment", "WA": "Board of Adjustment",
                "CO": "Board of Adjustment", "SC": "Board of Zoning Appeals",
                "LA": "Board of Zoning Adjustment", "CT": "Zoning Board of Appeals",
                "NH": "Zoning Board of Adjustment", "OK": "Board of Adjustment",
                "NE": "Board of Adjustment", "KS": "Board of Zoning Appeals",
                "AL": "Board of Zoning Adjustment", "AR": "Board of Zoning Adjustment", "WV": "Board of Zoning Appeals",
                "MS": "Board of Adjustment", "DE": "Board of Adjustment", "ND": "Board of Adjustment", "WY": "Board of Adjustment",
                "SD": "Board of Adjustment", "HI": "Board of Variances and Appeals",
                "VT": next((n for n in ("Development Review Board", "Zoning Board of Adjustment", "Board of Adjustment")
                            if any(n in (l.get("board") or "") for l in (t.get("listings") or []) if l.get("board_key") == key)),
                           "Development Review Board"),
                "MT": ("Zoning Board of Adjustment" if any("Zoning Board of Adjustment" in (l.get("board") or "") for l in (t.get("listings") or [])
                                                       if l.get("board_key") == key) else "Board of Adjustment"),
                "ID": ("Hearing Examiner" if any("Hearing Examiner" in (l.get("board") or "") for l in (t.get("listings") or [])
                                                 if l.get("board_key") == key) else "Board of Adjustment"),
                "MO": ("Board of Zoning Adjustment" if any("Zoning Adjustment" in (l.get("board") or "") for l in (t.get("listings") or [])
                                                       if l.get("board_key") == key) else "Board of Adjustment"),
                "TN": ("Board of Adjustment" if any("Board of Adjustment" in (l.get("board") or "") for l in (t.get("listings") or [])
                                                    if l.get("board_key") == key) else "Board of Zoning Appeals"),
                "ME": ("Zoning Board of Appeals" if any("Zoning" in (l.get("board") or "") for l in (t.get("listings") or [])
                                                        if l.get("board_key") == key) else "Board of Appeals")}[st]
    return ""


def board_name(key, state=None):
    """The label for a board key: the state's table where one exists, else the shared label."""
    return (STATE_BOARD_NAMES.get(state) or {}).get(key) or BOARD_NAMES.get(key, key)


# Topic names where a state's law gives the subject another name. Massachusetts, New York and Rhode Island keep
# TOPIC_LABELS; the consolidated permit (225 CMR 29) is Massachusetts law.
STATE_TOPIC_LABELS = {st: {"clean_energy_siting": "Energy facility permits and siting"} for st in KIND_STATES}
STATE_TOPIC_PHRASES = {st: {"clean_energy_siting": ("energy facility permits", True)} for st in KIND_STATES}


def topic_label(key, state=None):
    return (STATE_TOPIC_LABELS.get(state) or {}).get(key) or TOPIC_LABELS.get(key, key)


# Hits about something else (a PFAS moratorium, a utility's pole petition, a general-ordinance amendment) are the
# engine's call, so the pages and hits_current.json agree: watch351.keywords.off_subject.
sys.path.insert(0, str(ROOT / "crawler"))
from watch351.keywords import off_subject  # noqa: E402


def load(name, default):
    path = DATA / name
    return json.loads(path.read_text()) if path.exists() else default


def slugify(name):
    name = re.sub(r"[().]", "", name)  # "Fairfield Township (Lenawee County)" and "St. Armand" lose the marks in their addresses
    return re.sub(r"\s+", "-", name.lower().replace("'", "").replace("’", ""))


def town_path(state, town):
    return f"/{state.lower()}/{slugify(town)}"


def alerts_url(town_id=None, topics=None):
    params = []
    if town_id:
        params.append("town=" + quote(town_id, safe=""))
    if topics:
        params.append("topic=" + quote(",".join(topics), safe=","))
    return "/watch" + ("?" + "&".join(params) if params else "")


def status_group(item):
    if item.get("action") == "Consolidated permit":
        return "info"
    for group, (statuses, _) in STATUS_GROUPS.items():
        if item.get("status") in statuses:
            return group
    return "pending"


def fmt_date(value):
    if not value:
        return ""
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except ValueError:
        return escape(value)


def plural(n, word, many=None):
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def join_and(parts):
    parts = [p for p in parts if p]
    if len(parts) < 3:
        return " and ".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def median(values):
    values = sorted(values)
    return values[len(values) // 2] if values else 0


def pct(x):
    return f"{x * 100:.0f}%"


def today_et():
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def sources_html(sources):
    links = "".join(
        f'<li><a href="{e(s["url"])}" rel="nofollow noopener" target="_blank">{e(s["title"])}</a></li>'
        for s in sources
        if s.get("url")
    )
    return f'<ul class="sources">{links}</ul>' if links else ""


def outcome_class(outcome):
    o = (outcome or "").lower()
    if o.startswith("disapproved") or "upheld" in o:
        return "active"
    if o == "approved in part":
        return "pending"
    if o.startswith("approved") or "annulled" in o or "vacated" in o or "enforced" in o or "protected" in o:
        return "cleared"
    return "info"


PLAIN_AG = [
    (r"\s*\(latest found\)", ""),
    (r"\(Exact date not printed in the copy reviewed; it was reported ([^)]+?)\.?\)", r"(Reported \1.)"),
    (r"is not named in the AG's citation and was not verified here", "isn’t named in the Attorney General’s citation"),
    (r"locally regulated commercial battery energy storage systems \(LRC-BESS\)", "locally regulated commercial battery storage"),
    (r"\bLRC-BESS\b", "commercial battery storage"),
    (r"clean energy \(SCEI incl\. BESS\)", "small clean energy projects, including battery storage"),
    (r"\bSCEIF?\b", "small clean energy projects"),
    (r"\bBESS\b", "battery storage"),
    (r"\bAG's\b|\bAG’s\b", "Attorney General’s"),
    (r"\bAG\b", "Attorney General"),
    (r"\bDOER's\b|\bDOER’s\b", "the state energy department’s"),
    (r"\bDOER\b", "the state energy department"),
    (r"\bSJC\b", "Supreme Judicial Court"),
    (r"\bEFSB\b", "Siting Board"),
    (r"\bZBA\b", "Zoning Board of Appeals"),
    (r"constructively approved", "treated as approved"),
    (r"\bmoratoria\b", "moratoriums"),
    (r"\bMoratoria\b", "Moratoriums"),
    (r"(\d{4}) ATM\b", r"\1 Annual Town Meeting"),
    (r"(\d{4}) STM\b", r"\1 Special Town Meeting"),
    (r"\bATM\b", "Annual Town Meeting"),
    (r"\bSTM\b", "Special Town Meeting"),
    (r"\bs\. 3\b", "§ 3"),
    (r"Found by the (?:351 Watch|Agenda Ahead|AgendaPing) agenda scan\.", "From the town’s posted agenda."),
    (r"\bSept\.?(?=\s\d)", "Sep"),
    (r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.(?=\s\d)", r"\1"),
    (r"Seen on the town’s posted agenda\.", "From the town’s posted agenda."),
]


def plain_ag(text):
    """Research notes in the rulings data, in plain words: no working notes, abbreviations spelled out."""
    t = text or ""
    for pat, sub in PLAIN_AG:
        t = re.sub(pat, sub, t)
    # A spelled-out name that replaced an abbreviation at the start of a sentence keeps the capital.
    return re.sub(r"(^|[.!?]\s+)the (state energy department|Attorney General)", lambda m: f"{m.group(1)}The {m.group(2)}", t)


def first_up(text):
    return text[:1].upper() + text[1:] if text else text


def ag_town(name):
    return re.sub(r"\s*\((city|town)\)$", "", name or "").strip()


def ag_articles(r):
    return max(1, r.get("article", "").count(" and ") + 1)  # "Articles 26 and 27" counts 2


class Ctx:
    """Everything the pages are rendered from."""

    def __init__(self):
        self.today = today_et()
        # PDF page of each hit's snippet (tools/hit_pages.py, run where the crawl runs): agenda links open at #page=N
        self.hit_pages = load("hit_pages.json", {}).get("pages", {})
        self.tracker = load("tracker.json", {"generated": date.today().isoformat(), "framework": [], "items": []})
        for item in self.tracker.get("items", []):  # summaries written under the old product name
            item["summary"] = plain_ag((item.get("summary") or "").replace("351 Watch", SITE_NAME))
            for k in ("action", "status", "topic", "date_label"):
                item[k] = plain_ag(item.get(k) or "")
        for f in self.tracker.get("framework", []):
            f["title"] = plain_ag(f.get("title") or "")
            f["summary"] = plain_ag(f.get("summary") or "")
        self.census = load("ma_census_summary.json", {})
        self.leadtime = load("leadtime_ma_all.json", {})
        self.ag = load("ag_decisions.json", [])
        POSTED_LETTERS.update(r["letter_url"] for r in self.ag
                              if r.get("letter_url") and "copy of the letter the town posted" in (r.get("portal_document_name") or ""))
        for r in self.ag:
            for k in ("summary", "article", "outcome", "technology", "bylaw_type", "legal_basis"):
                if isinstance(r.get(k), str):
                    r[k] = plain_ag(r[k])
            if (r.get("town") or "").startswith("Not named"):
                r["town"] = "Town not named in the ruling"
        self.health = load_health()
        all_towns = load_towns()
        self.hits_doc = load_hits({t["id"]: t for t in all_towns})
        # A state is published (town pages, alert picker, API validation) once the daily
        # engine includes it in hits_current.json; town configs for pilot states stay private.
        published = set(self.hits_doc.get("states") or []) | {"MA"}
        if os.environ.get("SITE_STATES"):
            published &= {s.strip().upper() for s in os.environ["SITE_STATES"].split(",")} | {"MA"}
        self.states = sorted(published, key=lambda s: (s != "MA", s))
        self.towns = [t for t in all_towns if t["state"] in self.states]
        self.town_by_id = {t["id"]: t for t in self.towns}
        CITIES.update(t["id"] for t in self.towns if t.get("kind") == "city")
        PLACES.update({t["id"]: t for t in all_towns})
        # The kinds of place on the site. While every row is a town or city the shared copy says "town"; once a
        # county is published it says "town or county" and counts "places".
        self.kinds = {place_kind(t) for t in self.towns}
        self.has_counties = "county" in self.kinds
        self.place_word = "place" if self.has_counties else "town"
        self.box_label = "Type your town or county" if self.has_counties else "Type your town"
        REP_TM.update(t["id"] for t in self.towns if t.get("legislative_body") == "Representative Town Meeting")
        for item in self.tracker.get("items", []):
            if f"{item.get('state', 'MA')}:{item['town']}" in CITIES:
                item["action"] = re.sub(r"\b[Bb]ylaw\b", "ordinance", item["action"])
                item["summary"] = item["summary"].replace("From the town’s posted agenda.", "From the city’s posted agenda.")
        # Decision letters: when one case number has several letters (Carver 10941: battery storage on
        # Nov 10, 2023, solar on Nov 13), each letter is named by its subject.
        by_case = defaultdict(set)
        for r in self.ag:
            if r.get("case_number"):
                by_case[str(r["case_number"])].add(r.get("portal_document_name") or "")
        for r in self.ag:
            names = by_case.get(str(r.get("case_number") or ""), set())
            subject = (r.get("portal_document_name") or "").rsplit(" - ", 1)[-1].strip()
            # a note the data carries ("revised letter") stands when the case has one letter
            if len(names) > 1 and subject and not subject[0].isdigit() and subject.lower() not in ("letter", "decision") \
                    and ag_town(r.get("town") or "").lower() not in subject.lower():
                r["letter_note"] = f" ({subject.lower()} letter)"
            elif len(names) > 1 and r.get("decision_date"):
                r["letter_note"] = f" (letter dated {fmt_date(r['decision_date'])})"
            else:
                r["letter_note"] = r.get("letter_note") or ""
        self.hits = [h for h in self.hits_doc["hits"] if h.get("state", "MA") in self.states and not off_subject(h)]
        # A warrant read twice, once with its date and once without: the undated twin is dropped.
        dated = {(h["state"], h["town"], quote_key(h.get("snippet") or "")[:80]) for h in self.hits
                 if h.get("board_key") == "town_meeting" and h.get("meeting_date")}
        self.hits = [h for h in self.hits if not (h.get("board_key") == "town_meeting" and not h.get("meeting_date")
                                                  and (h["state"], h["town"], quote_key(h.get("snippet") or "")[:80]) in dated)]
        TODAY[0] = self.today
        self.tr_inputs = TR.load_inputs(str(DATA))
        TR_INPUTS[0] = self.tr_inputs
        for r in self.ag:
            AG_BY_TOWN.setdefault(f"MA:{ag_town(r.get('town'))}", []).append(r)
        today_d = date.fromisoformat(self.today)
        for h in self.hits:
            try:
                a = TR.analyze_hit(h, self.tr_inputs, today_d)
            except Exception:  # an item the classifier can't place keeps the rule-based sentence
                continue
            a["_state"] = h["state"]  # the reading's wording for a subject depends on the state's law
            ANALYSIS[h["id"]] = a
            if not h.get("meeting_date") and a.get("date_source") == "warrant" and a.get("date"):
                h["meeting_date"] = a["date"].isoformat()  # read from the warrant, as Trending does
        # Minutes of an earlier meeting printed in an agenda packet aren't agenda items. A Town Meeting warrant is
        # never minutes, even when an article names the committee meeting before it (Auburn's Article 20).
        self.hits = [h for h in self.hits if (ANALYSIS.get(h["id"]) or {}).get("action") != "minutes"
                     or h.get("board_key") == "town_meeting"]
        # An invoice list ("Cushman Road Solar, Invoice 17974, $1,325.00") or a page's download list ("...packet.pdf
        # PDF 9.8MB Download") names a subject without putting anything on the agenda.
        self.hits = [h for h in self.hits if not JUNK_ITEM.search(" ".join(((ANALYSIS.get(h["id"]) or {}).get("item") or h.get("snippet") or "").split()))]
        # A warrant dated from its own text, older than the hits window, is an old warrant the town's site
        # still lists (Whately's 2012 to 2019 warrants), not an item for these pages.
        win_start = (self.hits_doc.get("window") or {}).get("start") or ""
        self.hits = [h for h in self.hits if not (win_start and (ANALYSIS.get(h["id"]) or {}).get("date_source") == "warrant"
                                                  and (h.get("meeting_date") or "") < win_start)]
        # Written briefs: only those the verifier passed, checked again here against the agenda text, so
        # nothing unverified renders.
        self.briefs_dropped = 0
        hit_by_id = {h["id"]: h for h in self.hits}
        town_dates = defaultdict(set)
        for st, town, _, d in self.tr_inputs.get("history") or []:
            if d:
                town_dates[f"{st}:{town}"].add(d.isoformat())
        for tid, held in BR.search_dates(str(DATA)).items():  # every agenda we hold, with or without items
            town_dates[tid].update(held)
        for bid, b in BR.load_briefs(str(DATA), verified_only=True).items():
            h = hit_by_id.get(bid)
            if not h:
                continue
            doc = (self.tr_inputs.get("docs") or {}).get(h["source_url"]) or {}
            wrong_doc = bool(b.get("source_url")) and b["source_url"] != h["source_url"]
            year = int(h["meeting_date"][:4]) if h.get("meeting_date") else None
            if wrong_doc or BR.verify(b, doc.get("text") or "", town_dates.get(f"{h['state']}:{h['town']}", set()), year):
                self.briefs_dropped += 1
                continue
            BRIEFS[bid] = moratorium_word(b)
        # A writer's "(not a solar item)" is honest, but a reader doesn't need the item at all: it goes with the
        # off-subject hits (the CSV and the copied week already left it out).
        self.hits = [h for h in self.hits if not OFF_ITEM.search((BRIEFS.get(h["id"]) or {}).get("line") or "")]
        for h in self.hits:  # a Town Meeting warrant a town posts under its Select Board listing is a Town Meeting
            if h.get("board_key") != "town_meeting" and TM_WARRANT_DOC.search(h.get("document_title") or ""):
                h["board"], h["board_key"] = "Town Meeting", "town_meeting"
        for h in self.hits:
            h["topics"] = item_topics(h)
        # The meeting date of each document, also for warrants dated from their own text (as Trending does).
        self.doc_dates = {}
        for h in self.hits:
            if h.get("meeting_date"):
                self.doc_dates.setdefault(h["source_url"], h["meeting_date"][:10])
        self.hits_by_town = defaultdict(list)
        for h in self.hits:
            self.hits_by_town[f"{h['state']}:{h['town']}"].append(h)
        # Items from meetings before the hits window (data/state/hits_archive), for a town page's last 12 months.
        self.archive_by_town = defaultdict(list)
        year_ago = (date.fromisoformat(self.today) - timedelta(days=365)).isoformat()
        seen_ids = {h["id"] for h in self.hits}
        for path in sorted((DATA / "state" / "hits_archive").glob("*.jsonl")):
            for line in path.open():
                if not line.strip():
                    continue
                h = json.loads(line)
                d = (h.get("meeting_date") or "")[:10]
                if (h["id"] in seen_ids or not d or d < year_ago or d >= self.today
                        or h.get("state", "MA") not in self.states or off_subject(h)):
                    continue
                seen_ids.add(h["id"])
                h["topics"] = item_topics(h)
                self.archive_by_town[f"{h['state']}:{h['town']}"].append(h)
        self.tracker_by_town = defaultdict(list)
        for i in self.tracker.get("items", []):
            self.tracker_by_town[f"{i.get('state', 'MA')}:{i['town']}"].append(i)
        self.ag_by_town = defaultdict(list)
        for r in self.ag:
            self.ag_by_town[f"MA:{ag_town(r.get('town'))}"].append(r)
        window = self.hits_doc.get("window") or {}
        self.window = (window.get("start"), window.get("end"))
        self.checked = fmt_date((self.hits_doc.get("generated") or self.today)[:10])
        self.checked_day = datetime.strptime((self.hits_doc.get("generated") or self.today)[:10], "%Y-%m-%d").strftime("%a %b %-d")
        generated = datetime.fromisoformat((self.hits_doc.get("generated") or f"{self.today}T12:00:00+00:00").replace("Z", "+00:00"))
        self.new_since = (generated - timedelta(hours=48)).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S")
        self.first_sweep = {}
        self.older = {}  # (state, town) -> snippets of items seen before the "new" window, so a re-posted item isn't "New"
        for h in self.hits:
            if h.get("first_seen") and (h["state"] not in self.first_sweep or h["first_seen"] < self.first_sweep[h["state"]]):
                self.first_sweep[h["state"]] = h["first_seen"]
            if (h.get("first_seen") or "") < self.new_since:
                self.older.setdefault((h["state"], h["town"]), []).append(h.get("snippet") or "")
        # The top of each agenda (for the meeting's time and place) and every agenda we have, by town
        # (for which boards have posted their next agenda).
        self.headers = {}
        for path in sorted((DATA / "search").glob("*/*.jsonl")):
            for line in path.open():
                d = json.loads(line)
                if d.get("url"):
                    self.headers[d["url"]] = (d.get("text") or "")[:1500]
        self.docs_by_town = defaultdict(list)
        for path in sorted((DATA / "state" / "docs").glob("*/*.jsonl")):
            for line in path.open():
                d = json.loads(line)
                if d.get("town") and d.get("state"):
                    self.docs_by_town[f"{d['state']}:{d['town']}"].append(d)
        points = {}
        if (GEO / "town_points.json").exists():
            points = json.loads((GEO / "town_points.json").read_text()).get("points", {})
        self.points = {k: v for k, v in points.items() if k in self.town_by_id}
        # Towns with solar, battery, data-center, moratorium or permit-rule items on upcoming agendas.
        self.hot = {f"{h['state']}:{h['town']}" for h in self.hits if self.is_upcoming(h) and HERO_TOPICS & set(h.get("topics", []))}
        self.maps = {g: DotMap(self, g) for g in MAP_GROUPS if any(s in self.states for s in MAP_GROUPS[g])}
        # Towns that share a border, {"MA:Carver": ["MA:Plymouth", ...]}, when another step has built it.
        # Free alerts cover a town plus these neighbors; without the file, town pages list the nearest towns.
        self.neighbors = {}
        for path in (DATA / "neighbors.json", SITE / "data" / "neighbors.json"):
            if path.exists():
                doc = json.loads(path.read_text())
                self.neighbors = {k: [n for n in v if n in self.town_by_id] for k, v in doc.items() if isinstance(v, list)}
                break

    def is_upcoming(self, h):
        return bool(h.get("meeting_date")) and h["meeting_date"] >= self.today

    def places(self, n):
        """"12 towns", or "12 places" once counties and townships are on the site."""
        return plural(n, self.place_word)

    def known_posting(self, state, found, meeting_date):
        start = self.first_sweep.get(state)
        if not (found and start):
            return False
        after = datetime.fromisoformat(start.replace("Z", "+00:00")) + timedelta(hours=24)
        if datetime.fromisoformat(found.replace("Z", "+00:00")) <= after:
            return False
        return not meeting_date or found[:10] <= meeting_date[:10]

    def is_new(self, h):
        """First seen in the 48 hours before this data was generated, and not by a state's first sweep
        (a day after its first finding: everything the first sweep finds was already there)."""
        seen = h.get("first_seen") or ""
        start = self.first_sweep.get(h["state"])
        if not (seen and start) or seen < self.new_since:
            return False
        after = datetime.fromisoformat(start.replace("Z", "+00:00")) + timedelta(hours=24)
        if datetime.fromisoformat(seen.replace("Z", "+00:00")) <= after:
            return False
        # "New" means new to the town: a hearing continued from last month, or an agenda the town re-posted, is not
        return not overlaps(h.get("snippet") or "", self.older.get((h["state"], h["town"]), []))

    def town_link(self, state, town, cls=""):
        c = f' class="{cls}"' if cls else ""
        if f"{state}:{town}" in self.town_by_id:
            return f'<a{c} href="{town_path(state, town)}">{e(town)}</a>'
        return e(town)

    def region(self):
        names = [STATE_NAMES.get(s, s) for s in self.states]
        return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"

    def window_text(self):
        start, end = self.window
        return f"meetings from {fmt_date(start)} to {fmt_date(end)}" if start and end else "the current window"

    def coverage(self):
        """[(state, towns read daily, towns listed)] for each published state."""
        out = []
        for s in self.states:
            towns = [t for t in self.towns if t["state"] == s]
            listed = (self.hits_doc.get("towns_monitored") or {}).get(s) if s == "MA" else None
            out.append((s, listed or sum(1 for t in towns if t["monitored"]), len(towns)))
        return out

    def coverage_text(self):
        return join_and(f"{'all ' + str(n) if m == n else f'{m} of {n}'} in {STATE_NAMES.get(s, s)}"
                        for s, m, n in self.coverage())

    def ahead_median(self):
        """Median days between first sighting and the meeting, for items whose meeting is still ahead."""
        return median(h["days_before_meeting"] for h in self.hits
                      if self.is_upcoming(h) and isinstance(h.get("days_before_meeting"), (int, float)))


def load_towns():
    """Rows from every data/towns_*.json (state defaults to MA), normalized for the pages."""
    rows, seen = [], set()
    for path in sorted(DATA.glob("towns_*.json")):
        doc = json.loads(path.read_text())
        towns = doc.get("towns", []) if isinstance(doc, dict) else doc
        for t in towns:
            if not isinstance(t, dict) or not t.get("town"):
                continue
            state = (t.get("state") or "MA").upper()
            tid = f"{state}:{t['town']}"
            if tid in seen:
                continue
            seen.add(tid)
            rows.append({
                **t,
                "state": state,
                "id": tid,
                "slug": slugify(t["town"]),
                "monitored": bool(t.get("automated")),
                "pop": t.get("pop_2024_est") or t.get("pop_2020") or 0,
            })
    return sorted(rows, key=lambda t: (t["state"] != "MA", t["state"], t["town"]))


def load_hits(town_by_id):
    """data/hits_current.json, or the older MA snapshot normalized to the same contract."""
    doc = load("hits_current.json", None)
    if doc is None:
        old = load("agenda_hits_ma_all.json", None) or load("agenda_hits.json", {"hits": []})
        import hashlib
        hits = []
        for h in old.get("hits", []):
            town = town_by_id.get(f"MA:{h['town']}", {})
            hid = hashlib.sha1(f"{h['source_url']}|{h.get('snippet', '')}".encode()).hexdigest()[:12]
            hits.append({**h, "id": hid, "state": "MA", "county": town.get("county"), "source": "agenda"})
        doc = {"generated": old.get("generated"), "window": old.get("window"), "states": ["MA"],
               "towns_monitored": {"MA": old.get("towns_automated", 0)}, "hits": hits}
    doc.setdefault("hits", [])
    # SITE_EXTRA_HITS=path[,path]: a preview build merges a test run's hits (a state under test) into the page
    # data. ops/daily.sh never sets it; the published site reads hits_current.json alone.
    for extra in filter(None, (os.environ.get("SITE_EXTRA_HITS") or "").split(",")):
        more = json.loads(Path(extra).read_text())
        seen = {h["id"] for h in doc["hits"]}
        doc["hits"] += [h for h in more.get("hits", []) if h.get("id") not in seen]
        doc["states"] = sorted(set(doc.get("states") or []) | set(more.get("states") or []))
        doc.setdefault("towns_monitored", {}).update(more.get("towns_monitored") or {})
    return doc


def load_health():
    """data/state/town_health.json: {"MA:Town": {"last_success": iso, "status": ..., ...}} (optional)."""
    doc = load("state/town_health.json", None)
    if not isinstance(doc, dict):
        return None
    return {k: v for k, v in doc.items() if isinstance(v, dict)}


# ---------------------------------------------------------------- dot maps
# One dot per town at its Census centroid. Massachusetts and Rhode Island share a map (they touch);
# New York has its own. Purple dots are towns with solar, battery, data-center, moratorium or
# permit-rule items on upcoming agendas.

MAP_GROUPS = {"ma-ri": ("MA", "RI"), "ny": ("NY",), "va-md": ("VA", "MD"), "mi-oh": ("MI", "OH")}
MAP_WIDTH = 640
MAP_COLORS = {"light": {"land": "#eef1ed", "dot": "#a9b3ac", "hot": "#7a2c80"},
              "dark": {"land": "#1d2421", "dot": "#56625b", "hot": "#d59bdc"}}


def map_group(state):
    return next((g for g, states in MAP_GROUPS.items() if state in states), None)


class DotMap:
    def __init__(self, ctx, group):
        self.group = group
        self.states = [s for s in MAP_GROUPS[group] if s in ctx.states]
        pts = {k: v for k, v in ctx.points.items() if k.split(":", 1)[0] in self.states}
        self.ok = len(pts) > 2
        if not self.ok:
            self.xy, self.w, self.h, self.r = {}, MAP_WIDTH, 1, 1
            return
        lats = [v[0] for v in pts.values()]
        lons = [v[1] for v in pts.values()]
        k = math.cos(math.radians((min(lats) + max(lats)) / 2))
        pad = 14
        scale = (MAP_WIDTH - 2 * pad) / ((max(lons) - min(lons)) * k)
        self.w = MAP_WIDTH
        self.h = round((max(lats) - min(lats)) * scale + 2 * pad)
        self.xy = {tid: (round(pad + (lo - min(lons)) * k * scale, 1), round(pad + (max(lats) - la) * scale, 1))
                   for tid, (la, lo) in pts.items()}
        self.r = 4.4 if len(pts) > 150 else 6
        self.km_per_unit = 111.0 / scale  # degrees of latitude to km, per viewBox unit

    def name(self):
        return join_and(STATE_NAMES[s] for s in self.states)

    def svg(self, ctx, links="hot", cls="dotmap"):
        """Inline map. links: 'hot' links purple dots only, 'all' links every dot. The map is
        hidden from screen readers; the page lists the same towns as text."""
        parts = []
        for tid, (x, y) in sorted(self.xy.items(), key=lambda kv: kv[0] in ctx.hot):
            hot = tid in ctx.hot
            state, town = tid.split(":", 1)
            dot = f'<circle class="dot{" hot" if hot else ""}" cx="{x}" cy="{y}" r="{self.r}"><title>{e(town)}, {state}</title></circle>'
            if links == "all" or (links == "hot" and hot):
                dot = f'<a href="{town_path(state, town)}" tabindex="-1">{dot}</a>'
            parts.append(dot)
        return (f'<svg class="{cls}" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}" '
                f'aria-hidden="true" focusable="false">{"".join(parts)}</svg>')

    def file_svg(self, ctx, theme):
        """Standalone map image (presentation attributes only, so it renders under the CSP)."""
        c = MAP_COLORS[theme]
        dots = "".join(f'<circle cx="{x}" cy="{y}" r="{self.r * 0.8:.1f}" fill="{c["hot"] if tid in ctx.hot else c["dot"]}"/>'
                       for tid, (x, y) in sorted(self.xy.items(), key=lambda kv: kv[0] in ctx.hot))
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}">'
                f'<rect width="100%" height="100%" fill="{c["land"]}"/>{dots}</svg>\n')

    def nearby(self, ctx, tid, n=8):
        if tid not in self.xy:
            return []
        x0, y0 = self.xy[tid]
        dist = sorted(((math.hypot(x - x0, y - y0), other) for other, (x, y) in self.xy.items() if other != tid))
        return [(other, d * self.km_per_unit) for d, other in dist[:n]]


# ---------------------------------------------------------------- shared markup

# Who makes the site, for the home page, /about and the footer. Fill in what you want public; blank parts are left out.
OWNER_NAME = ""      # e.g. "Sam Lee"
OWNER_TOWN = ""      # e.g. "Carver, Massachusetts"
OWNER_EMAIL = ""     # e.g. "hello@agendaahead.com"; the contact form works without it


def who_makes_this_html(ctx):
    """One paragraph: a person, a place, why, that nobody pays for it, how to reach them, and that a program writes
    the sentences. Only the parts the owner has filled in are said."""
    who = f"{OWNER_NAME} in {OWNER_TOWN}" if OWNER_NAME and OWNER_TOWN else (OWNER_NAME or ("one person in " + OWNER_TOWN if OWNER_TOWN else "one person"))
    reach = (f'write to <a href="mailto:{e(OWNER_EMAIL)}">{e(OWNER_EMAIL)}</a> or use the <a href="/contact">contact page</a>' if OWNER_EMAIL
             else 'use the <a href="/contact">contact page</a>')
    return (f'<p>{e(SITE_NAME)} is made by {e(who)}, not by a company or a town, and no town or company pays for it. '
            f'It exists because the agendas that decide these things are posted as PDFs a few days before each meeting, '
            f'and most people find out after the vote. A program reads the agendas every morning and writes each sentence '
            f'from them; the link under a sentence is its source. If a sentence is wrong, {reach} and we’ll fix it and say so. '
            f'<a href="/about">More about who makes this</a>.</p>')


def updated_line(ctx):
    """"Updated Mon Nov 2, 2026, 7:03 am Eastern." for the footer of every page, or an honest amber line when the
    morning's reading is more than a day old."""
    iso = ctx.hits_doc.get("generated") or ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except (ValueError, AttributeError):
        return ""
    when = f"{dt.strftime('%a %b')} {dt.day}, {dt.year}, {dt.strftime('%-I:%M %p').lower()} Eastern"
    now = datetime.now(ZoneInfo("America/New_York"))
    if (now - dt).total_seconds() > 26 * 3600:
        return f'<span class="stale">We haven’t been able to check the agendas since {e(when)}.</span>'
    return f"Updated {e(when)}."


NAV = [  # the menu under the header
    ("/upcoming", "Coming up"),
    ("/towns", "Places"),
    ("/search", "Search"),
    ("/watch", "Follow"),
    ("/teams", "For teams"),
]
# The states in the order the site names them: the first three, then the Nov 2026 wave.
STATE_ORDER = ["MA", "NY", "RI", "VA", "MD", "MI", "OH", "GA", "NC", "IN", "PA", "TX", "IL", "WI", "UT", "CA", "NJ", "FL", "MN", "AZ", "IA", "KY", "NV", "NM", "OR", "WA", "CO", "SC", "LA", "CT", "NH", "ME", "OK", "TN", "MO", "NE", "KS", "MT", "AL", "ID", "AR", "WV", "MS", "DE", "ND", "WY", "VT", "SD", "HI"]
# The favicon: a black square with a white A. site/favicon.ico and site/apple-touch-icon.png draw the same
# (tools/icons.py), and tools/og_image.py uses the same type and colours for the share image.
# The mark: three agenda lines and an amber arrow (ahead), on the brand teal. site/favicon.ico and
# site/apple-touch-icon.png draw the same (tools/icons.py).
BRAND = "#0b5d63"
MARK_SVG = ('<svg viewBox="0 0 32 32" aria-hidden="true" focusable="false"><rect width="32" height="32" rx="8" fill="#0b5d63"/>'
            '<path d="M8.5 10h10M8.5 16h13M8.5 22h6.5" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>'
            '<path d="M19.5 19l4.5 3-4.5 3" fill="none" stroke="#f5b301" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>')
FAVICON = ("data:image/svg+xml," + MARK_SVG.replace(' aria-hidden="true" focusable="false"', ' xmlns="http://www.w3.org/2000/svg"')
           .replace("<", "%3C").replace(">", "%3E").replace("#", "%23").replace('"', "'"))


def states_in_order(ctx):
    return sorted(ctx.states, key=lambda s: STATE_ORDER.index(s) if s in STATE_ORDER else 99)


def nav_section(path):
    """Which menu entry a page belongs to (it stays marked on every page below it)."""
    path = path or ""
    if path in ("/upcoming", "/trending") or path.startswith("/topics"):
        return "/upcoming"
    if path == "/towns" or re.fullmatch(r"/[a-z]{2}(?:/.+)?", path) or path.startswith("/m/"):
        return "/towns"
    if path in ("/watch", "/w", "/alerts-for-groups"):
        return "/watch"
    if path == "/pricing":
        return "/teams"
    return path


def gloss_once(body):
    """Explain "moratorium" once per page: the first "(a moratorium)" stays, later ones go."""
    gloss = " (a moratorium)"
    first = body.find(gloss)
    if first < 0:
        return body
    cut = first + len(gloss)
    return body[:cut] + body[cut:].replace(gloss, "")


def page_kind(path):
    """home, list, state, town, meeting or page: the body class the stylesheet shapes each kind of page by."""
    p = path or "/"
    if p == "/":
        return "home"
    if p.startswith("/m/"):
        return "meeting"
    if re.match(r"^/[a-z]{2}$", p) and p[1:3].upper() in STATE_NAMES:
        return "state"
    if re.match(r"^/[a-z]{2}/[^/]+$", p) and p[1:3].upper() in STATE_NAMES:
        return "town"
    if p in ("/upcoming", "/trending") or p.startswith("/topics/"):
        return "list"
    return "page"


def long_date(iso):
    """"Monday, November 2, 2026" for the masthead."""
    d = datetime.strptime(iso[:10], "%Y-%m-%d")
    return d.strftime("%A, %B %-d, %Y")


def footer_html(ctx):
    """Four columns (the name and what it is, agendas, for companies, about) and a base line."""
    cols = [
        ("Agendas", [("/upcoming", "Coming up"), ("/towns", "Places"), ("/topics", "Topics"), ("/search", "Search"), ("/watch", "Free alerts")]),
        ("For companies", [("/teams", "For teams"), ("/pricing", "Prices"), ("/pricing#feed", "Data feed"), ("/contact#contact-form", "Talk to us")]),
        ("About", [("/how-it-works", "How it works"), ("/how-it-works#coverage", "Coverage"), ("/about", "About"), ("/privacy", "Privacy"), ("/contact", "Contact")]),
    ]
    col_html = "".join(f'<div><h2>{e(h)}</h2><ul>' + "".join(f'<li><a href="{u}">{e(t)}</a></li>' for u, t in links) + "</ul></div>"
                       for h, links in cols)
    year = (ctx.today or "2026")[:4]
    return f"""<footer class="footer"><div class="width">
<div class="footer-grid">
<div class="footer-brand"><a class="header-name" href="/">{MARK_SVG}<span>{e(SITE_NAME)}</span></a>
<p>Town and county agendas, read every morning, so you know what is up for a vote before the meeting.</p>
{f'<p class="small">{updated_line(ctx)}</p>' if getattr(ctx, "hits_doc", None) else ""}</div>
{col_html}
</div>
<div class="footer-base"><span>© {year} {e(SITE_NAME)}. Not a government website.</span><span>Agenda text is quoted from public records, with a link to each source.</span></div>
</div></footer>"""


def page(ctx, title, description, body, path, scripts=(), noindex=False, head="", og_title=None, source=""):
    """Every page: the black bar with the name, the menu, the content, and a footer that says only what the site
    is not (GOV.UK header, service navigation and footer patterns, without the brand)."""
    current = nav_section(path)
    nav = "".join(f'<li><a href="{href}"{" aria-current=\"page\"" if href == current else ""}>{label}</a></li>'
                  for href, label in NAV)
    robots = '<meta name="robots" content="noindex">\n' if noindex else ""
    canonical = "" if noindex else f'<link rel="canonical" href="{BASE_URL}{"" if path == "/" else path}">\n'
    script_tags = "".join(f'<script src="{s}" defer></script>\n' for s in ("/app.js", *scripts))
    body = gloss_once(body)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
{robots}{canonical}<meta property="og:title" content="{e(og_title or title.split(' | ')[0])}">
<meta property="og:description" content="{e(description)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{e(SITE_NAME)}">
<meta property="og:url" content="{BASE_URL}{"" if path == "/" else path}">
<meta property="og:image" content="{BASE_URL}/og.png">
<meta property="og:image:alt" content="{e(SITE_NAME)}: {e(HOME_H1)}">
<meta name="theme-color" content="#0b5d63">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="stylesheet" href="/styles.css">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="icon" href="{FAVICON}" type="image/svg+xml">
{head}</head>
<body class="page-{page_kind(path)}">
<a class="skip" href="#main">Skip to main content</a>
<header class="header"><div class="width"><a class="header-name" href="/">{MARK_SVG}<span>{e(SITE_NAME)}</span></a>
<div class="header-cta"><a class="text-link" href="/watch">Free alerts</a><a class="btn" href="/teams#trial">Team trial</a></div></div></header>
<nav class="menu" aria-label="Menu"><div class="width"><ul>{nav}</ul></div></nav>
<main id="main" class="width">
{body}
</main>
{footer_html(ctx)}
{script_tags}</body>
</html>
"""


# ---------------------------------------------------------------- agenda items
# An "agenda" here is one agenda document for one meeting: every flagged passage from it is merged
# into one entry with one plain sentence, the quoted passages and one link to the agenda.

def board_label(h):
    key = h.get("board_key")
    if key == "town_meeting":
        return "Town Meeting"
    b = re.sub(r"\s*\([^)]*\)", "", h.get("board") or "")
    b = re.sub(r"\s*(?:→|->|»|>)+\s*$", "", b)  # "Town Board Agendas →": a scraped link's arrow
    b = re.sub(r"^Click here for (?:additional\s+)?(.+?)\s+Documents$", r"\1", b, flags=re.I)
    b = re.sub(r"\s+[-–]\s+.*$", "", b)
    b = re.sub(r"^The\s+", "", b)
    b = re.sub(r"\s+Meetings?$", "", b)
    b = re.sub(r"\s*/.*$", "", b)  # "Selectboard / Board of Health"
    b = re.sub(r"\s+(?:FY\s?\d{2,4}|Public Hearings?|(?:Meeting\s+)?Agendas?(?:\s*(?:&|and)\s*Minutes)?)$", "", b, flags=re.I)
    b = re.sub(r"['’]s\s+Office$", "", b)  # "Select Board's Office"
    b = re.sub(r"^[\s\-–:]+", "", b)
    b = re.sub(r"^(\w+), (.+ of)$", r"\2 \1", b)  # "Appeals, Zoning Board of"
    if b.isupper() or b.islower():
        b = b.title().replace(" Of ", " of ").replace(" And ", " and ")
    b = b.strip()
    if h.get("state") in STATE_BOARD_NAMES:
        # the crawler's shared labels ("Select Board / Council", "Planning Board") name the place's own body
        t = place(h["state"], h.get("town") or "")
        b = re.sub(r"\s+(?:Business|Legislative|Regular)(?:\s+Meeting)?$", "", b, flags=re.I)
        if not b or b in ("Select Board", "Select Board / Council", "Selectboard") or (b == "Planning Board" and h["state"] in ("MI", "OH")):
            b = board_for_place(key, t) or STATE_BOARD_NAMES[h["state"]].get(key) or b
    return b or BOARD_NAMES.get(key, "town board")


def ordered_topics(topics):
    return sorted(set(topics), key=lambda t: TOPIC_ORDER.index(t) if t in TOPIC_ORDER else 99)


def topic_phrase(topics, cap=True):
    ts = [t for t in ordered_topics(topics) if t != "wetlands_filing"] or ordered_topics(topics)
    phrases = [TOPIC_PHRASES.get(t, (t.replace("_", " "), False)) for t in ts]
    words = [p for p, _ in phrases]
    if len(words) > 3:
        words = words[:3] + ["more"]
    text = join_and(words)
    many = len(words) > 1 or phrases[0][1]
    return (text[:1].upper() + text[1:] if cap else text), many


# ---------------------------------------------------------------- agenda lines
# Each flagged passage becomes one plain line, built by rules from the agenda's own words (no
# paraphrase): who (an applicant or project name), what (the action), where (a street address).
# Without those, the line says which topics the agenda mentions. The cleaned quote sits behind
# "See the agenda wording".

KEYWORDS = re.compile(r"solar|photovoltaic|\bpv\b|batter|\bbess\b|energy storage|data cent|moratori|clean energy|"
                      r"consolidated|\b40b\b|comprehensive permit|wireless|cell tower|telecom|zoning|wetland", re.I)
ACTIONS = [  # (pattern, plain words), in the order they are named
    (r"\bmoratori(?:um|a)\b", "moratorium"),
    (r"\bspecial permit\b", "special permit"),
    (r"\bsite plan(?: review| approval)?\b|\bSPR\b", "site plan review"),
    (r"\bnotice of intent\b|\bNOI\b", "wetlands permit request"),
    (r"\brequest for determination\b|\bRDA\b", "wetlands review"),
    (r"\bvariance\b", "variance"),
    (r"\brezon(?:e|es|ing)\b|\bzoning map amendment\b", "rezoning"),
    (r"\bamend(?:s|ed|ing|ments?)?\b[^.]{0,40}\bby-?laws?\b|\bby-?laws? amendments?\b|\bzoning amendments?\b", "bylaw change"),
    (r"\bordinance\b", "ordinance"),
    (r"\bextension\b", "permit extension"),
    (r"\b(?:minor )?modification\b|\bmajor change\b", "change to an approved plan"),
    (r"\blease\b", "lease"),
    (r"\bagreement\b", "agreement"),
    (r"\bpermitting\b", "permitting"),
    (r"\bpublic hearing\b", "public hearing"),
]
CONTINUED = re.compile(r"\bcont(?:inued|['’]d|inuance)\b", re.I)
NAME_LLC = re.compile(r"((?:[A-Z0-9][\w&'’.-]*\s+){0,5}[A-Z0-9][\w&'’.-]*,?\s+(?:LLC|L\.L\.C\.|Inc\.?|LP|L\.P\.|Corp\.?|Corporation))(?=[\s,.;:)]|$)")
NAME_PROJECT = re.compile(r"((?:[A-Z][\w'’-]*\s+){1,3}(?:Solar|Data Center)"
                          r"(?:\s+(?:Farm|Project|Field|Array|Facility|Park))?(?:\s+\d+)?)\b")
GENERIC = {"large-scale", "large", "scale", "ground-mounted", "ground", "mounted", "small", "clean", "energy", "proposed",
           "the", "a", "commercial", "municipal", "and", "of", "for", "on", "battery", "storage", "solar", "data",
           "center", "photovoltaic", "dual-use", "rooftop", "community", "new", "accessory", "utility", "town",
           "regulations", "bylaw", "zoning", "review", "public", "hearing", "special", "permit", "site", "plan",
           "re", "request", "requesting", "discussion", "vote", "update", "facility", "facilities", "systems",
           "system", "installation", "construction", "operation", "amend", "amendment", "article", "residential",
           "non-residential", "bids", "code", "study", "zone", "change", "proposed", "temporary", "new", "city",
           "council", "board", "planning", "conservation", "commission", "select", "meeting", "agenda", "old",
           "business", "session", "consolidated", "statewide", "siting", "permitting", "process", "infrastructure"}
ADDRESS = re.compile(r"\b(\d{1,5}[A-Z]?(?:-\d+)?\s+(?:[A-Z][a-z]+\.?\s+){1,3}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|"
                     r"Drive|Dr|Way|Highway|Hwy|Boulevard|Blvd|Place|Pl|Turnpike|Tpke|Circle|Court|Ct|Pike|Parkway|Pkwy)\b\.?)")
LEAD_JUNK = re.compile(r"^(?:\d+[.)]\s*|[A-Z]\.\s+|re:\s*|request by\s+|applicant:\s*|public hearing(?: cont['’]d)?:\s*)+", re.I)


def short_topics(topics):
    ts = [t for t in ordered_topics(topics) if t not in ("wetlands_filing",)] or ordered_topics(topics)
    words = [{"moratorium": "moratorium", "data_center": "data centers"}.get(t, TOPIC_PHRASES.get(t, (t, False))[0])
             for t in ts]
    words = [w[2:] if w.startswith("a ") else w for w in words]
    return join_and(words[:3])


NAME_STOP = {"bylaw", "zoning", "amendment", "ordinance", "plan", "master", "regulations", "bids", "bid", "discussion",
             "position", "hr", "law", "minutes", "agenda", "update", "updates", "business", "session", "meeting", "hearing",
             "old", "other", "report", "reports", "committee", "subcommittee", "staff", "liaison", "vote", "warrant",
             "article", "policy", "use", "uses", "district", "overlay", "definition", "definitions", "section",
             "board", "regarding"}
LEAD_WORDS = re.compile(r"^(?:(?:public|hearing|continued|cont['’]d|discussion|regarding|board|update|re)\s+)+", re.I)


def find_name(text):
    """(name, is_company): an applicant such as "Federal Pond Solar, LLC", or a project such as "South St Solar Field"."""
    for m in NAME_LLC.finditer(text):
        name = LEAD_WORDS.sub("", LEAD_JUNK.sub("", m.group(1))).strip(" ,")
        words = re.findall(r"[A-Za-z][\w'’-]*", name)
        if words and not all(w.lower() in GENERIC | {"llc", "inc"} for w in words) and len(name) <= 60:
            return name, True
    for m in NAME_PROJECT.finditer(text):
        name = LEAD_JUNK.sub("", m.group(1)).strip(" ,")
        words = [re.sub(r"[^a-z0-9-]", "", w.lower()).strip("-") for w in name.split()]
        if any(w in NAME_STOP for w in words):  # agenda headings, not a project's name
            continue
        if sum(1 for w in words if w and w not in GENERIC and not w.isdigit()) >= 1 and len(name) <= 50:
            return name, False
    return "", False


def find_address(text):
    m = ADDRESS.search(text)
    if not m:
        return ""
    addr = m.group(1).rstrip(".")
    return re.sub(r"^0\s+", "", addr)  # "0 Wareham Street" is a parcel with no number


# The tags on each item use the same topic names as the alert form and search (without the glosses).
TOPIC_TAGS = {k: re.sub(r"\s*\(.*\)$", "", v) for k, v in TOPIC_LABELS.items()}
PROJECT_NOUN = {"solar": "solar", "battery_storage": "battery storage", "data_center": "data center",
                "wireless_telecom": "cell tower", "40b_comprehensive_permit": "affordable housing"}
PLURAL_NOUN = {"solar": "solar projects", "battery_storage": "battery storage", "data_center": "data centers",
               "wireless_telecom": "cell towers", "40b_comprehensive_permit": "affordable housing",
               "clean_energy_siting": "clean-energy projects"}
MENTION_NOUN = {**PLURAL_NOUN, "moratorium": "a temporary ban (moratorium)", "zoning_amendment": "a zoning change",
                "wetlands_filing": "a wetlands filing", "extraction": "a quarry or gravel pit",
                "large_development": "a large development"}
VOTE = re.compile(r"\bvot(?:e|es|ing)\b", re.I)
PRIMARY = ["special permit", "variance", "permit extension", "wetlands permit request", "wetlands review", "site plan review",
           "change to an approved plan", "moratorium", "bylaw change", "ordinance", "rezoning", "lease", "agreement",
           "permitting", "public hearing"]


def topic_tags(topics, state=None):
    return [re.sub(r"\s*\(.*\)$", "", topic_label(t, state)) if state in KIND_STATES else TOPIC_TAGS.get(t, t.replace("_", " "))
            for t in ordered_topics(topics)]


def who_label(h):
    """"The Planning Board", "Town meeting", or "" for a state filing."""
    if h.get("source") == "massdep_wetlands":
        return ""
    if h.get("board_key") == "town_meeting":
        return "Town Meeting"
    b = board_label(h)
    b = b[:1].upper() + b[1:]
    return b if b.lower().startswith("the ") else f"The {b}"


def project_phrase(topics, name, company, addr):
    nouns = [PROJECT_NOUN[t] for t in ordered_topics(topics) if t in PROJECT_NOUN]
    if name and not company:
        whole = re.search(r"(?:Project|Farm|Field|Array|Facility|Park)(?:\s+\d+)?$", name)
        obj = f"the {name}" + ("" if whole else " project")
    else:
        noun = join_and(nouns[:2])
        if not noun:
            obj = "a project"
        elif noun in ("data center", "cell tower"):
            obj = f"a {noun}"
        elif noun.startswith("affordable"):
            obj = f"an {noun} project"
        else:
            obj = f"a {noun} project"
        if name:
            obj += f" by {name}"
    return obj + (f" at {addr}" if addr else "")


def item_text(h):
    """One plain sentence for one agenda item: a verified written brief when there is one, else the shared
    reading (analysis_text), else the older rules."""
    a = ANALYSIS.get(h.get("id"))
    if a:
        t = analysis_text(h, a)
    else:
        t = item_text_rules(h)
        t.setdefault("key", "")
        t["quote"] = "" if junk_quote(clean_quote(h.get("snippet"), 600)) else clean_quote(h.get("snippet"), 600)
        t["no"] = ""
        t["rank"] = 30 if t["kind"] == "act" else 70
    t.setdefault("stage", "Hearing" if t.get("note") == HEARING_NOTE else "")
    t.setdefault("facts", [])
    b = BRIEFS.get(h.get("id"))
    return brief_text(t, b, h.get("board_key") == "town_meeting") if b else t


# Labels for a brief's facts, in the order they show. An empty label is a plain paragraph (the brief's
# one-sentence "what"). The content research can rename these here; w.js and trending.js read them
# from lines.json and trending.json.
BRIEF_LABELS = {"what": "", "where": "Where", "size": "Size", "who": "Who", "next": "Next", "history": "Earlier",
                "can_speak": "Can I speak?", "quote": "Agenda wording"}
BRIEF_SPEAK = {True: "Yes. This is a public hearing: anyone can attend and ask to speak, and you can send written "
                     "comments to the board through the town clerk before the meeting.",
               False: "The agenda doesn’t list public comment on this item. Ask the town clerk whether you can."}
BRIEF_RANK = {"vote": 10, "adopted": 10, "hearing": 20, "continued": 20, "extension": 30, "other": 40, "discussion": 40,
              "withdrawn": 50}
BRIEF_STAGE = {"vote": "Vote", "adopted": "Final vote", "hearing": "Hearing", "continued": "Postponed", "extension": "Extension",
               "other": "", "discussion": "Discussion", "withdrawn": "Withdrawn"}


def brief_stage(b):
    """The stage word for a brief. A postponement names the new day when the brief's "next" says where the
    hearing moves to ("asked to postpone to Tue Oct 27, 2026" becomes "Postponed to Tue Oct 27")."""
    stage = BRIEF_STAGE.get(b.get("action") or "other", "")
    # An applicant's request to continue is not a decision until the board agrees.
    asked = bool(re.search(r"\b(?:request|ask)(?:ed|s|ing)?\b[^.]{0,40}?\b(?:continu|postpon|move)",
                           f"{b.get('line') or ''}. {b.get('next') or ''}", re.I))
    if stage == "Postponed":
        m = re.search(r"(?:postpone[ds]? (?:it )?(?:to|until)|continued? (?:to|until)|continues|moves to|resumes|reopens|rescheduled (?:to|for)|new date)"
                      r"[^.;]{0,30}?\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{1,2})\b",
                      b.get("next") or "", re.I)
        if m:
            stage = f"Postponed to {m.group(1).title()} {m.group(2).title()} {int(m.group(3))}"
        if asked:
            stage = stage.replace("Postponed", "Asks to postpone")
    elif stage == "Vote" and re.search(r"\b(?:may|might|could|possible|possibly|potential)\s+vote", f"{b.get('line') or ''} {b.get('what') or ''}", re.I):
        stage = "Possible vote"  # the agenda allows a vote without promising one
    return stage


def nice_case(v):
    """"PLANNING BOARD", as a warrant prints it, becomes "Planning Board"; mixed case is left alone."""
    v = str(v)
    if len(v) > 3 and v.isupper():
        small = {"of", "and", "the", "for", "on", "at", "to", "in", "by", "a", "an"}
        return " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(v.lower().split()))
    return v


SPONSOR_RE = re.compile(r"\b(board|committee|commission|council|selectmen|petition|department|trust|authority)\b", re.I)


def public_brief(b):
    """A brief as the alert pages get it: the writers' note that an item was flagged twice is for the records."""
    out = dict(b)
    out["what"] = re.sub(r"^(?:Same|This) (?:article|item)\b[^.]*\.\s*", "", (b.get("what") or "").strip())
    out.pop("missing", None)
    return out


def brief_text(base, b, town_meeting=False):
    """The item's line from a verified written brief: the brief's one-liner as the heading, its facts, and
    its own quote as the agenda wording. The shared reading still supplies the item key and number. A
    writer's note that the item was flagged twice is for the records, not the page; on a warrant, the
    sponsor reads "Planning Board article" so it isn't taken for the meeting's board."""
    b = dict(b)
    b["what"] = re.sub(r"^(?:Same|This) (?:article|item)\b[^.]*\.\s*", "", (b.get("what") or "").strip())
    for key in ("history", "next"):  # "Before this" is from our records by definition; the writers' hedge is noise on the page
        if b.get(key):
            b[key] = re.sub(r"\s*\((?:per|in|from)[^()]*our records\)|,? (?:per|in) our records\b", "", b[key]).strip()
            b[key] = b[key].replace("Related papers in our records:", "Related papers:")
    for key in ("line", "what", "history", "next", "how_to_speak", "where", "who"):  # the agenda's quote stays as printed
        if b.get(key):
            b[key] = smart_quotes(b[key])
    say = (b.get("line") or b.get("what") or base["say"]).strip()
    if b.get("line") and re.search(r"[a-z0-9)]\.$", say) and not re.search(r"\b(?:St|Rd|Ave|Dr|Ln|Blvd|Mt|No|Art|Sec)\.$", say):
        say = say[:-1]  # headlines carry no final period
    who = nice_case(b["who"]) if b.get("who") else ""
    if who and town_meeting and SPONSOR_RE.search(who) and not who.lower().endswith("article"):
        who += " article"
    return {**base, "say": say, "kind": "brief", "note": "", "quote": b.get("quote") or base.get("quote", ""), "brief": b,
            "stage": brief_stage(b),
            "facts": [v for v in (nice_case(b["where"]) if b.get("where") else "", b.get("size"), who) if v],
            "fact_pairs": [(k, v) for k, v in (("Where", nice_case(b["where"]) if b.get("where") else ""), ("Size", b.get("size")),
                                               ("Sponsor" if SPONSOR_RE.search(who) else "Applicant", who)) if v],
            "rank": BRIEF_RANK.get(b.get("action") or "other", 40) + SUBJECT_RANK.get(base.get("subj", ""), 8)}


def smart_quotes(text):
    """Straight quotes in a writer's text become the site's curly ones, apostrophes inside words included."""
    if not text or ('"' not in text and "'" not in text):
        return text
    t = re.sub(r"(\w)'(\w)", "\\1’\\2", text)
    t = re.sub(r"'(\d\ds)\b", "’\\1", t)
    t = re.sub(r"(^|[\s(\[“])'", "\\1‘", t)
    t = t.replace("'", "’")
    t = re.sub(r'(^|[\s(\[‘])"', "\\1“", t)
    return t.replace('"', "”")


def brief_facts_html(b, clerk="", skip_what=False):
    """The brief's facts that exist, labeled from BRIEF_LABELS: the "what" sentence as a paragraph (unless
    it repeats the line), then a <dl> of Where, Size, Who, Next, Earlier and "Can I speak?"."""
    parts = []
    rows = []
    same = quote_key(b.get("what") or "") == quote_key(b.get("line") or "")
    for key, label in BRIEF_LABELS.items():
        if key == "quote":
            continue
        v = b.get(key)
        extra = ""
        if key == "can_speak":
            v = f"Yes. {b['how_to_speak']}" if v is True and b.get("how_to_speak") else (BRIEF_SPEAK.get(v) if v in (True, False) else None)
            if b.get("can_speak") is True and clerk:
                extra = f" {clerk}"
        if v in (None, "", False):
            continue
        if not label:
            if not (key == "what" and (same or skip_what)):
                parts.append(f'<p class="brief-what">{e(str(v))}</p>')
            continue
        rows.append(f'<div class="fact"><dt>{e(label)}</dt><dd>{e(nice_case(v))}{extra}</dd></div>')
    if rows:
        parts.append(f'<dl class="brief-facts">{"".join(rows)}</dl>')
    return "".join(parts)


def item_text_rules(h):
    """One plain sentence for one agenda item: who will do what, about which project, where.
    Returns {"say", "note", "kind"}: kind is "act" (the agenda names an action), "list" (it names a
    project but no action) or "mention" (it only mentions a subject)."""
    text = " ".join((h.get("snippet") or "").split())
    topics = h.get("topics", [])
    found = [words for pattern, words in ACTIONS if re.search(pattern, text, re.I)]
    actions = [a for a in PRIMARY if a in found]
    if h.get("source") == "massdep_wetlands" and "wetlands permit request" not in actions:
        actions.insert(0, "wetlands permit request")
    hearing = "public hearing" in actions or bool(re.search(r"\bhearing\b", text, re.I))
    actions = [a for a in actions if a != "public hearing"] or (["public hearing"] if "public hearing" in actions else [])
    name, company = find_name(text)
    addr = find_address(text)
    cont = " (continued from an earlier meeting)" if CONTINUED.search(text) else ""
    who = who_label(h)
    town_meeting = h.get("board_key") == "town_meeting"
    vote = bool(VOTE.search(text)) or town_meeting
    talk = "vote on" if vote else "discuss"
    obj = project_phrase(topics, name, company, addr)
    subj = join_and([PLURAL_NOUN[t] for t in ordered_topics(topics) if t in PLURAL_NOUN][:3])
    note = HEARING_NOTE if hearing and who and not town_meeting else ""

    if not who:  # a filing with the state, not a meeting
        say = full_stop(f"A wetlands permit request for {obj} was filed with the state{cont}.")
        return {"say": say, "note": "", "kind": "act"}
    act = actions[0] if actions else ""
    if "moratorium" in actions and not (name or addr):  # a ban on a kind of project, not a review of one project
        act = "moratorium"
    if town_meeting and act in ("special permit", "variance", "permit extension", "wetlands permit request", "wetlands review",
                                "site plan review", "change to an approved plan", "lease", "agreement"):
        act = "article"
    verb = {
        "article": f"vote on an article about {obj if (name or addr) else (subj or 'this')}",
        "special permit": f"decide whether to allow {obj}" if obj != "a project" else "decide whether to allow a project that needs a special permit",
        "variance": f"decide whether to grant a variance for {obj}",
        "permit extension": f"decide whether to extend the permit for {obj}",
        "wetlands permit request": f"review a wetlands permit request for {obj}",
        "wetlands review": f"review whether {obj} needs a wetlands permit",
        "site plan review": f"review plans for {obj}",
        "change to an approved plan": f"review changes to the approved plans for {obj}",
        "moratorium": (f"{talk} a temporary ban on new {subj} (a moratorium)" if subj and "zoning" not in subj
                       else f"{talk} a temporary ban on new building permits (a moratorium)"),
        "bylaw change": f"{talk} a change to the zoning bylaw" + (f" for {subj}" if subj else ""),
        "ordinance": f"{talk} a change to the zoning ordinance" + (f" for {subj}" if subj else ""),
        "rezoning": f"{talk} rezoning " + (f"land at {addr}" if addr else "part of town"),
        "lease": f"{talk} a lease for {obj}",
        "agreement": f"{talk} an agreement for {obj}",
        "permitting": f"{talk} permit rules for {subj}" if subj else f"{talk} permit rules",
        "public hearing": f"hold a public hearing on {obj if (name or addr) else (subj or 'a zoning change')}",
    }.get(act)
    stage = "Hearing" if hearing else ("Vote" if vote else "Discussion")
    if verb:
        say = stage_verb(verb, hearing)
        return {"say": full_stop(f"{say}{cont}."), "note": note, "kind": "act", "stage": stage, "facts": [x for x in (addr,) if x],
                "fact_pairs": [("Where", addr)] if addr else []}
    if name or addr:
        return {"say": full_stop(f"Discusses {obj}{cont} (no vote listed)."), "note": note, "kind": "list", "stage": stage,
                "facts": [x for x in (addr,) if x], "fact_pairs": [("Where", addr)] if addr else []}
    about = join_and([("a 40R smart-growth district" if t == "40b_comprehensive_permit" and SMART_GROWTH.search(text) else MENTION_NOUN.get(t, t.replace("_", " ")))
                      for t in ordered_topics(topics)][:3]) or "these subjects"
    words = short_quote(text, 110)
    say = f"Mentions {about} in “{words}”" if quotable(words) else f"Mentions {about}."
    return {"say": say, "note": note, "kind": "mention", "stage": "", "facts": []}


def stage_verb(verb, hearing=False):
    """A rules-based verb phrase ("vote on a lease for X", "decide whether to allow X") as a line that starts
    with the stage: Votes on, Holds a hearing on, Discusses (no vote listed)."""
    for start, out in (("vote on ", "Votes on "), ("hold a public hearing on ", "Holds a hearing on "),
                       ("decide whether to allow ", "Decides on "), ("decide whether to grant ", "Decides on "),
                       ("decide whether to extend the permit for ", "Decides on extending the permit for ")):
        if verb.startswith(start):
            return out + verb[len(start):]
    for start in ("discuss ", "review "):
        if verb.startswith(start):
            rest = verb[len(start):]
            return (f"Holds a hearing on {rest}" if hearing else f"Discusses {rest} (no vote listed)")
    return verb[:1].upper() + verb[1:]


# ---------------------------------------------------------------- one reading of each item, shared with Trending
# trending.py's classifier reads every flagged passage once: which agenda item it sits in, what the
# board will do (hearing, vote, continuance, adoption, minutes of an earlier meeting...), the subject,
# names, address and sizes, and the date of an undated Town Meeting warrant. Town pages, topic pages,
# counts and the Trending page all use that one reading. ANALYSIS is filled by Ctx.

ANALYSIS = {}
JUNK_ITEM = re.compile(r"(?:\bInvoice\s*#?\s*\d{3,}\b.*){2}|^\s*Vouchers?\s*:|\.pdf\b\s+PDF\s+[\d.]+\s*[KMG]B|\bDownload\b.{0,80}\.pdf\b"
                       r"|(?:\b(?:18|19)\d{2}\b\D{0,120}){4}", re.I)  # four 19th- or 20th-century years: an index of old articles, not an item
BRIEFS = {}  # hit id -> verified written brief (briefs.py); filled by Ctx, shown instead of the rules-based line
SUBJECT_NOUN = {"data_center": "data centers", "battery_storage": "battery storage", "solar": "solar",
                "wind": "wind energy", "clean_energy_siting": "small clean-energy projects", "zoning_amendment": "zoning",
                "general_bylaw": "town rules", "40b_comprehensive_permit": "affordable housing",
                "wireless_telecom": "cell towers", "wetlands_filing": "wetlands", "other": "local rules"}
PERMIT_PLAIN = {"special permit": "a special permit", "site plan review": "site plans",
                "comprehensive permit": "an affordable housing permit (40B)", "variance": "a variance",
                "Notice of Intent": "a wetlands permit request", "planned development permit": "a planned development permit",
                "permit extension": "a request to extend a permit", "modification": "a change to an approved permit"}
# The same permits as a facts-line tag, next to the topic tag ("Affordable housing · 40B permit").
PERMIT_FACT = {"comprehensive permit": "40B permit", "Notice of Intent": "wetlands permit", "site plan review": "site plan",
               "permit extension": "permit extension", "modification": "change to an approved permit"}
HEARING_NOTE = "Public hearing."


def tr_keys(a):
    keys = []
    for t in a["subjects"] or [a["subject"]]:
        if t == "zoning_amendment":
            keys.append(TR.ZONING_KEY)
        elif t in TR.SUBJECT_RE:
            keys.append(TR.SUBJECT_RE[t])
    if a["action"] == "moratorium":
        keys.insert(0, TR.SUBJECT_RE["moratorium"])
    return keys


def tr_quote(a, limit):
    """The agenda's own words for this item: the sentence that holds the subject or the project name."""
    name = a["names"][0][0] if a["names"] else None
    prefer = {"moratorium": TR.SUBJECT_RE["moratorium"], "ban": TR.BAN_RE, "continuance": TR.CONTINUANCE_RE,
              "adopt": TR.ADOPT_RE, "rezoning": TR.REZONE_RE, "deal": TR.DEAL_RE}.get(a["action"])
    try:
        return TR.pick_quote(a["item"], tr_keys(a), prefer, a["snippet"], limit=limit, name=name)
    except Exception:
        return clean_quote(a["snippet"], limit)


def item_number(a):
    """"Article 12" or "item 3" when the agenda numbers the item."""
    m = re.search(r"\bArticle\s+(\d{1,3}[A-Z]?)\b(?![.\d])", a["item"][:400])  # not "Article 4.8.12", a bylaw section
    if m:
        return f"Article {m.group(1)}"
    m = re.match(r"\s*(\d{1,2}[a-z]?|[A-H])[.)]\s+[A-Z]", a["item"])
    return f"item {m.group(1)}" if m else ""


POSSIBLE_VOTE = re.compile(r"\b(?:possible|potential|may)\s+vote|discussion\s+and\s+(?:possible\s+)?vote", re.I)
SMART_GROWTH = re.compile(r"\b40\s?R\b|smart.growth", re.I)


def subject_noun(a):
    s = a["subject"]
    if s == "40b_comprehensive_permit" and SMART_GROWTH.search(a.get("item") or ""):
        return "a 40R smart-growth district"  # zoning for denser housing, not a 40B permit
    if s in ("data_center", "battery_storage") and TR.SUBJECT_RE["data_center"].search(a["item"]) \
            and TR.SUBJECT_RE["battery_storage"].search(a["item"]):
        return "battery storage and data centers"
    if s == "battery_storage" and "solar" in a["topics"] and TR.SUBJECT_RE["solar"].search(a["item"]):
        return "solar and battery storage"
    if s == "solar" and "battery_storage" in a["topics"] and TR.SUBJECT_RE["battery_storage"].search(a["item"]):
        return "solar and battery storage"
    if s == "clean_energy_siting" and a.get("_state") in KIND_STATES:
        return "energy facility permits"  # the consolidated permit (225 CMR 29) is Massachusetts law
    return SUBJECT_NOUN.get(s, "local rules")


RANK = {"moratorium": 0, "ban": 0, "adopt": 1, "town_meeting": 1, "project_hearing": 2, "continuance": 2,
        "rezoning": 3, "bylaw_hearing": 3, "warrant_review": 3, "project": 4, "deal": 4, "filing": 4, "withdrawn": 5,
        "cancelled": 5, "process": 5, "bylaw_draft": 5, "discussion": 6, "mention": 7}
SUBJECT_RANK = {"data_center": 0, "battery_storage": 1, "solar": 2, "wind": 3, "clean_energy_siting": 4,
                "40b_comprehensive_permit": 5, "wireless_telecom": 6, "zoning_amendment": 7}
TR_INPUTS = [None]
DOC_TEXT = {}
AG_BY_TOWN = {}  # "MA:Gill": [rulings], filled by Ctx
TM_TITLE = re.compile(r"[\"“](?:Zoning\s+)?(?:By-?law|Ordinance)\s+Amendment\s*[–—-]\s*([^\"”]{4,80})[\"”]", re.I)


def doc_text(url):
    if url not in DOC_TEXT:
        d = ((TR_INPUTS[0] or {}).get("docs") or {}).get(url)
        DOC_TEXT[url] = TR.norm(d["text"]) if d and d.get("text") else ""
    return DOC_TEXT[url]


def whole_sentence(q, url, limit=420):
    """A quote cut at either end ("…the applicant has requested a…"), completed to the whole agenda
    sentence when the agenda text is at hand and that sentence isn't too long. Item edges (numbers,
    bullets, headers) count as sentence edges, so the quote never runs into the next item."""
    if not q or not (q.startswith("…") or q.endswith("…")):
        return q
    text = doc_text(url)
    core = q.strip("…").strip()
    if not text or len(core) < 12:
        return q
    pos = text.find(core)
    if pos >= 0:
        end = pos + len(core)
    else:
        pos = text.find(core[:40])
        if pos >= 0:
            end = pos + len(core)
        else:
            tail = text.find(core[-40:])
            if tail < 0:
                return q
            end = tail + 40
            pos = max(0, end - len(core))
    lo, hi = max(0, pos - 600), min(len(text), end + 600)
    cuts = {lo, hi}
    for x, y in TR.sentence_spans(text, lo, hi, semicolons=False):
        cuts.update((x, y))
    cuts.update(lo + x for x in TR.boundaries(text[lo:hi]))
    start = max((c for c in cuts if c <= pos), default=lo)
    stop = min((c for c in cuts if c >= end), default=hi)
    if (start == lo and lo > 0) or (stop == hi and hi < len(text)):
        return q  # no sentence edge in reach: keep the shorter quote
    out = TR.clean_quote_text(text[start:stop])
    if not out or len(out) > limit or TR.norm(core[:20]) not in out:
        return q
    if out[:1].islower():
        out = "…" + out  # the agenda's own sentence starts before the item
    if re.search(r"\b(?:within|and|or|of|for|to|the|a|an|in|on|at|by|with|from|that|is)$", out, re.I):
        out += "…"  # the agenda runs on into the next item here
    return out


BOILERPLATE = re.compile(r"2/3\s+(?:majority\s+)?vote\s+is\s+required|"
                         r"\[(?:Added|Amended)\b|complete\s+text\s+of\s+these\s+proposed|Page\s+\d+\s+of\s+\d+", re.I)
ANY_OTHER_ACTION = re.compile(r"or\s+take\s+any\s+other\s+action\s+relative", re.I)


def junk_quote(q):
    """Table cells, letterheads, page furniture and warrant boilerplate: not worth quoting."""
    t = (q or "").strip("…“” ")
    if len(t) < 15 or junk(t) or TR.junk_ratio(t) > 0.3 or BOILERPLATE.search(t):
        return True
    if len(t) < 140 and ANY_OTHER_ACTION.search(t):
        return True  # just the end of a warrant article
    toks = t.split()
    caps = sum(1 for w in toks if len(w) > 1 and w.isalpha() and w.isupper())
    return len(toks) >= 6 and caps / len(toks) > 0.35  # a letterhead: "CITY OF PITTSFIELD NOTICE OF ZONING AMENDMENT"


def ag_ruling(h, a):
    """An Attorney General ruling on this Town Meeting article, when one exists (Gill, Article 7)."""
    if h.get("board_key") != "town_meeting":
        return None
    no = item_number(a)
    if not no.startswith("Article "):
        return None
    n = no.split()[1]
    for r in AG_BY_TOWN.get(f"{h['state']}:{h['town']}", []):
        if r.get("record_type") == "ag_decision" and re.search(rf"\bArticles?\b[^()]*?\b{re.escape(n)}\b", r.get("article") or ""):
            if not h.get("meeting_date") or (r.get("decision_date") or "") >= h["meeting_date"]:
                return r
    return None


def city_words(say):
    """A city adopts ordinances: "bylaw" becomes "ordinance" outside the quoted agenda words."""
    parts = re.split(r"(“[^”]*”)", say)
    return "".join(x if x.startswith("“") else re.sub(r"\b[Bb]ylaw\b", "ordinance", x) for x in parts)


def analysis_text(h, a):
    """One line from the shared reading, in the site's item format: it starts with the stage (Votes on,
    Holds a hearing on, Discusses, Postponed, Final vote) and names the thing and the place; the board and
    day are on the meeting line above it. When the reading is unsure (a passing mention, a general
    discussion, a zoning change with no subject, an item with no project named) it quotes the agenda's
    own sentence instead of paraphrasing, and only whole sentences are quoted."""
    tm = h.get("board_key") == "town_meeting"
    act, f = a["action"], a["flags"]
    noun = subject_noun(a)
    _, adj, rules, proj = TR.words_for(a)
    proj = proj.replace("40B housing plan", "affordable housing project")
    rules = rules.replace("40B rules", "affordable housing rules").replace("clean energy siting rules", "clean-energy permit rules")
    name = a["names"][0][0] if a["names"] else None
    if name and re.fullmatch(r"(?i)(?:chapter|article|section|town|city|the town|the city)(?:\s+\w+)?", name):
        name = None  # "Chapter 40B", "Article 12": a citation, not an applicant
    addr = a["address"][0] if a["address"] and a["address"][1] else None
    at = f" at {addr}" if addr else ""
    full = whole_sentence(tr_quote(a, 600), h.get("source_url"))
    if junk_quote(full):
        full = ""
    q = full if full and len(full) <= 220 else ""
    hearing = bool(f.get("hearing")) and not tm
    cont = " (continued from an earlier meeting)" if f.get("continued") and act not in ("continuance",) else ""
    no = item_number(a)
    ik = a.get("item_key") or ("", h["id"])
    key = (name or addr or "").lower() or (f"{no.lower()}" if no else f"@{ik[0]}@{ik[1]}")
    ruling = ag_ruling(h, a)
    note = ""
    if ruling:
        note = (f"Already decided: the Attorney General ruled on this article ({ruling.get('outcome')}, letter dated "
                f"{fmt_date(ruling.get('decision_date'))}). {ruling.get('summary', '')}").strip()
    past_tm = tm and (ruling or not h.get("meeting_date") or h["meeting_date"] < TODAY[0])
    permits = TR.permit_list(a["item"]) if act in ("project_hearing", "project", "continuance") else []
    permit_words = join_and([PERMIT_FACT.get(x, re.sub(r"^an? ", "", PERMIT_PLAIN.get(x, x))) for x in permits]) if permits else ""
    facts = [x for x in (addr, permit_words) if x]
    fact_pairs = [(k, v) for k, v in (("Where", addr), ("Permits", permit_words)) if v]

    def done(say, kind="act", stage="Discussion", rank_act=None):
        say = full_stop(say[:1].upper() + say[1:])
        say = re.sub(r"\) \((?=[a-z])", "; ", say)  # "(a moratorium) (continued …) (no vote listed)" reads as one aside
        if stage == "Discussion" and POSSIBLE_VOTE.search(a.get("item") or ""):
            # "Discussion and possible vote": the agenda allows a vote without promising one
            stage = "Possible vote"
            say = say.replace(" (no vote listed)", "; a vote is possible").replace("; no vote listed)", "; a vote is possible)")
        if f"{h['state']}:{h['town']}" in CITIES:
            say = city_words(say)
        if past_tm:
            say = say.replace("Votes on ", "Voted on ")
            stage = "Decided" if ruling else ("Warrant" if not h.get("meeting_date") else "Vote")
        # Among sentences about the same item, the one that names the decision outranks a discussion
        decided = 0 if stage in ("Vote", "Final vote", "Hearing", "Decided") else 1 if stage.startswith(("Possible vote", "Postponed", "Asks")) else 3
        return {"say": say, "note": note, "kind": kind, "key": key, "quote": full, "no": no, "subj": a["subject"],
                "stage": stage, "facts": facts, "fact_pairs": fact_pairs,
                "rank": RANK.get(rank_act or act, 6) * 10 + SUBJECT_RANK.get(a["subject"], 8) + decided}

    def quoted(lead, plain):
        """lead: “quote” when the agenda's sentence is short enough to read inline; otherwise the plain words."""
        return f"{lead}: “{q}”" if q else f"{plain}."

    def with_stage(core, stage_vote=False):
        """The verb for a bylaw or ban: a hearing, a vote, or a discussion with no vote listed."""
        if hearing:
            return done(f"Holds a hearing on {core}{cont}.", stage="Hearing")
        if f.get("vote") or stage_vote:
            return done(f"Votes on {core}{cont}.", stage="Vote")
        return done(f"Discusses {core}{cont} (no vote listed).")

    # "+ Signature: High Street Solar Site B — Site Plan Review and Special Permit Decision": the board signs a decision
    # it already made; nothing is heard or decided
    signing = re.match(r"^[\s«»+•·\-–—]*(?:Signature|Sign(?:ing)?)\s*[:\-–—]\s*(.+)", " ".join((a.get("item") or "").split()), re.I)
    if signing and not f.get("vote"):
        what = re.split(r"\s+Decision\b", signing.group(1), 1)[0]
        what = re.sub(r"\s[–—-]\s", ", ", what).strip(" ,:;")
        for lst in (facts, fact_pairs):  # the window's address and permit words belong to the next line, not the signing
            try:
                lst[:] = []
            except TypeError:
                pass
        return done(f"Signs the decision: {short_quote(what, 100)}.", kind="list", stage="Signing")
    if a["source"] != "agenda":
        mw = next((x[1] for x in a["scale"] if x[2] == "MW"), None)
        what = TR.with_article(f"{mw} {proj.replace(' project', '')}" if mw else proj)
        return done(f"Wetlands permit request for {what}{at}, filed with the state.", stage="Filing")
    if act == "moratorium":
        state = "a draft " if f["draft"] else "a possible " if f["tentative"] else "a proposed " if f["proposed"] else "a "
        # "a ban on new zoning" is not a thing; without a buildable subject the ban is on new building permits
        core = (f"{state}temporary ban on new {noun} (a moratorium)" if noun and noun not in ("zoning", "local rules", "town rules")
                else f"{state}temporary ban on new building permits (a moratorium)")
        if tm:
            return done(f"Votes on an article proposing {core}.", stage="Vote")
        if f["warrant"]:
            return done(f"Discusses a Town Meeting article proposing {core} (no vote listed).")
        return with_stage(core)
    if act == "ban":
        core = f"{'a petition' if f['petition'] else 'a proposal'} to prohibit {noun}"
        return with_stage(core)
    if act == "town_meeting":
        if a["subject"] in ("zoning_amendment", "general_bylaw", "other"):
            title = TM_TITLE.search(a["item"])
            change = "a zoning change" if a["subject"] == "zoning_amendment" else "a bylaw change"
            if title and title.lastindex and (title.group(1) or "").strip():
                return done(f"Votes on {change}: {title.group(1).strip()}.", stage="Vote")
            return done(quoted(f"Votes on an article about {noun}", f"Votes on {change}"), stage="Vote")
        return done(f"Votes on an article about {rules}.", stage="Vote")
    if act == "warrant_review":
        return done(f"Discusses a Town Meeting article about {rules} (no vote listed).")
    if act == "adopt":
        laws = re.search(r"\bLocal\s+Laws?\s+(?:No\.?\s*)?\d+(?:\s*(?:,|and|&)\s*(?:No\.?\s*)?\d+)*(?:\s+of\s+\d{4})?", a["item"], re.I)
        law = laws.group(0) if laws else TR.rule_phrase(a, adj, rules)
        return done(f"Final vote on {law}" + (f" ({rules})" if laws else "") + ".", stage="Final vote")
    if act in ("bylaw_hearing", "bylaw_draft"):
        if a["subject"] in ("zoning_amendment", "general_bylaw", "other"):
            what = "a zoning change" if a["subject"] == "zoning_amendment" else "a rule change"
            if act == "bylaw_hearing" and hearing:
                return done(quoted(f"Holds a hearing on {what}", f"Holds a hearing on {what}"), stage="Hearing")
            return done(quoted(f"Discusses {what} (no vote listed)", f"Discusses {what} (no vote listed)"))
        if act == "bylaw_hearing" and hearing:
            return done(f"Holds a hearing on {TR.rule_phrase(a, adj, rules)}{cont}.", stage="Hearing")
        if f["draft"]:
            return done(f"Discusses {TR.rule_phrase(a, adj, rules, draft=True) if TR.law_word(a) else 'draft ' + rules} (no vote listed).")
        return done(quoted(f"Discusses {rules} (no vote listed)", f"Discusses an item on {rules} (no vote listed)"))
    if act == "rezoning":
        target = addr or "land"
        return with_stage(f"a request to rezone {target}")
    if act in ("project_hearing", "project"):
        units = next((x for x in a["scale"] if x[2] == "units"), None)
        target = name or TR.with_article(proj)
        named = bool(name or addr or units)
        if a["subject"] == "40b_comprehensive_permit":
            target = (f"{TR.fmt_num(units[3])} units of housing" if units else ("a housing project" if permits else "an affordable housing project")) + (f" by {name}" if name else "")
        elif a["subject"] == "wireless_telecom":
            target = (f"a {a['height']} cell tower" if a.get("height") else "a cell tower") + (f" by {name}" if name else "")
        elif a["subject"] in ("zoning_amendment", "general_bylaw"):
            target = name or "a property"
        plain_permits = []
        for x in permits:
            words = PERMIT_PLAIN.get(x, x)
            if x == "variance":
                many = bool(re.search(r"\bvariances\b", a["item"], re.I))
                setback = "setback " if re.search(r"\bsetbacks?\b", a["item"], re.I) else ""
                words = f"{setback}variances" if many else f"a {setback}variance"
            plain_permits.append(words)
        kinds = join_and(plain_permits)
        asked = bool(re.search(r"\brequest|\bapplica|\bpetition|\bseek|\bapplicant", a["item"], re.I))
        if act == "project_hearing" and hearing:
            return done(f"Holds a hearing on {kinds + ' for ' if kinds else ''}{target}{at}{cont}.", stage="Hearing")
        if not (kinds and (named or asked)):
            # No permit named, or nothing asked for: the agenda's words, not a guess ("solar credits" isn't a project).
            return done(quoted("Mentions " + noun, f"Discusses {target}{at}{cont} (no vote listed)"), kind="mention", stage="",
                        rank_act="project" if named else "mention")
        if f.get("vote"):
            return done(f"Votes on {kinds} for {target}{at}{cont}.", kind="list", stage="Vote")
        return done(f"Discusses {kinds} for {target}{at}{cont} (no vote listed).", kind="list")
    if act == "continuance":
        d = date.fromisoformat(a["cont_date"]) if a.get("cont_date") else TR.continuance_date(a["item"], date.fromisoformat(TODAY[0]))
        when = f" to {d.strftime('%a %b %-d')}" if d else ""
        what = f"{name}’s hearing" if name else f"the hearing on {TR.with_article(proj)}"
        why = " (the applicant asked)" if a.get("cont_asked") else ""
        return done(f"Postponed: {what}{at} moves{when}{why}.", stage=f"Postponed{when}")
    if act == "deal":
        deal = TR.deal_kind(a["item"])
        what = "tax and benefits talks" if deal == "tax talks" else TR.with_article(deal)
        target = name or TR.with_article(proj)
        return done(f"Votes on {what} for {target}.", stage="Vote") if f.get("vote") else done(f"Discusses {what} for {target} (no vote listed).")
    if act == "process":
        core = ("energy facility permits and siting rules" if h.get("state") in KIND_STATES
                else "the state’s new permit process for small clean-energy projects")
        return done(f"Votes on {core}.", stage="Vote") if f.get("vote") else done(f"Discusses {core} (no vote listed).")
    if act == "cancelled":
        return done(f"Canceled: the hearing on {name or noun}.", kind="list", stage="Canceled")
    if act == "withdrawn":
        # "Applicant has withdrawn the Battery Energy Storage System from their application": one part goes, not the application
        part = re.search(r"withdr(?:awn|aws|ew|awal of)\s+(?:the\s+|its\s+|their\s+)?(.+?)\s+from\s+(?:their|the|its)\s+(?:application|request|petition|plan)",
                         " ".join((a.get("item") or "").split()), re.I)
        if part:
            what = "the battery storage" if re.search(r"batter|energy storage|\bBESS\b", part.group(1), re.I) else f"the {part.group(1).strip().lower()}"
            return done(f"Withdraws {what} from the application{' by ' + name if name else ''}.", kind="list", stage="Withdrawn")
        return done(f"Withdrawn: the application{' by ' + name if name else ''}.", kind="list", stage="Withdrawn")
    if act == "discussion":
        return done(quoted(f"Discusses {noun}", f"Discusses {noun} (no vote listed)"), kind="mention")
    words = short_quote(" ".join((a.get("item") or "").split()), 110)
    return done(quoted(f"Mentions {noun}", f"Mentions {noun} in “{words}”" if quotable(words) else f"Mentions {noun}"), kind="mention", stage="")


TODAY = [None]


def agenda_line(h):
    return item_text(h)["say"]


def full_stop(text):
    """One period at the end, also after a name such as "Corp." """
    return re.sub(r"\.\.$", ".", text)


def quotable(words):
    """Agenda words worth quoting on a page: whole words from the start, no file names or links."""
    return bool(words) and not junk(words) and bool(re.match(r"[A-Z][A-Za-z]", words)) and len(words.split()) >= 4 \
        and words.count(")") <= words.count("(") and not re.search(r"\.pdf\b|https?://|\.docx?\b", words, re.I)


def junk(part):
    letters = sum(c.isalpha() for c in part)
    words = part.split()
    if not words or letters < 0.6 * len(part):
        return True
    if sum(len(w) for w in words) / len(words) < 2.6:
        return True
    upper = sum(c.isupper() for c in part)
    return len(part) > 30 and upper > 0.6 * letters


def clean_quote(snippet, limit=200):
    """The sentence of the agenda that contains the match, without OCR junk, at most ~200 characters."""
    text = " ".join((snippet or "").split())
    text = re.sub(r"(?:^|\s)[e€o]?¢\s*", " ", text).strip()  # a bullet the OCR read as a cent sign
    parts = [p.strip() for p in re.split(r"(?<=[.;:])\s+(?=[A-Z0-9“\"(])|\s+(?=\d{1,2}[.)]\s+[A-Z])", text) if p.strip()]
    good = [p for p in parts if not junk(p)] or parts
    start = next((i for i, p in enumerate(good) if KEYWORDS.search(p)), 0)
    out = good[start]
    for p in good[start + 1:]:
        if len(out) >= 90 or len(out) + len(p) + 1 > limit:
            break
        out += " " + p
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


# ---------------------------------------------------------------- meeting time and place
# Read from the top of the agenda, where towns print the date, time and place of the meeting.
# Both are left out when the header doesn't say them plainly.

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\b\.?", re.I)
STAMP_RE = re.compile(r"(?:received\s+)?by\s+[\w .]{2,40}?\s+at\s+\d{1,2}:\d{2}\s*[ap]m,?\s+[\w/]+(?:\s+\d{1,2},?\s+\d{4})?"
                      r"|\b\d{1,2}:\d{2}\s*[ap]m,\s+[A-Z][a-z]{2}\s+\d{1,2},?\s+\d{4}", re.I)
PLACE_STOP = ("PM|AM|Received|Minutes|Draft|Revised|Amended|Posted|Of|The|In|At|On|To|For|And|Pm|Am|P|A|M|Agenda|Board|Meeting|Hybrid|Select|Selectmen|Selectboard|Planning|"
              "Choose|Elect|Hear|Reports|Fund|Article|Articles|"  # "Choose Town Officers" is a warrant article, not a room
              "Conservation|Commission|Massachusetts|Ma|Warrant|Public|Will|Held|Be|City|Town|Council|Flr|Floor|Notice|"
              "Zoning|Appeals|Committee|Remote|Zoom|Teams|Location|Place|Building|Room|Date|Time|Tuesday|Monday|"
              "Wednesday|Thursday|Friday|Saturday|Sunday|Special|Annual|Fall|Spring|Regular|Open|Session|Via")
PLACE_CORE = (r"(?:City|Town) Council Chambers?|Council Chambers?|Town Hall Auditorium|Town Hall|City Hall|Town Offices?|"
              r"Town Office Building|Municipal (?:Building|Offices|Center|Complex)|Senior Center|Community Center|"
              r"Public Library|Library|Police Station|Fire Station|Fire Headquarters|Middle School|High School|"
              r"Elementary School|School|Meeting Room|Hearing Room|Conference Room|Auditorium|Chambers")
WEAK_CORE = {"meeting room", "hearing room", "conference room", "auditorium", "chambers", "school", "library"}
PLACE_WORDS = re.compile(r"\b(?:Inn|Hotel|Center|Building|Hall|Room|Library|School|Church|Station|Headquarters|Park|Club|Barn)\b"
                         r"|^\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Way|Highway|Hwy)\b\.?$")
PLACE_RE = re.compile(r"((?:(?!(?:" + PLACE_STOP + r")\b)[A-Z][\w'’.-]*\s+){0,3}(?i:" + PLACE_CORE + r")"
                      r"(?:\s+(?:[A-Z][a-z]+\s+)?(?i:(?:meeting\s+|conference\s+|hearing\s+)?room)(?:\s*#?\s*\w{1,4}\b)?)?)")
NOT_THE_MEETING = re.compile(r"(inspection|business hours|available|copies|on file|office hours|clerk'?s office)\W+(?:\w+\W+){0,4}$", re.I)
LABEL_PLACE = re.compile(r"\b(?:meeting\s+)?(?:location|place|building)(?:\s+of\s+meeting)?\s*:\s*\|?\s*", re.I)
ONLINE_RE = re.compile(r"\b(?:zoom|microsoft teams|teams meeting|virtual(?:ly)?|remote meeting|meeting id|passcode|"
                       r"webinar|join online|watch online)\b", re.I)


def date_patterns(iso):
    d = datetime.strptime(iso, "%Y-%m-%d")
    month = MONTHS[d.month - 1]
    return re.compile(
        rf"\b(?:{month}|{month[:3]}\.?)\s+{d.day}(?:st|nd|rd|th)?\b(?:,?\s*{d.year})?"
        rf"|\b0?{d.month}[/-]0?{d.day}[/-](?:{d.year}|{d.year % 100})\b", re.I)


def fmt_time(m):
    hour, minute, ap = int(m.group(1)), m.group(2), m.group(3).lower()
    if not 1 <= hour <= 12 or (minute and int(minute) > 59):
        return ""
    return f"{hour}{'' if not minute or minute == '00' else ':' + minute} {ap}m"


def header_text(header):
    """The top of the agenda with clerks' date stamps removed and ALL CAPS words capitalized."""
    text = STAMP_RE.sub(" ", (header or "")[:1500])
    return re.sub(r"\b[A-Z][A-Z'’.]+\b", lambda m: m.group(0).capitalize() if len(m.group(0)) > 2 else m.group(0), text)


def meeting_time(header, iso):
    """The start time printed next to the meeting date, or after "Time:"."""
    if not header or not iso:
        return ""
    text = STAMP_RE.sub(" ", header[:1500])
    # "5:00 p.m. Executive Session … 6:00 p.m. Return to Open Session": the public part starts at 6
    if re.search(r"\bexecutive\s+session\b", text, re.I):
        om = re.search(r"(\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\.?)\s*[-–:]?\s*(?:return\s+to\s+|reconvene\s+(?:in\s+)?)?open\s+session", text, re.I) \
            or re.search(r"open\s+session\s*(?:at|[-–:])?\s*(\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\.?)", text, re.I)
        if om:
            t = TIME_RE.match(om.group(1))
            if t and fmt_time(t):
                return fmt_time(t)
    m = re.search(r"\btime(?:\s+of\s+meeting)?\s*:\s*", text, re.I)
    if m:
        t = TIME_RE.match(text, m.end())
        if t and fmt_time(t):
            return fmt_time(t)
    for d in date_patterns(iso).finditer(text):
        t = TIME_RE.search(text, d.end(), d.end() + 90)
        if t and fmt_time(t):
            return fmt_time(t)
    return ""


def clean_place(v):
    v = " ".join(v.split()).strip(" ,.-–|:*(")
    v = re.sub(r"^(?:(?:[ap]\.?m\.?|at|in|the|of|in-?person|hybrid|department|office|copy|booklet|packet|agenda|location)\s+)+", "", v, flags=re.I)
    v = re.sub(r"^.*\bMayor\s+", "", v)  # "Dominick Pangallo Mayor City Hall": a name and title from the letterhead
    v = re.sub(r",?\s+in\s+[A-Z][\w .'’-]{2,30},\s*(?:MA|NY|RI|Massachusetts)\b\.?", "", v)  # "…in Plymouth, MA": the page already says where
    if re.match(r"(?i)bos\b", v):
        v = "Select Board meeting room" if re.search(r"(?i)room", v) else ""
    v = v[:1].upper() + v[1:] if v else v
    v = re.sub(r"\b(\w+)\s+\1\b", r"\1", v)
    return v if len(v) <= 60 else v[:60].rsplit(" ", 1)[0]


def meeting_place(header, iso=None):
    """Where the meeting is held: a named room or building (with "or online" for hybrid meetings), or "online"."""
    if not header:
        return ""
    text = header_text(header)
    place = ""
    m = LABEL_PLACE.search(text)
    if m:
        value = re.sub(r"^(?:hybrid\s*[–-]\s*)?(?:(?:zoom|microsoft teams|teams|remote)\s*(?:and|&)\s*)", "",
                       text[m.end():m.end() + 160].strip(" |"), flags=re.I)
        value = re.split(r",|\*|\(|\||\s\d{2,5}\s|\s[A-Z][a-z]+(?:\s+[a-z]+)*\s*:|https?://", value)[0]
        p = PLACE_RE.search(value)
        if p:
            place = p.group(1)
        elif 6 <= len(value.strip()) <= 50 and PLACE_WORDS.search(value.strip()) and not ONLINE_RE.search(value):
            place = value
    if not place:
        start = 0
        if iso:
            d = date_patterns(iso).search(text)
            start = max(0, d.start() - 250) if d else 0
        for p in PLACE_RE.finditer(text, start, min(len(text), start + 650 if start else 700)):
            if NOT_THE_MEETING.search(text[max(0, p.start() - 60):p.start()]):
                continue
            words = p.group(1).split()
            core_only = " ".join(words).lower() in WEAK_CORE
            if core_only:
                continue
            place = p.group(1)
            break
    place = clean_place(place) if place else ""
    online = bool(ONLINE_RE.search(text))
    if place:
        return place + (" or online" if online else "")
    return "online" if online else ""


def is_pdf(g):
    """The crawler read the file: "pdf" and "ocr" (a scanned PDF) say so even when the link has no .pdf."""
    return (g.get("text_source") in ("pdf", "ocr") or g["source_url"].lower().split("?")[0].endswith(".pdf")
            or "(pdf)" in (g.get("document_title") or "").lower())


def day_label(iso, ctx):
    """"Tue Oct 13", with the year only when it isn't this year."""
    d = datetime.strptime(iso[:10], "%Y-%m-%d")
    return d.strftime("%a %b %-d") + ("" if iso[:4] == ctx.today[:4] else d.strftime(", %Y"))


def meeting_board(m):
    if m["source"] == "massdep_wetlands":
        return "Wetlands filing to the state"
    if m["board_key"] == "town_meeting":
        return "Town Meeting"
    return m["board"][:1].upper() + m["board"][1:]


def quote_key(q):
    return re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()[:80]


def overlaps(q, quotes):
    """True when q repeats one of quotes: the same passage, two cuts of one passage, or the same project named
    the same way (a street address, or a name like "Smart Growth Overlay" or "Federal Pond Solar")."""
    a = re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()
    names_a = project_names(q)
    for other in quotes:
        b = re.sub(r"[^a-z0-9]+", " ", (other or "").lower()).strip()
        if a[:80] == b[:80] or (len(a) > 40 and a[6:66] in b) or (len(b) > 40 and b[6:66] in a):
            return True
        names_b = project_names(other)
        if any(x == y or (len(x) >= 10 and x in y) or (len(y) >= 10 and y in x) for x in names_a for y in names_b):
            return True  # "Smart Growth Overlay" and "Smart Growth Overlay District" name one project
    return False


ADDRESS_RE = re.compile(r"\b\d{1,5}[A-Z]?(?:-\d+)? [A-Z][a-z]+(?: [A-Z][a-z]+)? (?:Road|Rd|Street|St|Avenue|Ave|Lane|Ln|Drive|Dr|Way|Highway|Hwy|Route|Rte|Turnpike|Pike|Boulevard|Blvd|Place|Pl|Circle|Court|Ct)\b\.?")
NAME_RE = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+){1,3})\b")
GENERIC_NAME_WORDS = {"Special", "Permit", "Site", "Plan", "Review", "Public", "Hearing", "Zoning", "Bylaw", "Board", "Town", "Meeting",
                      "Planning", "Commission", "Application", "Discussion", "Vote", "Continued", "Notice", "Intent", "Conservation",
                      "Select", "Council", "City", "Map", "Lot", "Assessor", "Assessors", "Chapter", "Section", "Article", "The",
                      "Applicant", "Appeals", "Order", "Conditions", "Request", "Approval", "Decision", "Minutes", "Agenda", "New",
                      "Old", "Business", "Annual", "Amended", "Definitive", "Subdivision", "Variance", "Appeal", "General", "Law",
                      "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "January", "February", "March", "April", "May",
                      "June", "July", "August", "September", "October", "November", "December", "Massachusetts", "County",
                      "Road", "Street", "Avenue", "Lane", "Drive", "Way", "Highway", "Route", "Turnpike", "Boulevard", "Place",
                      "Circle", "Court"}


def project_names(text):
    """The addresses and proper names ("Smart Growth Overlay", "Federal Pond Solar") in an agenda passage that
    identify a project, not the agenda's furniture."""
    out = {m.group(0).rstrip(".").lower() for m in ADDRESS_RE.finditer(text or "")}
    for m in NAME_RE.finditer(text or ""):
        words = m.group(1).split()
        if sum(w in GENERIC_NAME_WORDS for w in words) <= len(words) - 2:
            out.add(" ".join(w for w in words if w not in GENERIC_NAME_WORDS).lower())
    return out


CANCELLED_DOC = re.compile(r"\bcancel+ed\b", re.I)
MEETING_CANCELLED = re.compile(r"meeting\s+(?:is\s+|has\s+been\s+|was\s+)?cancel+ed|cancel+ed\s+meeting|\bcancel+ed\s*[-–—]\s*next\s+meeting", re.I)


def group_meetings(ctx, hits):
    """Hits grouped by meeting (town, board, date), in the order given. A meeting keeps one sentence per
    agenda item (repeats merged), most important first, its time and place from the agenda header, and
    its agenda documents."""
    out = {}
    for h in hits:
        date_ = (h.get("meeting_date") or "")[:10]
        key = (h["state"], h["town"], h.get("source") == "massdep_wetlands", h.get("board_key") or board_label(h), date_)
        m = out.get(key)
        if m is None:
            header = ctx.headers.get(h["source_url"], "")
            place = meeting_place(header, date_ or None)
            cancelled = bool(CANCELLED_DOC.search(h.get("document_title") or "") or MEETING_CANCELLED.search(header[:900]))
            if h.get("board_key") == "town_meeting" and place in ("online", ""):
                place = ""  # a Town Meeting is held in person; say nothing rather than guess
            m = out[key] = {"id": "m-" + slugify(f"{h['town']}-{board_label(h)}-{date_ or 'warrant'}"),
                            "state": h["state"], "town": h["town"], "board": board_label(h), "board_key": h.get("board_key"),
                            "date": date_, "source": h.get("source"), "lines": {}, "docs": [], "found": h.get("first_seen") or "",
                            "cancelled": cancelled,
                            "topics": [], "time": meeting_time(header, date_), "place": place}
        t = item_text(h)
        name, _ = find_name(" ".join((h.get("snippet") or "").split()))
        entry = m["lines"].setdefault(t["say"], {"quotes": [], "new": False, "topics": [], "note": t["note"], "kind": t["kind"],
                                                 "key": t.get("key") or (name or find_address(h.get("snippet") or "")).lower(),
                                                 "who": who_label(h), "no": t.get("no", ""), "hit": h["id"], "rank": t.get("rank", 60),
                                                 "subj": t.get("subj", ""), "brief": t.get("brief"),
                                                 "stage": t.get("stage", ""), "facts": list(t.get("facts") or []),
                                                 "fact_pairs": list(t.get("fact_pairs") or []),
                                                 "seen": h.get("first_seen") or "", "url": h["source_url"]})
        nb = t.get("brief")
        if nb and not nb.get("duplicate_of") and (entry.get("brief") or {}).get("duplicate_of"):
            entry.update({"brief": nb, "hit": h["id"], "stage": t.get("stage", ""), "facts": list(t.get("facts") or []),
                          "fact_pairs": list(t.get("fact_pairs") or [])})
        entry["topics"] += [x for x in item_topics(h) if x not in entry["topics"]]
        q = t.get("quote")
        if q and not overlaps(q, [x for v in m["lines"].values() for x in v["quotes"]]):
            entry["quotes"].append(q)
        entry["new"] = entry["new"] or ctx.is_new(h)
        entry["note"] = entry["note"] or t["note"]
        link = h.get("doc_url") or h["source_url"]  # the live file when the town re-posted the agenda
        if link not in [d["url"] for d in m["docs"]]:
            m["docs"].append({"url": link, "pdf": is_pdf(h), "title": h.get("document_title") or ""})
        if h.get("first_seen") and (not m["found"] or h["first_seen"] < m["found"]):
            m["found"] = h["first_seen"]
        m["topics"] += [x for x in item_topics(h) if x not in m["topics"]]
    for m in out.values():
        m["lines"] = tidy_lines(m["lines"], m["board_key"] == "town_meeting")
        # A time or place the agenda header didn't give up, from a written brief (the writers read the whole document).
        for v in m["lines"].values():
            b = v.get("brief") or {}
            if not m["time"] and b.get("when_time"):
                t = TIME_RE.search(b["when_time"])
                if t and fmt_time(t):
                    m["time"] = fmt_time(t)
            # Where to watch from home, when the agenda says: a cable channel or a YouTube stream (from the write-up
            # or the top of the agenda itself).
            head_text = " ".join(ctx.headers.get(d["url"], "") for d in m["docs"]) if hasattr(ctx, "headers") else ""
            if b.get("when_place") or b.get("quote") or head_text:
                for w in re.findall(r"(?:cable\s+)?channel\s*\d+|youtube|facebook\s+live|livestream", f"{b.get('when_place') or ''} {b.get('quote') or ''} {head_text}", re.I):
                    w = re.sub(r"^cable\s+", "", w, flags=re.I)
                    w = "YouTube" if w.lower() == "youtube" else w[0].upper() + w[1:]
                    if w not in m.setdefault("watch", []):
                        m["watch"].append(w)
            # No place, or "online" for what the writer read as a room plus a Zoom link (a hybrid meeting),
            # or a place with no room when the writer's names one ("Meeting Room #1, Carver Town Hall").
            room_in_place = re.search(ROOM_WORDS, m["place"] or "")
            addr_in_place = re.search(r"\d", m["place"] or "")
            if (b.get("when_place") and m["source"] != "massdep_wetlands"
                    and (m["place"] in ("", "online") or (not room_in_place and re.search(ROOM_WORDS, b["when_place"]))
                         or (not addr_in_place and re.search(r"\b\d{1,5}\s+[A-Z][a-z]+", b["when_place"])))):
                place = short_place(b["when_place"])
                # Only a real place (a hall, room, school, street or address), not a writer's description of the setup.
                named = re.search(r"\b(?:hall|room|cent(?:er|re)|school|street|st\.|road|rd\.|avenue|ave\.|drive|lane|way|"
                                  r"building|library|office|station|chambers|complex|house|annex|church|academy)\b|\b\d{1,5} [A-Z]", place, re.I)
                vague = re.search(r"not (?:stated|given|listed|named)|in[- ]person|\bTBD\b|to be announced", place, re.I)
                hybrid = bool(re.search(r"\b(?:zoom|online|remote|hybrid|virtual|webinar|teams)\b", b["when_place"], re.I))
                if place and named and not vague and not re.fullmatch(r"(?:zoom|online|remote|virtual)[^a-z]*", place, re.I):
                    # a Town Meeting's Zoom is for speaking by permission, not for attending; and the link is not ours to promise
                    online = ", or on Zoom" if re.search(r"\bzoom\b", b["when_place"], re.I) else ", or join online"
                    m["place"] = place + (online if hybrid and m["board_key"] != "town_meeting" else "")
                elif hybrid and re.search(r"in[- ]person", b["when_place"], re.I):
                    m["place"] = "In person and online (the agenda doesn’t say which room)"
    for m in out.values():
        # a town that posts a "Revised Agenda" beside the original: the revised one is the link
        m["docs"].sort(key=lambda d: not re.search(r"revis|amend|updat", d.get("title") or "", re.I))
    return list(out.values())


ROOM_WORDS = re.compile(r"\b(?:room|rm\.?|chambers?|auditorium|cafeteria|gym(?:nasium)?|suite|floor|hearing room|selectmen.s meeting room)\b", re.I)


def short_place(text):
    """The first clause of a written place, at most about 70 characters: "Plymouth North High School at 41 Obery
    Street in Plymouth" from a sentence that goes on to name the webcast."""
    place = re.split(r"\s*;\s*", text.strip())[0]
    place = re.sub(r",?\s+and (?:Zoom|online|remote|by video|via Zoom)\b.*$", "", place, flags=re.I)
    if len(place) > 70:
        place = place[:70].rsplit(",", 1)[0]
    if place.count("(") > place.count(")"):  # cut inside a parenthesis: "Town Hall (hybrid" -> "Town Hall"
        place = place[:place.rfind("(")]
    return place.strip(" ,")


def item_topics(h):
    """The hit's topics plus any other subject its agenda item names (a clean-energy zoning article that
    covers battery storage is a battery storage item too)."""
    topics = list(h.get("topics", []))
    a = ANALYSIS.get(h.get("id"))
    if a:
        for t in ("solar", "battery_storage", "data_center"):
            if t not in topics and t in TR.SUBJECT_RE and TR.SUBJECT_RE[t].search(a["item"]):
                topics.append(t)
        rule_acts = ("town_meeting", "warrant_review", "bylaw_hearing", "bylaw_draft", "adopt")
        if "clean_energy_siting" in topics and a["action"] in rule_acts and "battery_storage" not in topics:
            topics.append("battery_storage")
    return topics


def merge_entry(into, entry):
    for q in entry["quotes"]:
        if not overlaps(q, into["quotes"]):
            into["quotes"].append(q)
    if not into.get("facts"):
        into["facts"], into["fact_pairs"] = entry.get("facts") or [], entry.get("fact_pairs") or []
    into["stage"] = into.get("stage") or entry.get("stage") or ""
    if entry.get("stage") in ("Vote", "Final vote", "Hearing") and into["stage"] in ("", "Discussion"):
        into["stage"] = entry["stage"]  # a sentence that found the vote or hearing outranks one that didn't
    into["topics"] += [t for t in entry["topics"] if t not in into["topics"]]
    into["new"] = into["new"] or entry["new"]
    into["note"] = into["note"] or entry["note"]


def tidy_lines(lines, town_meeting=False):
    """One meeting's sentences without repeats, most important first. Sentences about the same agenda
    item (the same project, address, article number or item) keep the most important one; a sentence
    contained in a longer one joins it; a sentence that only quotes the agenda is dropped when another
    sentence already shows that quote."""
    def core(text):
        return (text.lower().replace(" (continued from an earlier meeting)", "").rstrip(".")
                .replace(" will vote on ", " will discuss ").replace("zoning ordinance", "zoning bylaw"))
    named = {}
    groups = defaultdict(list)
    for k in sorted(lines, key=lambda k: (lines[k]["rank"], lines[k]["kind"] != "brief", lines[k]["kind"] != "act", -len(k))):
        if lines[k]["key"]:
            groups[lines[k]["key"]].append(k)
        else:
            named[k] = lines[k]
    for keys in groups.values():
        best = lines[keys[0]]
        say = keys[0]
        # "...review a Town Meeting article about solar rules" and "...about clean-energy permit rules" for
        # one article: one line about both.
        lead = None if best["kind"] == "brief" else re.match(r"^(.* about )([^“:]+)\.$", say)
        if lead:
            subjects = [lead.group(2)]
            for k in keys[1:]:
                mm = re.match(r"^(.* about )([^“:]+)\.$", k)
                if mm and mm.group(1) == lead.group(1) and mm.group(2) not in subjects:
                    subjects.append(mm.group(2))
            say = f"{lead.group(1)}{join_and(subjects)}."
        for k in keys[1:]:
            merge_entry(best, lines[k])
        named[say] = best
    # The same subject as a moratorium or ban at this meeting: one article, one line.
    for k in sorted(named, key=lambda k: named[k]["rank"]):
        if k not in named or named[k]["rank"] >= 10:
            continue
        for other in [o for o in named if o != k and named[o]["rank"] >= 10 and named[o].get("subj") == named[k].get("subj")
                      and named[o]["kind"] not in ("list", "brief")]:
            merge_entry(named[k], named.pop(other))
    acts = [k for k in named if named[k]["kind"] not in ("mention", "brief")]
    for short in sorted(acts, key=lambda k: (len(core(k)), " will vote on " in k)):
        longer = next((k for k in acts if k != short and k in named and core(short) in core(k)), None)
        if longer and short in named:
            merge_entry(named[longer], named.pop(short))
    # One warrant article, one line: two write-ups of "Article 19" (from two windows of one warrant) print once.
    by_article = {}
    for k in sorted(named, key=lambda k: named[k]["rank"]):
        art = re.search(r"\bArticle (\d+)\b", k)
        if not art or named[k]["kind"] == "mention":
            continue
        if art.group(1) in by_article:
            merge_entry(named[by_article[art.group(1)]], named.pop(k))
        else:
            by_article[art.group(1)] = k
    shown = set()
    out = {}
    for k in sorted(named, key=lambda k: (named[k]["kind"] == "mention", named[k]["rank"])):
        v = named[k]
        qs = {quote_key(q) for q in v["quotes"]}
        if v["kind"] == "mention" and qs and qs <= shown:
            continue
        if v["kind"] == "mention" and not qs and len(named) > 1:
            continue  # a passing mention with nothing worth quoting, next to real items
        shown |= qs
        out[k] = v
    return dict(sorted(out.items(), key=lambda kv: kv[1]["rank"]))


def posted_text(ctx, m):
    """"Agenda posted by Oct 12" only when we know it: we check every day, so a document first seen after
    the state's first sweep went up within a day of that. Documents found by the first sweep, or first
    seen after the meeting, get no posting date."""
    if not m["found"] or not ctx.known_posting(m["state"], m["found"], m["date"]):
        return ""
    what = "Filed" if m["source"] == "massdep_wetlands" else "first seen"
    return f"{what} {datetime.strptime(m['found'][:10], '%Y-%m-%d').strftime('%b %-d')}"


def days_ahead_text(n):
    """"9 days before the meeting", "the day before the meeting", "on the day of the meeting"."""
    if n is None or n < 0:
        return ""
    if n == 0:
        return "on the day of the meeting"
    if n == 1:
        return "the day before the meeting"
    return f"{n} days before the meeting"


def proof_facts(ctx, m):
    """(first seen date, days before the meeting) when we know the posting day (known_posting), else (None, None)."""
    if not m.get("found") or not ctx.known_posting(m["state"], m["found"], m.get("date")):
        return None, None
    seen = datetime.strptime(m["found"][:10], "%Y-%m-%d").date()
    n = (date.fromisoformat(m["date"][:10]) - seen).days if m.get("date") else None
    return seen, n


def proof_text(ctx, m, short=False):
    """"First seen Oct 12, 9 days before the meeting": the proof that the item was public in time. Empty when the
    posting day is not known (found by a state's first sweep, or first seen after the meeting)."""
    seen, n = proof_facts(ctx, m)
    if not seen:
        return ""
    what = "Filed" if m["source"] == "massdep_wetlands" else "First seen"
    ahead = days_ahead_text(n)
    if short and n is not None and n >= 2:
        ahead = f"{n} days ahead"
    return f"{what} {seen.strftime('%b %-d')}" + (f", {ahead}" if ahead else "")


def item_page(ctx, m, entry=None):
    """The PDF page that holds the row's item, when tools/hit_pages.py found it in the agenda the row links to."""
    d = m["docs"][0] if m.get("docs") else None
    if not d or not d.get("pdf"):
        return None
    if entry is None:
        entry = main_line(ctx, m)[1]
    hid = (entry or {}).get("hit")
    page = ctx.hit_pages.get(hid or "")
    if not page:
        return None
    h = hit_of(ctx, entry)
    if h and d["url"] not in (h.get("source_url"), h.get("doc_url")):
        return None  # the row links another document than the one the page was found in
    return int(page)


def page_href(url, page):
    return f"{url}#page={page}" if page and url and "#" not in url else url


def place_text(place):
    """"Online meeting", or "Carver Town Hall, or join online" for a hybrid meeting."""
    if place == "online":
        return "Online meeting"
    place = re.sub(r",?\s+in\s+[A-Z][\w .'’-]{2,30},\s*(?:MA|NY|RI|Massachusetts)\b\.?", "", place)  # the page already says which town
    return place[:-len(" or online")] + ", or join online" if place.endswith(" or online") else place


def when_text(ctx, m):
    return day_label(m["date"], ctx) + (f", {m['time']}" if m["time"] else "") if m["date"] else ""


def short_quote(q, limit=220):
    q = (q or "").strip()
    if len(q) <= limit:
        return q
    return q[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def citation(ctx, m, entry=None):
    """Town, board, document and date, the item number, a short quote, the date we read it and the link."""
    url = m["docs"][0]["url"] if m["docs"] else ""
    if m["source"] == "massdep_wetlands":
        doc = f"Wetlands filing with the state, {fmt_date(m['date'])}" if m["date"] else "Wetlands filing with the state"
    elif m["board_key"] == "town_meeting":
        doc = f"Town Meeting warrant for {fmt_date(m['date'])}" if m["date"] else "Town Meeting warrant"
    else:
        doc = f"{meeting_board(m)}. Agenda for the meeting of {fmt_date(m['date'])}" if m["date"] else f"{meeting_board(m)}. Agenda"
    text = f"{m['town']}, {m['state']}, {doc}"
    if entry:
        if entry.get("no"):
            text += f", {entry['no']}"
        if entry.get("quotes"):
            text += f": “{short_quote(entry['quotes'][0])}”"
        url = entry.get("url") or url
        if entry.get("seen"):  # the day we first read the document ("Checked" on the page is the town's latest check)
            return f"{text}. Read {fmt_date(entry['seen'][:10])}. {url}"
    return f"{text}. {url}"


def tag_text(topics, state=None):
    tags = topic_tags(topics, state)
    return ", ".join([tags[0]] + [t.lower() for t in tags[1:]]) if tags else ""


SPEAK_TEXT = "Public hearing: anyone can attend and ask to speak."
SPEAK_COMMENT = "The agenda has a public comment period: anyone can attend and ask to speak then. It prints no other rule."
SPEAK_TM = "Town Meeting: the town’s voters decide. Ask the town clerk how others may speak."
SPEAK_NO = "The agenda lists no public comment on this item; ask the town clerk."
# In a list the rule is one short line under the items; the meeting's own page prints the full wording in the ticket.
SPEAK_TM_REP = "Representative Town Meeting: elected members vote. Ask the town clerk how others may speak."
SPEAK_SHORT = {SPEAK_TEXT: "Public hearing: anyone can attend and ask to speak.",
               SPEAK_TM_REP: "Representative Town Meeting: elected members vote.",
               SPEAK_COMMENT: "Public comment period on the agenda: anyone can attend and speak then.",
               SPEAK_TM: "Town Meeting: the town’s voters decide."}


def for_town(text, state, town):
    """A city has a city clerk: the default wording says so when the municipality is one. A county, township or
    village (Virginia, Maryland, Michigan, Ohio) gets its own clerk, hall and noun."""
    if not text:
        return text
    t = place(state, town)
    if f"{state}:{town}" in CITIES or (t and place_kind(t) == "city"):
        return (text.replace("town clerk", "city clerk").replace("Town clerk", "City clerk").replace("Town Clerk", "City Clerk")
                .replace("town hall", "city hall").replace("Town Hall", "City Hall"))
    if t and place_kind(t) in ("county", "township", "village"):
        clerk, hall, noun = clerk_phrase(t), hall_phrase(t), place_noun(t)
        text = (text.replace("the town clerk", clerk).replace("The town clerk", first_up(clerk))
                .replace("Town Clerk", first_up(clerk[4:]) if clerk.startswith("the ") else clerk)
                .replace("the town hall", hall).replace("Town Hall", hall).replace("town hall", hall))
        text = re.sub(r"\bthe town(’s)?\b", lambda mt: f"the {noun}{mt.group(1) or ''}", text)
        text = re.sub(r"\bThe town(’s)?\b", lambda mt: f"The {noun}{mt.group(1) or ''}", text)
    return text


def for_place(text, state, town):
    """for_town for the places whose kind is a county, township or village only: the spots that print the shared
    wording as it is for Massachusetts, New York and Rhode Island rows (their cities included) keep doing so."""
    t = place(state, town)
    return for_town(text, state, town) if t and t.get("state") in KIND_STATES else text


def md_signup_office(state, town, board=""):
    """Maryland county councils and the M-NCPPC planning boards take speakers who sign up ahead: the office to sign up
    with, or "" where people sign up in the room (everywhere else)."""
    t = place(state, town)
    if state != "MD" or not t or not (place_kind(t) == "county" or t.get("zoning_power") == "county"):
        return ""
    if re.search(r"planning board", board or "", re.I):
        return "the Planning Board’s office"
    c = t if place_kind(t) == "county" else {"state": "MD", "county": t.get("county"), "listings": []}
    return "the County Commissioners’ office" if md_commissioners(c) else "the Council’s office"


def speak_default(state, town, board=""):
    """The hearing line when the agenda gives no rule of its own."""
    office = md_signup_office(state, town, board)
    if office:
        return f"Public hearing: sign up with {office} to speak."
    return for_town(SPEAK_TEXT, state, town)


def speak_anyone(m):
    """"Anyone can go and speak.", or Maryland's sign-up version, for the row's sentence."""
    office = md_signup_office(m.get("state") or "", m.get("town") or "", m.get("board") or "")
    if office:
        return f"Anyone can speak after signing up with {office}."
    return "Anyone can go and speak."


def clerk_link(ctx, state, town):
    """How to reach the town clerk: a phone number when we have one, and the town's website."""
    t = ctx.town_by_id.get(f"{state}:{town}") or {}
    phone = clerk_phone(t) if t else ""
    parts = []
    if phone:
        parts.append(f"Town clerk: {e(phone)}.")
    if t.get("website"):
        parts.append(f'<a href="{e(t["website"])}" rel="nofollow noopener" target="_blank">{e(town)}’s website</a> lists the clerk’s office.')
    return " ".join(parts)


def report_link(m, text=""):
    about = f"{m['town']}, {meeting_board(m)}" + (f", {fmt_date(m['date'])}" if m["date"] else "") + (f": {text}" if text else "")
    return f'<a class="report-link" href="/contact?about={quote(about[:300], safe="")}">Report a problem</a>'


def speak_short(m, entry):
    """One short sentence on speaking for a shared line, when the item is a live hearing or a Town Meeting vote."""
    stage = str(entry.get("stage") or "")
    if m.get("cancelled") or stage.startswith(("Postponed", "Asks to postpone", "Canceled", "Withdrawn")):
        return ""
    if m.get("board_key") == "town_meeting":
        return ("Representative Town Meeting’s elected members decide." if f"{m['state']}:{m['town']}" in REP_TM
                else "Town Meeting’s voters decide.")
    b = entry.get("brief") or {}
    if b.get("can_speak") is True and b.get("how_to_speak") and len(b["how_to_speak"]) <= 140:
        return b["how_to_speak"]
    if b.get("can_speak") is True or stage == "Hearing":
        return "Anyone can attend and ask to speak."
    return ""


def share_text(ctx, m, first, entry=None, more=()):
    """Ready to paste into Facebook or a text: the meeting, its day, time and place, its items (the first
    line, then up to two more), and how to speak."""
    when = when_text(ctx, m)
    place = place_text(m["place"]) if m["place"] and m["source"] != "massdep_wetlands" else ""
    head = f"{m['town']} {meeting_board(m)}" + (f", {when}" if when else "") + (f", {place}" if place else "")
    text = f"{head}."
    for t in ([first] if first else []) + list(more)[:2]:
        text += f" {plain_say(t)}"
        if not text.endswith((".", "!", "?", "”")):
            text += "."  # a headline carries no final period; the sentence after it needs one
    rule = speak_short(m, entry) if entry is not None else ""
    return f"{text} {for_town(rule, m['state'], m['town'])}" if rule else text


def meeting_share_url(ctx, m):
    """Upcoming meetings have their own small page (/m/...) so a shared link shows that meeting in the preview."""
    if m["date"] and m["date"] >= ctx.today:
        return f"{BASE_URL}/m/{m['id'][2:]}"
    return f"{BASE_URL}{town_path(m['state'], m['town'])}#{m['id']}"


def fact_pairs(entry, state=None):
    """The item's facts, labelled: Topics, then Where, Size, Applicant or Sponsor."""
    pairs = [("Topics", tag_text(entry["topics"], state))] if entry.get("topics") else []
    pairs += entry.get("fact_pairs") or [("Details", x) for x in (entry.get("facts") or []) if x]
    seen, out = set(), []
    for k, v in pairs:
        if v and str(v).lower() not in seen:
            seen.add(str(v).lower())
            out.append((k, str(v)))
    return out


def facts_text(entry, state=None):
    """The grey facts line under an item, in a fixed order: topics, then where, size, who or permit type."""
    parts = [tag_text(entry["topics"], state)] + [str(x) for x in (entry.get("facts") or []) if x]
    seen, out = set(), []
    for x in parts:
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def et_when(iso):
    """"Oct 16, 7:07 am" in Eastern time, from an ISO timestamp: when we read a town's listing."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except (ValueError, AttributeError):
        return ""
    return f"{dt.strftime('%b')} {dt.day}, {dt.strftime('%-I:%M %p').lower()}"


def headline(text):
    """A headline carries no final period (the written briefs already drop theirs); abbreviations keep it.
    The status word beside it says "Discussion", so "(no vote listed)" goes; a Town Meeting vote reads one way."""
    text = text.replace(" (no vote listed)", "").replace("; no vote listed)", ")")
    text = re.sub(r"\.\s+Vote \((Article \d+)\)$", r": vote (\1)", text)
    # Subject first, as the written briefs read: "Discusses a zoning change" -> "A zoning change: discussion",
    # "Holds a hearing on a solar farm at 5 Main St" -> "A solar farm at 5 Main St: hearing" (lines with a quote stay).
    if "“" not in text and ":" not in text:
        m = re.match(r"^(Discusses|Holds a hearing on|Votes on|Decides on) (.+?)\.?$", text)
        if m:
            what = m.group(2)
            what = what[0].upper() + what[1:]
            text = f"{what}: {'discussion' if m.group(1) == 'Discusses' else 'hearing' if m.group(1).startswith('Holds') else 'vote'}"
    if re.search(r"[a-z0-9)”\"]\.$", text) and not re.search(r"\b(?:St|Rd|Ave|Dr|Ln|Blvd|Mt|No|Art|Sec|Inc|Corp|LLC|Co)\.$", text):
        return text[:-1]
    return text


STATUS_SHOWN = [(re.compile(r"^Postponed to "), "Moved to "), (re.compile(r"^Postponed$"), "Moved, no date given"),
               (re.compile(r"^Asks to postpone"), "Asked to move")]
# the status word a line starts with, when the tag beside it already says so
STATUS_PREFIX = re.compile(r"^(?:Postponed|Canceled|Cancelled|Withdrawn|Asks to postpone|Asked to move|Moved)(?:\s+to\s+\w{3} \w{3} \d{1,2}(?:, \d{4})?)?:\s*")


def stage_class(stage):
    """One status vocabulary: a filled dot when the board acts (vote, hearing), a hollow dark dot for a possible
    vote, an amber tag when the date moves, grey for canceled or withdrawn, a hollow grey dot otherwise."""
    if stage.startswith(("Postponed", "Asks to postpone", "Moved", "Asked to move")):
        return "stage moved"
    if stage.startswith(("Canceled", "Withdrawn")):
        return "stage off"
    if stage.startswith("Possible vote"):
        return "stage maybe"
    if stage.startswith(("Vote", "Hearing", "Final vote", "Decided")):
        return "stage act"
    return "stage"


def stage_word(stage):
    for rx, to in STATUS_SHOWN:
        stage = rx.sub(to, stage)
    return stage


def stage_html(entry, m, ctx):
    """The item's status in the one vocabulary (stage_class), as words a person uses ("Moved to Wed Nov 4")."""
    stage = entry.get("stage") or ""
    if not stage:
        return ""
    return f'<span class="{stage_class(stage)}">{e(stage_word(stage))}</span>'


def speak_line(m, short=False):
    """One line per meeting about speaking, only when an item is a hearing that isn't postponed, canceled
    or withdrawn. `short`: the list wording (SPEAK_SHORT) for the site's own sentences."""
    line = speak_line_full(m)
    if short and line:
        for full, brief_form in SPEAK_SHORT.items():
            if line == full or line == for_town(full, m["state"], m["town"]):
                return brief_form
    return line


def speak_rule(m):
    """The agenda's own words on speaking, from the write-ups (at most two rules, said once each); "" when it gives none.
    Lists print only this; the meeting's own page prints speak_line in its ticket."""
    if m.get("cancelled"):
        return ""
    rules = []
    for v in m["lines"].values():
        if str(v.get("stage") or "").startswith(("Postponed", "Asks to postpone", "Canceled", "Withdrawn")):
            continue
        b = v.get("brief") or {}
        rule = b.get("how_to_speak")
        if b.get("can_speak") is True and rule and quote_key(rule)[:40] not in {quote_key(r)[:40] for r in rules}:
            rules.append(rule)
    return for_town(" ".join(rules[:2]), m["state"], m["town"]) if rules else ""


def speak_line_full(m):
    entries = [v for v in m["lines"].values()
               if not str(v.get("stage") or "").startswith(("Postponed", "Asks to postpone", "Canceled", "Withdrawn"))]
    rules = []
    for v in entries:
        b = v.get("brief") or {}
        rule = b.get("how_to_speak")
        # two write-ups of one agenda give the same rule in slightly different words: print it once
        if b.get("can_speak") is True and rule and quote_key(rule)[:40] not in {quote_key(r)[:40] for r in rules}:
            rules.append(rule)
    if rules:
        return for_town(" ".join(rules[:2]), m["state"], m["town"])
    if m.get("board_key") == "town_meeting" and entries:
        return SPEAK_TM_REP if f"{m['state']}:{m['town']}" in REP_TM else SPEAK_TM
    if any(re.search(r"\bhearing\b", str(v.get("stage") or ""), re.I) and not (v.get("brief") or {}).get("can_speak") is False
           for v in entries):
        return speak_default(m["state"], m["town"], m.get("board") or "")
    if any((v.get("brief") or {}).get("can_speak") is True for v in entries):
        return SPEAK_COMMENT  # a vote or discussion with a public comment item on the agenda, not a hearing
    if entries and m.get("board_key") != "town_meeting":
        if county_meeting(m):  # a county body's agenda: its office, not the township's clerk, knows
            return SPEAK_NONE.replace("the town clerk", "the county planning office")
        return for_place(SPEAK_NONE, m["state"], m["town"])
    return ""


SPEAK_NONE = "No public hearing is listed. The agenda doesn’t say whether you can comment; the town clerk would know."


def meeting_head(ctx, m, show_town=True, with_board=True, with_when=True, doc_link=""):
    """"Carver · Planning Board · Town Hall Room 1": the line above a meeting's items. In a list the day is
    printed once above the day's meetings and the time sits in its own column, so `with_when` is off there."""
    parts = []
    if show_town:
        st = f", {m['state']}" if m["state"] != "MA" else ""
        parts.append(f'<span class="meet-town">{ctx.town_link(m["state"], m["town"])}{e(st)}</span>')
    if with_board:
        parts.append(f"<span>{e(meeting_board(m))}</span>")
    when = when_text(ctx, m)
    if with_when and m["date"]:
        parts.append(f'<span class="meet-day"><time datetime="{m["date"]}">{e(when)}</time></span>')
    elif with_when and m["board_key"] == "town_meeting":
        parts.append('<span class="meet-day">Date not found on the warrant</span>')
    if m.get("cancelled"):
        parts.append('<span class="meet-canceled">Canceled by the town</span>')
    if m["place"] and m["source"] != "massdep_wetlands":
        parts.append(f'<span class="meet-place">{e(place_text(m["place"]))}</span>')
    if doc_link:  # the short list puts the agenda link on the meeting's top line (under the place on a phone)
        parts.append(f'<span class="meet-doc">{doc_link}</span>')
    return " ".join(parts)


# Plain words for the terms an agenda uses, printed on a meeting's own page when its items use them (the first four).
TERMS = [
    (re.compile(r"\bnotice of intent\b|\bNOI\b", re.I), "Notice of Intent",
     "the application for a wetlands permit, filed with the Conservation Commission"),
    (re.compile(r"\bcontinu(?:ed|ance)\b", re.I), "Continued", "put off to a later meeting; a continuance is the request to do that"),
    (re.compile(r"bordering vegetated wetland|\bBVW\b", re.I), "Bordering Vegetated Wetland",
     "a wet, plant-covered area along a stream, pond or marsh, protected by state law"),
    (re.compile(r"\bdual[\s-]use\b", re.I), "Dual-use", "solar panels raised high enough that farming goes on underneath"),
    (re.compile(r"\bground[\s-]mounted\b", re.I), "Ground-mounted", "panels on frames in a field, not on a roof"),
    (re.compile(r"\bassessors?.? map\b|\bmap \d+,? lots? \d+", re.I), "Assessors Map and Lot", "the town’s own number for the piece of land"),
    (re.compile(r"\bDEP file\b|\bMassDEP file\b", re.I), "DEP File #", "the state environmental agency’s number for the wetlands filing"),
    (re.compile(r"\border of conditions\b|\bOOC\b"), "Order of Conditions", "the wetlands permit, with the rules the work must follow"),
    (re.compile(r"\bbuffer zone\b", re.I), "Buffer Zone", "the land next to a wetland (the first 100 feet under state law; towns set their own lines inside it), where work needs the Conservation Commission’s review"),
    (re.compile(r"request for determination|determination of applicability|\bRDA\b", re.I), "Request for Determination",
     "asks the Conservation Commission whether the wetlands law applies to a piece of work"),
    (re.compile(r"\bcomprehensive permit\b|\b40B\b", re.I), "Comprehensive permit",
     "the state’s 40B permit: one permit from the Zoning Board of Appeals for housing with affordable units, which can override local zoning"),
    (re.compile(r"\b40R\b|smart growth", re.I), "40R district",
     "a smart-growth zoning district for denser housing with a share kept affordable, which the state pays the town to adopt"),
    (re.compile(r"\bspecial permit\b", re.I), "Special permit", "permission the zoning bylaw lets a board grant for a use it allows only with conditions"),
    (re.compile(r"\bsite plan\b", re.I), "Site plan review", "the board’s check of a project’s layout, parking, drainage and lighting"),
    (re.compile(r"\bvariance\b", re.I), "Variance", "permission to depart from a zoning rule because the lot’s shape, size or ground makes the rule a hardship"),
    (re.compile(r"\boverlay district\b", re.I), "Overlay district", "a zoning layer with extra rules on top of the zone underneath"),
    (re.compile(r"\bmoratori", re.I), "Moratorium", "a temporary ban"),
    (re.compile(r"\bdecommission", re.I), "Decommissioning", "taking a project down at the end of its life and restoring the land"),
    (re.compile(r"\bBESS\b"), "BESS", "large batteries that store electricity and feed it back to the grid (a battery energy storage system)"),
    (re.compile(r"battery energy storage", re.I), "Battery energy storage", "large batteries that store electricity and feed it back to the grid (a battery energy storage system)"),
    (re.compile(r"\binterconnection\b", re.I), "Interconnection", "connecting a project to the electric grid"),
    (re.compile(r"\bPILOT\b|payments? in lieu of tax", re.I), "PILOT",
     "a payment in lieu of taxes: a yearly payment the owner and the town agree on instead of property tax"),
    (re.compile(r"\b61A\b", re.I), "Chapter 61A", "the farmland tax break; when the land leaves farming, the town has a right of first refusal to buy it"),
    (re.compile(r"\bANR\b|approval not required", re.I), "ANR plan",
     "an “approval not required” plan: a lot division along an existing road that the Planning Board endorses because it is not a subdivision"),
    (re.compile(r"\bexecutive session\b", re.I), "Executive session", "a closed part of the meeting; the public leaves"),
    (re.compile(r"\bapplicant\b|\bpetitioner\b", re.I), "Applicant", "the person or company asking for the permit"),
]


# The same, for the words a Virginia, Maryland, Michigan or Ohio agenda uses: (states, pattern, term, plain words).
# Shown only on those states' meeting pages, so a New England page reads as before.
STATE_TERMS = [
    (("VA",), re.compile(r"\bspecial use permit\b|\bSUP\b", re.I), "Special use permit",
     "permission the zoning ordinance lets the governing body grant for a use allowed only with conditions"),
    (("VA", "MD", "MI", "OH"), re.compile(r"\bconditional use permit\b|\bCUP\b", re.I), "Conditional use permit",
     "a permit for a use the zoning rules allow only with conditions, decided after a public hearing"),
    (("VA",), re.compile(r"\b2232\b|substantial accord", re.I), "2232 review",
     "the Planning Commission’s finding that a public facility, a utility included, fits the comprehensive plan (Va. Code § 15.2-2232)"),
    (("VA",), re.compile(r"\bproffer", re.I), "Proffers",
     "conditions a landowner offers in writing with a rezoning request; once accepted they bind the land"),
    (("VA", "MD"), re.compile(r"\bby[\s-]right\b", re.I), "By right",
     "allowed under the zoning rules as they stand, with no special permit or hearing"),
    (("VA", "MD"), re.compile(r"\bZTA\b|zoning text amendment", re.I), "ZTA",
     "a zoning text amendment: a change to the words of the zoning ordinance"),
    (("VA", "MD"), re.compile(r"\bZMAP?\b|zoning map amendment", re.I), "ZMAP",
     "a zoning map amendment: a rezoning of named land"),
    (("VA", "MI", "OH"), re.compile(r"\bBZA\b|\bBoard of Zoning Appeals\b", re.I), "Board of Zoning Appeals",
     "the board that decides variances, appeals of zoning decisions and, in some places, conditional uses"),
    (("VA",), re.compile(r"\bsiting agreement\b", re.I), "Siting agreement",
     "a contract between a locality and a solar or battery developer on payments and conditions (Va. Code § 15.2-2316.7)"),
    (("VA",), re.compile(r"\brevenue[\s-]shar", re.I), "Revenue share",
     "a per-megawatt payment a locality may charge a solar or battery project instead of part of its property tax"),
    (("MD",), re.compile(r"\bspecial exception\b|\bconditional use\b", re.I), "Special exception",
     "permission for a use the zoning ordinance allows only with conditions, after a hearing (also called a conditional use)"),
    (("MD",), re.compile(r"\bCPCN\b|certificate of public convenience", re.I), "CPCN",
     "the state Public Service Commission’s permit for a power plant; the county comments but doesn’t decide"),
    (("MD",), re.compile(r"\bmandatory referral\b", re.I), "Mandatory referral",
     "a public project sent to the Planning Board for comment, not approval"),
    (("MD",), re.compile(r"\bgrowth allocation\b", re.I), "Growth allocation",
     "a county’s limited right to allow denser building in the Chesapeake Bay Critical Area"),
    (("MD",), re.compile(r"\bsectional map amendment\b|\bSMA\b", re.I), "Sectional map amendment",
     "a rezoning of a whole area at once to carry out a new master plan"),
    (("MD",), re.compile(r"\bDistrict Council\b", re.I), "District Council",
     "the County Council sitting to decide zoning, in Montgomery and Prince George’s counties"),
    (("MD",), re.compile(r"\bBoard of Appeals\b", re.I), "Board of Appeals",
     "the board that decides special exceptions, variances and appeals of zoning decisions"),
    (("MD",), re.compile(r"Renewable Energy Certainty Act", re.I), "Renewable Energy Certainty Act",
     "the 2025 state law that sets statewide siting standards for solar and battery projects and limits local rules on them"),
    (("MI", "OH"), re.compile(r"\bTownship Board\b|\bBoard of Trustees\b", re.I), "Township Board",
     "the township’s elected board, which adopts zoning (in Ohio, the Board of Trustees)"),
    (("OH",), re.compile(r"\bZoning Commission\b", re.I), "Zoning Commission",
     "the township board’s advisers on zoning: it holds the first hearing and recommends"),
    (("OH",), re.compile(r"\bzoning resolution\b", re.I), "Zoning resolution",
     "an Ohio township’s zoning code; townships zone by resolution, not ordinance"),
    (("MI",), re.compile(r"125\.3307|\bMCL 125\b", re.I), "MCL 125.3307",
     "the Michigan law that sends every township zoning change to the county planning commission for review before the township adopts it"),
    (("OH",), re.compile(r"519\.12", re.I), "ORC 519.12",
     "the Ohio law that sends a township zoning change to the county or regional planning commission for a recommendation before the trustees vote"),
    (("MI",), re.compile(r"\bspecial land use\b|\bSLU\b", re.I), "Special land use",
     "Michigan’s term for a use the zoning ordinance allows only with conditions, after a public hearing"),
    (("MI",), re.compile(r"\bPA 233\b|Public Act 233|\bCREO\b", re.I), "PA 233",
     "the 2023 Michigan law that lets the state Public Service Commission site large solar, wind and battery projects unless the township adopts a compatible renewable energy ordinance (CREO)"),
    (("OH",), re.compile(r"\bSB 52\b|Senate Bill 52", re.I), "SB 52",
     "the 2021 Ohio law that lets county commissioners bar large solar and wind projects from parts of the county"),
    (("OH",), re.compile(r"\bOPSB\b|Ohio Power Siting Board", re.I), "OPSB",
     "the Ohio Power Siting Board, the state body that permits large power projects"),
]


def who_votes_text(m):
    """A Planning Board's hearing on a zoning change is not the vote: the board recommends, Town Meeting (or a
    city's council) adopts. One line in the meeting's ticket, when an item is such a hearing."""
    if m.get("cancelled") or m.get("board_key") != "planning_board":
        return ""
    zoning = {"zoning_amendment", "moratorium", "clean_energy_siting"}
    if not any(v.get("stage") == "Hearing" and zoning & set(v.get("topics") or []) for v in m["lines"].values()):
        return ""
    st, t = m["state"], place(m["state"], m["town"])
    kind = place_kind(t) if t else ("city" if f"{m['state']}:{m['town']}" in CITIES else "town")
    if st == "VA":
        who = {"county": "the Board of Supervisors", "city": "the City Council"}.get(kind, "the Town Council")
        return f"After the hearing the Planning Commission makes a recommendation; {who} votes on the ordinance."
    if st == "MD":
        if kind == "county" and (t.get("county") or "") in MD_DISTRICT_COUNCIL:
            return ("After the hearing the Planning Board makes a recommendation; the County Council, sitting as the District "
                    "Council, decides, after a hearing examiner where one is required.")
        if kind == "county":
            who = "the County Commissioners vote" if md_commissioners(t) else "the County Council votes"
        else:
            who = ("the City Council" if kind == "city" else "the Town Council") + " votes"
        return f"After the hearing the Planning Commission makes a recommendation; {who} on the ordinance."
    if st == "MI":
        if kind == "county":
            return "The county planning commission reviews a township’s zoning change and recommends; the township board adopts it."
        if kind == "city":
            return "After the hearing the Planning Commission makes a recommendation; the City Council adopts the ordinance."
        return ("After the hearing the Planning Commission makes a recommendation; the Township Board adopts the ordinance "
                "after the county planning commission reviews it.")
    if st == "OH":
        if kind == "county":
            return "The planning commission reviews a township’s zoning change and recommends; the township’s trustees adopt it."
        if kind in ("city", "village"):
            return f"After the hearing the Planning Commission makes a recommendation; the {'City' if kind == 'city' else 'Village'} Council adopts the ordinance."
        return ("After the hearing the Zoning Commission makes a recommendation; the Board of Trustees adopts the zoning "
                "resolution after the county or regional planning commission reviews it.")
    who, what = ("the City Council", "ordinance") if kind == "city" else ("Town Meeting", "bylaw")
    return f"After the hearing the Planning Board makes a recommendation; {who} votes on the {what}."


VTIMEZONE_NY = ["BEGIN:VTIMEZONE", "TZID:America/New_York",
                "BEGIN:DAYLIGHT", "TZOFFSETFROM:-0500", "TZOFFSETTO:-0400", "TZNAME:EDT", "DTSTART:19700308T020000",
                "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", "END:DAYLIGHT",
                "BEGIN:STANDARD", "TZOFFSETFROM:-0400", "TZOFFSETTO:-0500", "TZNAME:EST", "DTSTART:19701101T020000",
                "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", "END:STANDARD", "END:VTIMEZONE"]


def meeting_ics(ctx, m):
    """One calendar event for a meeting's own page: its hour in Eastern time when the agenda gives one (two hours
    long), else an all-day event; the room; the items as the description; cancelled when the town says so."""
    t = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m", m.get("time") or "", re.I)
    day = m["date"].replace("-", "")
    if t:
        hour = int(t.group(1)) % 12 + (12 if t.group(3).lower() == "p" else 0)
        minute = int(t.group(2) or 0)
        start = f"DTSTART;TZID=America/New_York:{day}T{hour:02d}{minute:02d}00"
        end = f"DTEND;TZID=America/New_York:{day}T{min(hour + 2, 23):02d}{minute:02d}00"
    else:
        nxt = (date.fromisoformat(m["date"]) + timedelta(days=1)).isoformat().replace("-", "")
        start, end = f"DTSTART;VALUE=DATE:{day}", f"DTEND;VALUE=DATE:{nxt}"
    place = place_text(m["place"]) if m["place"] and m["source"] != "massdep_wetlands" else ""
    lines = [plain_say(t_) for t_, _ in real_lines(m)][:4]
    page = meeting_share_url(ctx, m)
    doc = m["docs"][0]["url"] if m["docs"] else ""
    desc = ([("This meeting is canceled by the town.")] if m.get("cancelled") else []) + [f"• {x}" for x in lines] + \
        ["", f"Agenda: {doc}" if doc else "", f"Page: {page}", "Confirm the time and place with the town; agendas can change."]

    def ics_text(s):
        return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    def fold(line):
        out, cur = [], ""
        for ch in line:
            if len((cur + ch).encode("utf-8")) > (74 if out else 75):
                out.append(cur)
                cur = ""
            cur += ch
        out.append(cur)
        return "\r\n ".join(out)

    first_line = re.sub(r"^(?:Postponed|Canceled|Withdrawn|Asks to postpone|Moved|Asked to move)[^:]*:\s*", "", lines[0]) if lines else ""
    summary = f"{'CANCELED: ' if m.get('cancelled') else ''}{m['town']} {meeting_board(m)}" + (f": {first_line}" if first_line else "")
    ev = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{SITE_NAME}//Meeting//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
          *(VTIMEZONE_NY if t else []),
          "BEGIN:VEVENT", f"UID:{m['id']}@agendaahead", f"DTSTAMP:{ctx.today.replace('-', '')}T120000Z", start, end,
          f"SUMMARY:{ics_text(summary)}",
          f"LOCATION:{ics_text((place + ', ' if place else '') + m['town'] + ', ' + m['state'])}",
          f"DESCRIPTION:{ics_text(chr(10).join(x for x in desc if x is not None))}", f"URL:{page}"]
    if m.get("cancelled"):
        ev.append("STATUS:CANCELLED")
    ev += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(fold(x) for x in ev) + "\r\n"


def terms_html(m, source):
    """The agenda's terms in plain words, from the items' quotes and write-ups."""
    parts = list(m["lines"])
    for en in m["lines"].values():
        parts += list(en.get("quotes") or [])
        b = en.get("brief") or {}
        parts += [b.get(k) or "" for k in ("what", "quote", "next", "how_to_speak")]
    text = " ".join(p for p in parts if p)
    found, plains = [], set()
    terms = list(TERMS) + [(rx, name, plain) for states, rx, name, plain in STATE_TERMS if m["state"] in states]
    for rx, name, plain in terms:
        if not rx.search(text) or plain in plains:
            continue
        # a write-up that already explains the term in passing ("a wetlands permit (a Notice of Intent)") needs no second gloss
        if re.search(r"\((?:a |an |the )?" + re.escape(name) + r"\)|" + re.escape(name) + r"\s*\(", text, re.I):
            continue
        found.append((name, plain))
        plains.add(plain)
    found = found[:6]
    if not found:
        return ""
    return (f'<p class="terms"><b>Words on {e(source)}.</b> '
            + " ".join(f"<dfn>{e(name)}</dfn>: {e(plain)}." for name, plain in found) + "</p>")


def meeting_html_old(ctx, m, show_town=True, lines_shown=4, full=False, details=True):
    """One meeting in the site's one item format: a meeting line (town, board, day and time, place), then
    per item one line that starts with the stage, the brief's sentence when there is one, a grey facts
    line with the stage word, and at the end one source link. `full` (the meeting's own page) adds the
    agenda's wording behind a tap and the Attorney General note; lists carry none of that."""
    dep = m["source"] == "massdep_wetlands"
    source = "the state filing" if dep else ("the warrant" if m["board_key"] == "town_meeting" else "the agenda")

    notes_shown = []

    def line(text, entry, first=False):
        b = entry.get("brief")
        # "New" is for a project the town has not seen before, not every freshly posted agenda
        new = entry["new"] and not carried_over(entry) and not text.startswith("New ")
        what = ""
        if b and b.get("what") and quote_key(b["what"]) != quote_key(text):
            w = b["what"]
            mt_ = STAGE_DATE.match(str(entry.get("stage") or ""))
            if mt_:  # "Postponed to Wed Nov 4" is the status; the write-up needn't end by saying so again
                w = re.sub(rf"\s*[^.]*\b{mt_.group(3)}[a-z]*\.?\s+{int(mt_.group(4))}\b[^.]*\.$", "", w, flags=re.I) or w
            what = f'<p class="brief-what">{e(w)}</p>'
        if b and b.get("history"):  # what happened on this item before, from our own records
            what += f'<p class="line-before"><b>Before this:</b> {e(b["history"])}</p>'
        facts = ('<span class="is-new">New on an agenda</span>' if new else "") + "".join(f"<span>{e(x)}</span>" for x in facts_text(entry, m["state"]))
        stage = stage_html(entry, m, ctx)
        if entry.get("kind") == "mention" and re.match(r"Mentions\b", text):
            stage = '<span class="stage">Mentioned</span>'  # the word comes up; the agenda lists nothing to discuss or decide
        # a list keeps the headline, the write-up and "New"; the facts line (topics, address, applicant) is on the meeting's page
        pairs = fact_pairs(entry, m["state"])
        facts_html = (((f'<p class="line-facts"><span class="is-new">New on an agenda</span></p>' if new else "")
                       + (f'<dl class="facts-list item-facts">{"".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in pairs)}</dl>' if pairs else ""))
                      if full else ('<p class="line-facts"><span class="is-new">New on an agenda</span></p>' if new else ""))
        extra = ""
        if str(entry.get("stage") or "").startswith("Asks to postpone") and m.get("date") and m["date"] >= ctx.today:
            # a request is not a decision: the board says yes or no at this meeting
            extra += '<p class="line-next">The board decides at this meeting whether to postpone; until it does, the hearing is still on.</p>'
        if full:
            mt = STAGE_DATE.match(str(entry.get("stage") or ""))
            # the stage already says "Postponed to Wed Nov 4": a next line that says it again is noise
            repeats = bool(mt and re.search(rf"\b{mt.group(3)}(?:[a-z]*\.?)\s+{int(mt.group(4))}\b", b.get("next") or "", re.I)) if b else False
            if b and b.get("next") and not repeats:
                extra += f'<p class="line-next">{e(b["next"])}</p>'
            if b and b.get("can_speak") is False:
                extra += f'<p class="line-next">{for_town(SPEAK_NO, m["state"], m["town"])}</p>'
            if entry["note"] and entry["note"] != HEARING_NOTE and entry["note"] not in notes_shown:
                notes_shown.append(entry["note"])  # the same note (a two-thirds vote, AG review) once per meeting
                extra += f'<p class="line-note">{e(entry["note"])}</p>'
            quotes = [b["quote"]] if b and b.get("quote") else [q for q in entry["quotes"][:3] if quote_key(q)[:60] not in quote_key(text)]
            if quotes:
                extra += (f'<details class="item-words"><summary>{e(BRIEF_LABELS["quote"]) if b else "Agenda wording"}</summary>'
                          f'<p class="item-from">Quoted from {source}:</p>'
                          + "".join(f'<blockquote class="item-quote">{e(q)}</blockquote>' for q in quotes) + "</details>")
        text = headline(text)
        if stage and STATUS_PREFIX.match(text):  # "Postponed: X's hearing moves to Nov 10": the amber tag says Moved
            text = STATUS_PREFIX.sub("", text)
            text = text[:1].upper() + text[1:]
        if not full and not b and entry.get("kind") == "mention":
            # a list doesn't print a stray fragment of the agenda as a headline; the meeting's page keeps it
            text = re.sub(r"(?:\s+in|:)\s*“[^”]*”\.?$", "", text).rstrip(".")
        # In a list, the headline taps through to the meeting's own page (built for meetings still ahead).
        say = (f'<a class="line-link" href="/m/{m["id"][2:]}">{e(text)}</a>' if not full and m.get("date") and m["date"] >= ctx.today
               else e(text))
        kind = " brief" if b else (" mention" if entry.get("kind") == "mention" else "")
        # the one-line view prints the meeting's words ("Carver · Planning Board: ") ahead of the first item
        head_words = ""
        if first and not full:
            parts = []
            if show_town:
                parts.append(ctx.town_link(m["state"], m["town"]) + ("" if m["state"] == "MA" else e(f", {m['state']}")))
            if not text.lower().startswith(meeting_board(m).lower()):
                parts.append(e(meeting_board(m)))
            if parts:
                head_words = f'<span class="line-head" data-slop-ignore>{" · ".join(parts)}: </span>'
        return f'<li class="line{kind}"><p class="line-say"><span>{head_words}{say}</span>{stage}</p>{what}{facts_html}{extra}</li>'

    entries = list(m["lines"].items())
    if m.get("cancelled"):
        entries = [(t, {**en, "stage": "Canceled"}) for t, en in entries]
    lines = "".join(line(t, en, first=(i == 0)) for i, (t, en) in enumerate(entries[:lines_shown]))
    if entries[lines_shown:]:
        lines += (f'<li class="line-more"><details class="more"><summary>{plural(len(entries) - lines_shown, "more item")}</summary>'
                  f'<ul class="lines">{"".join(line(t, en) for t, en in entries[lines_shown:])}</ul></details></li>')
    county = county_key(ctx, m["state"], m["town"])
    subjects = sorted({t for v in m["lines"].values() for t in (v.get("topics") or [])})
    attrs = (f'id="{m["id"]}" data-county="{e(county)}" data-state="{e(m["state"])}" data-town="{e(m["town"])}" '
             f'data-topics="{e(" ".join(subjects))}"')
    if full:
        terms = terms_html(m, source) if not m.get("cancelled") else ""
        return f"""<li class="meeting{' canceled' if m.get('cancelled') else ''}" {attrs}>
  <ul class="lines">{lines}</ul>
  {terms}
</li>"""
    # In a list: the subject, who and where, what the board does in a sentence or two, the one link, and the
    # item rows folded under "Details".
    subject, who, sents, main = meeting_row(ctx, m, show_town)
    ahead = m.get("date") and m["date"] >= ctx.today
    tail = f'<span class="sr-only"> ({e(m["town"])}, {e(short_day(m["date"]))})</span>' if ahead and m.get("date") else ""
    subj = f'<a class="line-link" href="/m/{m["id"][2:]}">{e(subject)}{tail}</a>' if ahead else e(subject)
    # What the meeting's own page says that the row doesn't, so nobody has to open it and come back: the agenda's
    # own speaking rule (or that none is listed), the calendar file, and the page itself for sharing.
    speak = speak_rule(m) if not m.get("cancelled") else ""
    hearing = any(str(en.get("stage") or "").startswith("Hearing") for en in m["lines"].values())
    if speak and len(speak) > 140:
        speak_html = f'<p class="speak-line"><b>Speaking:</b> {e(speak)}</p>'
    elif not speak and not hearing and not m.get("cancelled") and m["board_key"] != "town_meeting" and m["source"] != "massdep_wetlands":
        speak_html = f'<p class="speak-line">{e(SPEAK_NONE.replace("the town clerk", "the county planning office") if county_meeting(m) else for_place(SPEAK_NONE, m["state"], m["town"]))}</p>'
    else:
        speak_html = ""
    extras = ""
    if ahead:
        extras = (f'<p class="meet-extras"><a href="/m/{m["id"][2:]}.ics" download="{e(m["id"][2:])}.ics">Add this meeting to my calendar</a>'
                  f'<a href="/m/{m["id"][2:]}">This meeting’s own page</a></p>')
    link = doc_link_html(ctx, m, short=True)
    fold = (f'<details class="meet-details"><summary>Details</summary>{speak_html}<ul class="lines">{lines}</ul>{extras}</details>'
            if details else "")
    return f"""<li class="meeting{' canceled' if m.get('cancelled') else ''}" {attrs} data-kind="{meeting_kind(m)}">
  <p class="meet-subject">{subj}</p>
  <p class="meet-who" data-slop-ignore>{who}{f'<span class="meet-doc">{link}</span>' if link else ''}</p>
  <p class="meet-say">{" ".join(e(x) for x in sents)}</p>
  {fold}
</li>"""


def time_key(m):
    """Minutes past midnight for "6:30 pm", or a large number when the agenda lists no time."""
    mt = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([ap])m", (m.get("time") or "").strip(), re.I)
    if not mt:
        return 10_000
    h = int(mt.group(1)) % 12 + (12 if mt.group(3).lower() == "p" else 0)
    return h * 60 + int(mt.group(2) or 0)


def day_groups_old(ctx, meetings, show_town=True, lines_shown=4, details=True):
    """Meetings under a heading per day, in the day order given; within a day in time order, no time last."""
    groups = []
    for m in meetings:
        key = m["date"] or ""
        if groups and groups[-1][0] == key:
            groups[-1][1].append(m)
        else:
            groups.append((key, [m]))
    out = []
    for key, ms in groups:
        ms = sorted(ms, key=lambda m: (KIND_ORDER.get(meeting_kind(m), 6), time_key(m)))
        if key:
            label = f'<time datetime="{key}">{e(day_label(key, ctx))}</time>'
        else:
            label = "Date not found on the warrant"
        main = [m for m in ms if meeting_kind(m) != "mention"]
        also = [m for m in ms if meeting_kind(m) == "mention"]
        if not main and also:  # a day of mentions only stays a plain list
            main, also = also, []
        rows = "".join(meeting_html(ctx, m, show_town, lines_shown, details=details) for m in main)
        if also:
            names = []
            for m in also[:3]:
                tops = ordered_topics({tp for en in m["lines"].values() for tp in (en.get("topics") or [])})
                about = TOPIC_LABELS.get(tops[0], tops[0]).lower() if tops else "one of our subjects"
                names.append(f"{about} in {m['town']}" if show_town else about)
            more = f" and {len(also) - 3} more" if len(also) > 3 else ""
            rows += (f'<li class="meeting also-row" data-kind="mention"><details class="also"><summary>Also on agendas: {e(join_and(names))}{e(more)}. '
                     f'Nothing is set to be discussed or decided.</summary><ol class="meetings">'
                     + "".join(meeting_html(ctx, m, show_town, lines_shown, details=False) for m in also) + "</ol></details></li>")
        today = " today" if key == ctx.today else ""
        out.append(f'<section class="day-group{today}"{f' id="d-{key}"' if key else ""}><h3 class="day">{label}</h3><ol class="meetings">{rows}</ol></section>')
    return f'<div class="days">{"".join(out)}</div>'


def meeting_list_old(ctx, meetings, show_town=True, shown=3, more="Show more", empty="", lines_shown=4, details=True):
    """The first few meetings, grouped by day, the rest behind one "Show more" (whose rows carry no Details of their
    own: one level of folding on a page)."""
    if not meetings:
        return f'<p class="empty">{empty}</p>' if empty else ""
    html = day_groups(ctx, meetings[:shown], show_town, lines_shown, details=False)
    rest = meetings[shown:]
    if rest:
        html += (f'<details class="more"><summary>{more} ({len(rest)})</summary>'
                 + day_groups(ctx, rest, show_town, lines_shown, details=False) + '</details>')
    return html


# The three names the pages call: every list of meetings is rows (row_html) now, with or without day headings.
def meeting_html(ctx, m, show_town=True, lines_shown=4, full=False, details=True):
    return row_html(ctx, m, show_town)


def day_groups(ctx, meetings, show_town=True, lines_shown=4, details=True):
    return rows_by_day(ctx, meetings, show_town)


def meeting_list(ctx, meetings, show_town=True, shown=3, more="Show more", empty="", lines_shown=4, details=True):
    return rows_html(ctx, meetings, show_town, empty=empty)


def split_hits(ctx, hits):
    upcoming = sorted((h for h in hits if ctx.is_upcoming(h)), key=lambda h: (h["meeting_date"], h["state"] != "MA", h["town"]))
    past = sorted((h for h in hits if h.get("meeting_date") and not ctx.is_upcoming(h)),
                  key=lambda h: (h["meeting_date"], h["town"]), reverse=True)
    undated = sorted((h for h in hits if not h.get("meeting_date")), key=lambda h: (h["town"], h.get("first_seen", "")))
    return upcoming, past, undated


# ---------------------------------------------------------------- tracker and AG tables (reference pages)

def tracker_rows(ctx, items):
    rows = []
    for item in sorted(items, key=lambda i: i.get("key_date") or "", reverse=True):
        group = status_group(item)
        topic = item.get("topic", "")
        town = item["town"]
        body = (f'<p>{e(item.get("summary", ""))}</p>{sources_html(item.get("sources", []))}'
                f'<p class="rec-links"><a href="{town_path(item.get("state", "MA"), town)}">Everything about {e(town)}</a>'
                f'{" (" + e(item["county"]) + " County)" if item.get("county") else ""}</p>')
        rows.append(rec_li(e(town), f"{e(item.get('action', ''))}, {e(topic.lower())}",
                           f"<b>{e(item.get('status', ''))}</b>, {fmt_date(item.get('key_date'))}", body,
                           f' data-group="{group}" data-topic="{e(topic.lower())}" data-county="{e(item.get("county", ""))}"'))
    return "\n".join(rows)


TRACKER_HEAD = ('<thead><tr><th scope="col">Town</th><th scope="col">Action</th><th scope="col">Status</th>'
                '<th scope="col">Date</th><th scope="col" class="col-summary">What happened</th></tr></thead>')


def tracker_table(ctx, items, table_id=None):
    tid = f' id="{table_id}"' if table_id else ""
    return f'<div class="rec-list"{tid}><ul class="recs">{tracker_rows(ctx, items)}</ul></div>'


def ag_row(ctx, r, filters=False):
    year = (r.get("decision_date") or "")[:4]
    attrs = (f' data-outcome="{e(r.get("outcome", ""))}" data-bylaw="{e(r.get("bylaw_type", ""))}"'
             f' data-tech="{e(r.get("technology", ""))}" data-year="{year}" data-county="{e(r.get("county") or "")}"'
             + (f' data-csv="{r["_csv"]}"' if "_csv" in r else "")) if filters else ""
    case = f", case {e(str(r['case_number']))}{e(r.get('letter_note', ''))}" if r.get("case_number") else ""
    posted_copy = "copy of the letter the town posted" in (r.get("portal_document_name") or "")
    label = r.get("source_label") or (("Town Clerk’s posting of the decision" if posted_copy else "Decision letter") if r.get("record_type") == "ag_decision" else "Source")
    letter = (f'<a href="{e(r["letter_url"])}" rel="nofollow noopener" target="_blank">{label}{case}</a>'
              if r.get("letter_url") else "")
    town = ag_town(r.get("town"))
    city = " (city)" if "(city)" in (r.get("town") or "") else ""
    what = "Court ruling" if r.get("record_type") == "court_ruling" else (r.get("bylaw_type") or "bylaw")
    src = abs_url(r.get("letter_url") or "")
    if r.get("record_type") == "court_ruling":
        citation = (f"{court_cite(r)}. {smart_quotes(r.get('summary') or '')}" + (f" Source: {src}." if src else "")
                    + f" Via {SITE_NAME}, {BASE_URL}/attorney-general/rulings.")
    else:
        citation = (f"{town}, MA, {r.get('article') or what}: {r.get('outcome') or 'pending'}"
                    + (f" by the Massachusetts Attorney General, case {r['case_number']}{r.get('letter_note') or ''}" if r.get("case_number") else "")
                    + (f", {fmt_date(r['decision_date'])}" if len(r.get("decision_date") or "") == 10 else "")
                    + f". {smart_quotes(r.get('summary') or '')}"
                    + (f" Source: {src}." if src else "") + f" Via {SITE_NAME}, {BASE_URL}/attorney-general/rulings.")
    if r.get("date_note"):  # "decided between Sep 14 and Sep 22": the caveat travels with the pasted citation
        citation = citation.replace(f", {fmt_date(r['decision_date'])}.", f", {fmt_date(r['decision_date'])} ({r['date_note']}).", 1)
    cite_btn = f' <button type="button" class="link-btn cite" data-copy="{e(citation)}" hidden>Copy citation</button>'
    kind = "Court ruling" if r.get("record_type") == "court_ruling" else first_up(r.get("bylaw_type") or "Bylaw")
    tech = r.get("technology") or ""
    d = r.get("decision_date") or ""
    when = (fmt_date(d) if len(d) == 10 else datetime.strptime(d, "%Y-%m").strftime("%b %Y") if len(d) == 7 else d) if d else "Awaiting a decision"
    dn = re.match(r"decided between (\w+ \d+) and (\w+ \d+), (\d{4})", r.get("date_note") or "")
    if dn:
        when = f"decided {dn.group(1)} to {dn.group(2)}, {dn.group(3)}"
    outcome = first_up(r.get("outcome") or "pending")
    meeting = " (meeting date)" if r.get("decision_date") and (r.get("outcome") or "").startswith(("proposed", "pending")) else ""
    sub = court_cite(r) if r.get("record_type") == "court_ruling" else r.get("article", "")
    body = (f'<p class="rec-sub">{e(sub)}</p>'
            + (f'<p class="form-note">Date: {e(r["date_note"])}.</p>' if r.get("date_note") else "") +
            f'<p>{e(smart_quotes(r.get("summary", "")))}</p>'
            f'<p class="rec-links">{letter}{cite_btn}</p>'
            + (f'<p class="rec-links"><a href="{town_path("MA", town)}">Everything about {e(town)}</a></p>' if f"MA:{town}" in ctx.town_by_id else ""))
    if r.get("record_type") == "pending_ag_review":
        attrs += ' data-nocount="1"'
    return rec_li(f"{e(town)}{e(city)}", f"{e(kind)}{', ' + e(tech) if tech else ''}",
                  f'<b class="tag {outcome_tag(r.get("outcome"))}">{e(outcome)}</b>, {when}{meeting}', body, attrs)


def outcome_tag(outcome):
    """One look per outcome: approved and wins for solar green, approved in part amber, disapproved red, the rest grey."""
    o = (outcome or "").lower()
    if o == "approved in part":
        return "tag-part"
    if o.startswith("disapproved") or "upheld" in o or o.startswith("expired"):
        return "tag-no"
    if o.startswith("approved") or "vacated" in o or "annulled" in o or "enforced" in o or "protected" in o or o.startswith("ruled for") or o.startswith("adopted") or o.startswith("in effect"):
        return "tag-ok"
    return "tag-wait"


def court_cite(r):
    """The case as a court cites it: "Tracer Lane II Realty, LLC v. City of Waltham, 489 Mass. 775 (2022)", or
    "Town of Wendell v. Campbell, No. 25 MISC 000014 (Mass. Land Ct. Mar. 2026)"."""
    art = (r.get("article") or "").strip()
    d = r.get("decision_date") or ""
    year = d[:4]
    m = re.match(r"(.+?),\s*(\d+ Mass\.(?: App\. Ct\.)? \d+)\s*\((?:SJC|AC|Supreme Judicial Court|Appeals Court)-\d+\)\s*$", art)
    if m:
        return f"{m.group(1)}, {m.group(2)} ({year})"
    m = re.match(r"(.+?),\s*Land Ct\.\s*(?:No\.\s*)?(\d+ MISC \d+)\s*(?:\([A-Z]+\))?\s*$", art)
    if m:
        when = fmt_date(d) if len(d) == 10 else (datetime.strptime(d, "%Y-%m").strftime("%b. %Y").replace("May.", "May") if len(d) == 7 else year)
        return f"{m.group(1)}, No. {m.group(2)} (Mass. Land Ct. {when})"
    return art if re.search(r"\b\d{4}\)\s*$", art) else art + (f" ({year})" if year else "")  # a cite that ends in its year keeps it once


def decided_text(r):
    """"Sep 22, 2026", or "decided Sep 14 to Sep 22, 2026" when the letter carries no single date."""
    dn = re.match(r"decided between (\w+ \d+) and (\w+ \d+), (\d{4})", r.get("date_note") or "")
    return f"decided {dn.group(1)} to {dn.group(2)}, {dn.group(3)}" if dn else fmt_date(r.get("decision_date"))


def ag_letter_links(ctx, towns, technology):
    """"Shutesbury (case 12047, Jan 20, 2026), Templeton (…) and Gill (…)", each linked to its decision letter."""
    out = []
    for town in towns:
        r = next((x for x in ctx.ag if ag_town(x.get("town")) == town and x.get("technology") == technology and x.get("letter_url")), None)
        if not r:
            out.append(e(town))
            continue
        out.append(f'<a href="{e(r["letter_url"])}" rel="nofollow noopener" target="_blank">{e(town)}</a> (case {e(str(r["case_number"]))}, {e(decided_text(r))})')
    return join_and(out)


def ag_csv(rows):
    """Every ruling as a spreadsheet: one row per decision letter and subject."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["town", "county", "article", "bylaw_type", "technology", "decision_date", "outcome", "record_type",
                "case_number", "letter_url", "summary"])
    for r in sorted(rows, key=lambda r: r.get("decision_date") or "", reverse=True):
        url = r.get("letter_url") or ""
        w.writerow([ag_town(r.get("town")), r.get("county") or "", r.get("article") or "", r.get("bylaw_type") or "",
                    r.get("technology") or "", r.get("decision_date") or "", r.get("outcome") or "", r.get("record_type") or "",
                    r.get("case_number") or "", (BASE_URL + url) if url.startswith("/") else url, plain_ag(r.get("summary") or "")])
    return out.getvalue()


def actions_csv(items):
    """Town and city actions as a spreadsheet."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["town", "county", "topic", "action", "status", "key_date", "date_label", "body", "summary", "sources"])
    for i in items:
        srcs = " ".join(x.get("url") or "" for x in (i.get("sources") or []) if isinstance(x, dict))
        w.writerow([i.get("town") or "", i.get("county") or "", i.get("topic") or "", i.get("action") or "", i.get("status") or "",
                    i.get("key_date") or "", i.get("date_label") or "", i.get("body") or "", plain_ag(i.get("summary") or ""), srcs])
    return out.getvalue()


def rec_li(town, what, key, body, attrs="", rid=""):
    """One record as a box that opens: the town, what it is and its status in one line; the details inside."""
    idattr = f' id="{rid}"' if rid else ""
    return (f'<li class="rec"{idattr}{attrs}><details><summary><span class="rec-town">{town}</span>'
            f'<span class="rec-what">{what}</span><span class="rec-key">{key}</span></summary>'
            f'<div class="rec-body">{body}</div></details></li>')


def ag_table(ctx, rows, table_id=None, filters=False, group=None, by_year=False):
    """The Attorney General's rulings as records, newest first, under a heading per year when by_year."""
    tid = f' id="{table_id}"' if table_id else ""
    grp = f' data-filter-group="{group or table_id}"' if filters else ""
    ordered = sorted(rows, key=lambda r: r.get("decision_date") or "", reverse=True)
    if not by_year:
        return f'<div class="rec-list"{tid}{grp}><ul class="recs">{"".join(ag_row(ctx, r, filters) for r in ordered)}</ul></div>'
    years = []
    for r in ordered:
        y = (r.get("decision_date") or "")[:4] or "Awaiting a decision"
        if not years or years[-1][0] != y:
            years.append((y, []))
        years[-1][1].append(r)
    out = "".join(f'<section class="rec-group" data-year-group><h2 class="rec-head">{e(y)} <span class="sub-count">{plural(len(rs), "bylaw" if y == "Awaiting a decision" else "ruling")}</span></h2>'
                  f'<ul class="recs">{"".join(ag_row(ctx, r, filters) for r in rs)}</ul></section>' for y, rs in years)
    return f'<div class="rec-list"{tid}{grp}>{out}</div>'


def ag_moratorium_record(ag, since=None):
    """Solar and battery storage moratoriums the Attorney General ruled on (approved or disapproved)
    since the Tracer Lane II decision. Counted in decision letters; `articles` counts Town Meeting
    articles ("Articles 26 and 27" is two)."""
    since = since or TRACER_LANE
    rows = [r for r in ag if r.get("record_type") == "ag_decision" and r.get("bylaw_type") == "moratorium"
            and r.get("technology") != "data center"  # the record is about solar and battery storage
            and (r.get("decision_date") or "") >= since and r.get("outcome") in ("approved", "disapproved")]
    return {
        "rows": sorted(rows, key=lambda r: r["decision_date"], reverse=True),
        "total": len(rows),
        "disapproved": sum(1 for r in rows if r["outcome"] == "disapproved"),
        "articles": sum(ag_articles(r) for r in rows),
        "towns": len({r["town"] for r in rows}),
    }


def moratorium_lines(ag):
    """The headline numbers, all from the same rows as the "Outcomes by type" table."""
    rec = ag_moratorium_record(ag)
    n, d = rec["total"], rec["disapproved"]
    lead = (f"Since the Supreme Judicial Court’s Tracer Lane II decision (June 2, 2022), the Attorney General has ruled on "
            f"{n} town moratoriums on solar or battery storage and disapproved {'all ' + str(n) if d == n else f'{d} of them'}")
    detail = f" ({plural(rec['articles'], 'Town Meeting article')} in {plural(rec['towns'], 'town')})."
    ids = {id(r) for r in rec["rows"]}
    others = [r for r in ag if r.get("record_type") == "ag_decision" and r.get("bylaw_type") == "moratorium" and id(r) not in ids]
    notes = []
    for r in sorted(others, key=lambda r: r.get("decision_date") or ""):
        when = datetime.strptime(r["decision_date"], "%Y-%m-%d").strftime("%B %Y")
        if (r.get("outcome") or "").startswith("approved") and r["decision_date"] < TRACER_LANE:
            notes.append(f"{ag_town(r['town'])}’s, approved in {when} (before that decision)")
        else:
            notes.append(f"{ag_town(r['town'])}’s, which the Attorney General didn’t rule on because the town replaced it ({when})"
                         if "moot" in (r.get("outcome") or "") else f"{ag_town(r['town'])}’s ({r.get('outcome')}, {when})")
    both = notes[0] if len(notes) == 1 else ", ".join(notes[:-1]) + ", and " + notes[-1] if notes else ""
    extra = (f"The table above also counts {plural(len(notes), 'other moratorium ruling')}: {both}." if notes else "")
    return lead + detail, extra, rec


def topic_counts(ctx, key, state=None):
    tp = TOPIC_PAGE_BY_KEY.get(key) or {}
    match = tp.get("hits") or (lambda h: key in h.get("topics", []))
    hits = [h for h in ctx.hits if match(h) and (state is None or h["state"] == state)]
    return {
        "hits": hits,
        "items": len(hits),
        "towns": len({(h["state"], h["town"]) for h in hits}),
        "upcoming": sum(1 for h in hits if ctx.is_upcoming(h)),
    }


# ---------------------------------------------------------------- forms shared by pages

def town_options(ctx):
    """<datalist> of every town, each option carrying its page path for the town box."""
    multi = len(ctx.states) > 1
    opts = "".join(f'<option value="{e(t["town"])}{", " + t["state"] if multi else ""}" data-href="{town_path(t["state"], t["town"])}"'
                   f' data-up="{len(upcoming_meetings(ctx, t["id"]))}"{place_data(t)}></option>'
                   for t in ctx.towns)
    return f'<datalist id="town-names">{opts}</datalist>'


def place_data(t):
    """The town box's extra attributes for a county, township or chartered place: its kind, the bare name shared
    with another kind ("Culpeper"), the name to show, and the county that tells same-named townships apart."""
    if t.get("state") not in KIND_STATES:
        return ""
    sub = place_paren(t) or ({"county": "county", "township": "township", "city": "city", "town": "town"}.get(place_kind(t), ""))
    return (f' data-kind="{e(place_kind(t))}" data-bare="{e(bare_name(t))}" data-label="{e(place_name(t))}"'
            + (f' data-sub="{e(sub)}"' if sub else ""))


def town_box(ctx, label=None, button="Find my town", examples=True, suffix="", options=True):
    label = label or ctx.box_label
    eg = ""
    if examples:
        picks = [t for t in ("MA:Carver", "MA:Amherst", "NY:Clay") if t in ctx.town_by_id][:3]
        links = [f'<a href="{town_path(*p.split(":", 1))}">{e(p.split(":", 1)[1])}{", " + p[:2] if p[:2] != "MA" else ""}</a>' for p in picks]
        eg = (f'<p class="eg">Or try {", ".join(links[:-1])} or {links[-1]}.</p>' if len(links) > 1
              else (f'<p class="eg">Or try {links[0]}.</p>' if links else ""))
    i = f"town-q{suffix}"
    return f"""<form class="townbox" action="/towns" method="get" role="search" data-town-form>
  <label for="{i}">{label}</label>
  <div class="field-row"><div class="combo"><input id="{i}" name="q" type="text" list="town-names" autocomplete="off" autocapitalize="words" spellcheck="false" required>
  <ul class="suggest" id="{i}-list" role="listbox" aria-label="Matching towns" hidden></ul></div>
  <button class="btn" type="submit">{button}</button></div>
  <p class="field-error" id="{i}-error" role="alert" hidden></p>
  <p class="sr-only" id="{i}-status" aria-live="polite"></p>
  <p class="eg" data-your-towns hidden></p>
  {eg}
</form>
{town_options(ctx) if (options and not suffix) else ""}"""


def upcoming_hits(ctx, keep=lambda h: True):
    return sorted((h for h in ctx.hits if ctx.is_upcoming(h) and keep(h)),
                  key=lambda h: (h["meeting_date"], h["state"] != "MA", h["town"], h.get("board") or ""))


def home_map(ctx):
    m = ctx.maps.get("ma-ri") or next((x for x in ctx.maps.values() if x.ok), None)
    if not m or not m.ok:
        return ""
    return f"""<figure class="home-map">
  <a href="/towns" class="map-link"><picture><source srcset="/maps/{m.group}-dark.svg" media="(prefers-color-scheme: dark)"><img src="/maps/{m.group}.svg" alt="Map of {e(m.name())} towns. Purple dots are towns with something coming up." width="{m.w}" height="{m.h}"></picture></a>
  <figcaption>Purple dots are towns with something coming up. <a href="/towns">All towns</a></figcaption>
</figure>"""


HOME_H1 = "What is your town about to decide?"
# The subjects as the home page names them, in its order; each links to the topic page.
HOME_TOPICS = [("data_center", "data centers"), ("solar", "solar"), ("battery_storage", "batteries"), ("zoning_amendment", "zoning"),
               ("moratorium", "moratoriums"), ("40b_comprehensive_permit", "housing"), ("wireless_telecom", "cell towers")]


def week_topic_counts(ctx, meetings, days=7):
    """Meetings in the next `days` days per subject (a meeting with two subjects counts under both)."""
    end = (datetime.strptime(ctx.today, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")
    counts = Counter()
    for m in meetings:
        if not m.get("date") or m["date"] > end or m.get("cancelled"):
            continue
        for key in {tp for en in m["lines"].values() for tp in (en.get("topics") or [])}:
            counts[key] += 1
    return counts


def home_line(ctx):
    names = join_and(STATE_NAMES.get(s, s) for s in states_in_order(ctx))
    what = "Town and county agendas" if ctx.has_counties else "Town agendas"
    return f"{what} in {names}, read every morning: solar, batteries, data centers, zoning, housing."


def build_index(ctx):
    """The home page: the question and the town box on the left, one real alert on the right, the coverage in
    four numbers, and a short case for teams."""
    meetings = ahead_rows(ctx)
    counts = week_topic_counts(ctx, meetings)
    chips = "".join(f'<li><a href="/topics/{TOPIC_PAGE_BY_KEY[k]["slug"]}">{e(word[:1].upper() + word[1:])} · {counts[k]}</a></li>'
                    for k, word in HOME_TOPICS if counts.get(k) and k in TOPIC_PAGE_BY_KEY)
    week = f'<p class="small week-label">On agendas this week:</p><ul class="query-chips">{chips}</ul>' if chips else ""
    states = states_in_order(ctx)
    state_links = ", ".join(f'<a href="/{s.lower()}">{e(STATE_NAMES.get(s, s))}</a>' for s in states)
    sample = team_examples(ctx, n=1)
    card = alert_card_html(ctx, sample[0], channel="email") if sample else ""
    body = f"""
<div class="home">
<section class="hero" aria-labelledby="home-title">
<div>
  <p class="eyebrow">Town and county agendas, read every morning</p>
  <h1 id="home-title">{e(HOME_H1)}</h1>
  <p class="lead">{e(home_line(ctx))} See what is up for a vote before the meeting, with the agenda's own words and a link to each one.</p>
  {town_box(ctx, label="Find your town or county" if ctx.has_counties else "Find your town", button="Search", examples=False)}
  {week}
  <p class="small states-line">Browse by state: {state_links}.</p>
</div>
<div>{card}</div>
</section>
<section class="section" aria-label="Coverage">{stats_html(ctx)}
<p class="small"><a href="/how-it-works#coverage">Which boards we read, and the places we can't read yet</a></p></section>
<section class="section" aria-labelledby="home-teams">
  <div class="split">
    <div>
      <p class="eyebrow">For teams</p>
      <h2 id="home-teams">Watching many towns for work?</h2>
      <p>Energy developers, site selectors and land-use lawyers use {e(SITE_NAME)} to hear about moratoriums, zoning changes and project hearings in every town they care about, in Slack, Teams or email.</p>
      <p class="actions"><a class="btn" href="/teams">See how teams use it</a> <a class="btn quiet" href="/pricing">Prices</a></p>
    </div>
    <ul class="checks">
      <li>Every new item on your towns and topics, each morning</li>
      <li>The agenda's own words, the board, the date and the source link on every item</li>
      <li>The day we first saw it, so you can show when the town posted it</li>
      <li>A Monday look-ahead of the next two weeks of hearings and votes</li>
    </ul>
  </div>
</section>
</div>
"""
    return page(ctx, f"{SITE_NAME}: {HOME_H1}", home_line(ctx), body, "/", og_title=HOME_H1)


def seven_days_end(ctx):
    return (datetime.strptime(ctx.today, "%Y-%m-%d") + timedelta(days=6)).strftime("%Y-%m-%d")


def build_state_page(ctx, st):
    """/ma: the state's meetings in the next seven days and later, grouped by day, then the link to its places."""
    name = STATE_NAMES.get(st, st)
    meetings = ahead_rows(ctx, lambda m: m["state"] == st)
    end = seven_days_end(ctx)
    soon = [m for m in meetings if m["date"] <= end]
    later = [m for m in meetings if m["date"] > end]
    body = f"""
<div class="wrap">
<h1>{e(name)}</h1>
<h2>Next 7 days</h2>
{rows_by_day(ctx, soon, show_town=True, show_state=False, empty="Nothing on the agendas posted so far.")}
<h2>Later</h2>
{rows_by_day(ctx, later, show_town=True, show_state=False, empty="Nothing posted yet.")}
<p><a href="/towns#{st.lower()}">Places in {e(name)}</a>.</p>
</div>
"""
    return page(ctx, f"{name} | {SITE_NAME}",
                f"Town and county meetings in {name} in the next seven days and later with solar, batteries, data centers, zoning or housing on the agenda.",
                body, f"/{st.lower()}")


def region_figure_html(ctx, state):
    """The region map for a state's section of the directory: Virginia and Maryland share one, Michigan and Ohio
    another, drawn above the first of the group's published states. The Northeast map stays on the home page."""
    group = next((g for g, cfg in REGION_MAPS.items() if state in cfg["states"] and g != "ne"), None)
    if not group or state != next(s for s in REGION_MAPS[group]["states"] if s in ctx.states):
        return ""
    svg = region_map_svg(ctx, title_id=f"map-{group}-title", group=group)
    if not svg:
        return ""
    return (f'<figure class="map-figure region">{svg}<figcaption>Each dot is a town or township and each ring a county. '
            f'The dark ones we read every morning; a thin ring is a township whose zoning changes reach us through its county; '
            f'the red ones have a meeting this week.</figcaption></figure>')


def this_week_towns(ctx, days=7):
    """The towns with a meeting on one of our subjects in the next seven days: the red pins."""
    end = (datetime.strptime(ctx.today, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")
    return {f"{m['state']}:{m['town']}" for m in group_meetings(ctx, upcoming_hits(ctx)) if m.get("date") and m["date"] <= end and not m.get("cancelled")}


# The region maps: which states each draws, its outline file (geo/region_land.py renders them from the Census
# 1:5,000,000 state boundaries) and the first words of its title. The Northeast map is the home page's.
REGION_MAPS = {
    "ne": {"file": "region_land.json", "states": ("MA", "NY", "RI"),
           "title": "Massachusetts, New York and Rhode Island: every town"},
    "va-md": {"file": "va-md_land.json", "states": ("VA", "MD"),
              "title": "Virginia and Maryland: every county, city and town we list"},
    "mi-oh": {"file": "mi-oh_land.json", "states": ("MI", "OH"),
              "title": "Michigan and Ohio: every township, city and county we list"},
    "all": {"file": "all_land.json", "states": ("MA", "NY", "RI", "VA", "MD", "MI", "OH"),
            "title": "Massachusetts, New York, Rhode Island, Virginia, Maryland, Michigan and Ohio: every place we list"},
}


def region_map_svg(ctx, title_id="map-region-title", group="ne"):
    """A region's states with every place marked: a dot for a town or township (faint for one we can't read yet,
    dark for one we read every morning), a ring for a county (an area, not a point), a thin ring for a township
    whose zoning changes reach us through its county, a red pin for a place with a meeting this week. The
    outlines come from geo/<group>_land.json (Census state boundaries, rendered once); the marks from
    geo/town_points.json. Pins link to the pages for a mouse and are skipped by the keyboard (every pinned
    place is also a row on the page)."""
    cfg = REGION_MAPS[group]
    land_path = GEO / cfg["file"]
    if not land_path.exists() or not ctx.points:
        return ""
    land = json.loads(land_path.read_text())
    lon0, lat1, k, scale = land["lon0"], land["lat1"], land["k"], land["scale"]
    X = lambda lon: (lon - lon0) * k * scale
    Y = lambda lat: (lat1 - lat) * scale
    week = this_week_towns(ctx)
    read = {t["id"] for t in ctx.towns if t.get("monitored")}
    points = {tid: v for tid, v in ctx.points.items() if tid.split(":", 1)[0] in cfg["states"]}
    def inside(tid):
        la, lo = points[tid]
        return land["lon0"] - 0.2 <= lo <= land["lon1"] + 0.2 and land["lat0"] - 0.2 <= la <= land["lat1"] + 0.2
    def dot(tid, cls=""):
        la, lo = points[tid]
        t = PLACES.get(tid) or {}
        c = f' class="{cls}"' if cls else ""
        if place_kind(t) == "county":  # an area: a ring, larger than a town's dot
            return f'<circle class="{(cls + " ") if cls else ""}county" cx="{X(lo):.1f}" cy="{Y(la):.1f}" r="{3 if group == "all" else 5}"/>'
        if t.get("coverage") == "via_county" and not t.get("monitored"):
            return f'<circle class="{(cls + " ") if cls else ""}via" cx="{X(lo):.1f}" cy="{Y(la):.1f}" r="{1.5 if group == "all" else 2.2}"/>'
        return f'<path{c} d="M{X(lo):.1f} {Y(la):.1f}h0"/>'
    unread = "".join(dot(t) for t in points if inside(t) and t not in read and t not in week)
    strong = "".join(dot(t) for t in points if inside(t) and t in read and t not in week)
    pins = []
    for t in sorted(week):
        if t not in points or not inside(t):
            continue
        st, town = t.split(":", 1)
        pins.append(f'<a href="{town_path(st, town)}" tabindex="-1">{dot(t, "pin")}'
                    f'<title>{e(place_name(PLACES.get(t)) if st in KIND_STATES else town)}{"" if st == "MA" else ", " + st}</title></a>')
    n_week = len([t for t in week if t in points])
    return (f'<svg class="map map-{group}" viewBox="0 0 {land["width"]} {land["height"]}" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="{title_id}">'
            f'<title id="{title_id}">{cfg["title"]}, with the {n_week} that have a meeting this week marked</title>'
            f'<g class="land-faint">{land["land_faint"]}</g><g class="land">{land["land"]}</g>'
            f'<g class="towns-unread">{unread}</g><g class="towns-read">{strong}</g>'
            f'<g class="towns-week" aria-hidden="true">{"".join(pins)}</g></svg>')


def week_strip_html(ctx, meetings, prefix=""):
    """Seven cells, today first, each with the day's count linking to that day's anchor on the list."""
    counts = Counter(m["date"] for m in meetings if m.get("date") and not m.get("cancelled"))
    cells = []
    start = datetime.strptime(ctx.today, "%Y-%m-%d")
    for i in range(7):
        d = start + timedelta(days=i)
        iso = d.strftime("%Y-%m-%d")
        c = counts.get(iso, 0)
        inner = f'<span class="dow">{d.strftime("%a")}</span><b class="dnum">{d.day}</b>'
        cls = ' class="today"' if i == 0 else ""
        if c:
            cells.append(f'<li{cls}><a href="{prefix}#d-{iso}">{inner}<span class="n"><b>{c}</b> <span class="w">{"meeting" if c == 1 else "meetings"}</span></span></a></li>')
        else:
            cells.append(f'<li{cls}><span class="cell">{inner}<span class="n"></span></span></li>')
    return '<nav class="week-strip" aria-label="The next seven days"><ol>' + "".join(cells) + "</ol></nav>"


HEADLINE = "What towns across Massachusetts, New York and Rhode Island are about to decide"
FIRST_STATES = {"MA", "NY", "RI"}


def site_headline(ctx):
    """The home page's heading: the fixed line while the three first states are the site, else one that fits more."""
    if set(ctx.states) <= FIRST_STATES:
        return HEADLINE
    return f"What towns and counties across {NUM_WORDS.get(len(ctx.states), len(ctx.states))} states are about to decide"


def site_explanation(ctx):
    if set(ctx.states) <= FIRST_STATES:
        return EXPLANATION
    read = sum(m for _, m, _ in ctx.coverage())
    names = join_and([STATE_NAMES.get(st, st) for st in ctx.states])
    return (f"One plain sentence for every agenda item about solar, data centers, zoning and housing, every morning, "
            f"with whether you can speak. From {read} towns, townships and counties in {names}.")
NUM_WORDS = {4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
EXPLANATION = ("One plain sentence for every agenda item about solar, data centers, zoning and housing, "
               "every morning, from 315 towns, with whether you can speak.")


def front_story_html(ctx, st):
    """A front-page story: the headline as the link, then town, board and day, then what the board does."""
    _, say = story_words(st)
    when = f'<time datetime="{st["meeting_date"]}">{e(day_label(st["meeting_date"], ctx))}</time>' if st.get("meeting_date") else "Date not set"
    town = f'{e(st["town"])}{", " + e(st["state"]) if st["state"] != "MA" else ""}'
    who = ", ".join(x for x in (town, e(st["board"]) if st.get("board") else "", when) if x)
    head = st.get("headline") or story_words(st)[0]
    return (f'<li class="front-story"><a href="{e(st["href"])}"><span class="front-head">{e(head)}</span></a>'
            f'<p class="meet-who" data-slop-ignore>{who}</p><p class="meet-say">{e(say)}</p></li>')


def subjects_this_week_html(ctx, meetings):
    """"Data centers: 11 meetings" for each subject with a meeting in the next seven days, linking to its page."""
    end = (datetime.strptime(ctx.today, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
    counts = Counter()
    for m in meetings:
        if not m.get("date") or m["date"] > end or m.get("cancelled"):
            continue
        for key in {tp for en in m["lines"].values() for tp in (en.get("topics") or [])}:
            counts[key] += 1
    items = []
    for tp in TOPIC_PAGES:
        n = counts.get(tp["key"], 0)
        if n:
            items.append(f'<li><a href="/topics/{tp["slug"]}">{e(tp["name"])}</a> <span class="n">{plural(n, "meeting")}</span></li>')
    return f'<ul class="subject-counts">{"".join(items)}</ul>' if items else ""


def home_example_html(ctx, stories):
    """One real example: the next public hearing anyone can go to, in two sentences, with the town's page linked. The
    example is the promise, so it is a hearing people can still attend, not the most recent past meeting."""
    week_end = (datetime.strptime(ctx.today, "%Y-%m-%d") + timedelta(days=10)).strftime("%Y-%m-%d")
    pick = None
    for st in stories:
        if st.get("meeting_date") and ctx.today <= st["meeting_date"] <= week_end and str(st.get("stage") or "").startswith("Hearing"):
            t = ctx.town_by_id.get(f"{st['state']}:{st['town']}")
            if t and t.get("monitored"):
                pick = t
                break
    if not pick:
        return ""
    up_m = [m for m in upcoming_meetings(ctx, pick["id"]) if not m.get("cancelled")
            and any(str(en.get("stage") or "").startswith("Hearing") for en in m["lines"].values())]
    if not up_m:
        return ""
    m = up_m[0]
    subject, who, sents, _ = meeting_row(ctx, m, show_town=False)
    name = f"{pick['town']}{'' if pick['state'] == 'MA' else ', ' + pick['state']}"
    return f"""<section class="next example" aria-labelledby="eg-title">
  <h2 id="eg-title">What {e(name)}’s page says today</h2>
  <blockquote class="example-quote">
    <p><b>{e(subject)}.</b> {e(relative_when(ctx, m, with_time=False))}, {re.sub(r'<[^>]+>', '', who)}. {e(sents[0] if sents else '')}</p>
  </blockquote>
  <p class="more-link"><a href="{town_path(pick['state'], pick['town'])}">Read {e(name)}’s page</a></p>
</section>"""


def build_about(ctx):
    """/about: what the site is, who makes it, how the pages are made, what it costs, how to report a mistake. The one
    page that explains the site."""
    towns_read = sum(m for _, m, _ in ctx.coverage())
    states = join_and(STATE_NAMES.get(x, x) for x in states_in_order(ctx))
    who = f"{OWNER_NAME} in {OWNER_TOWN}" if OWNER_NAME and not OWNER_NAME.endswith("_TBD") and OWNER_TOWN else (
        OWNER_NAME if OWNER_NAME and not OWNER_NAME.endswith("_TBD") else "one person")
    reach = (f'the <a href="/contact">contact page</a>{f" or <a href=\"mailto:{e(OWNER_EMAIL)}\">{e(OWNER_EMAIL)}</a>" if OWNER_EMAIL else ""}')
    body = f"""
<div class="wrap">
<h1>About {e(SITE_NAME)}</h1>
<p>{e(SITE_NAME)} reads the meeting agendas that {towns_read} towns, cities and counties in {e(states)} post online, every morning, and lists the items about solar, battery storage, data centers, moratoriums, zoning changes, affordable housing and cell towers, with the day, the time, the room and a link to the agenda.</p>
<h2>Who makes it</h2>
<p>{e(SITE_NAME)} is made by {e(who)}, not by a company or a town, and no town pays for it. It is not a government website.</p>
<h2>How the pages are made</h2>
<p>Each row shows the agenda’s own words for the item, then the facts around it: whether it is a public hearing, a vote or a discussion, the board, the day, the time and the place. The words are the clerk’s, trimmed; nothing is added that the agenda does not carry. The agenda itself is one tap away under every row. <a href="/how-it-works">How it works</a>.</p>
<h2>What it costs</h2>
<p>Following a town and the towns next to it is free, with no account and no advertising, and it stays that way. Companies that watch many towns for work pay for a <a href="/teams">team plan</a>, which keeps the free side running.</p>
<h2>Getting it wrong</h2>
<p>A row can be wrong: an agenda is scanned badly, a board changes its name, a hearing moves. Tell us through {reach} and we fix it. The town clerk is the last word on dates.</p>
<p><a href="/privacy">Privacy</a>. <a href="/bot">For website managers</a>. <a href="/attorney-general">Massachusetts Attorney General rulings</a>.</p>
</div>
"""
    return page(ctx, f"About | {SITE_NAME}",
                f"What {SITE_NAME} is, who makes it, how the pages are made from the agendas, what it costs, and how to report a mistake.",
                body, "/about")


def build_404(ctx):
    """Our own page for a link that leads nowhere: a meeting page goes when its agenda is replaced or the
    meeting passes, so the page offers the town box and the lists instead of a platform's error."""
    body = f"""
<div class="wrap">
<h1>Page not found</h1>
<p>A meeting’s page goes when the meeting has passed or its agenda was replaced.</p>
{town_box(ctx, label="Town or county" if ctx.has_counties else "Town", button="Search", examples=False)}
<p><a href="/upcoming">Coming up</a>, <a href="/towns">Places</a>, <a href="/search">Search</a>.</p>
</div>
"""
    return page(ctx, f"Page not found | {SITE_NAME}", "Page not found.", body, "/404", noindex=True)


# why we can't read a town, as a short tag after its name in a list of towns
REASON_TAG = {
    "bot_challenge": "website blocks automatic reading",
    "waf_block": "website blocks automatic reading",
    "robots_disallow_site": "website asks automatic readers to stay away",
    "vendor_blocked": "agenda host blocks automatic reading",
    "vendor_robots_disallow": "agenda host asks automatic readers to stay away",
    "js_only": "agenda page needs a full web browser",
    "no_adapter": "agenda system we can’t open yet",
    "no_agenda_listing_found": "no agenda page found",
    "agendas_stale_or_undated": "agendas posted without dates",
    "crawl_delay_exceeds_cap": "website allows fewer than one visit a day",
    "robots_disallow": "website asks automatic readers to stay away",
    "no_agendas_found": "no agenda page found",
    "no_recent_agendas": "no recent dated agendas",
    "documents_blocked": "website blocks the agenda documents",
    "document_store": "agenda system we can’t open yet",
    "website_mismatch": "the website we found is another place’s",
    "unreachable": "website didn’t answer",
    "http_error": "website answered with an error",
    "no_website": "no website found",
}


def county_key(ctx, state, town):
    """"MA:Worcester": a county is named within its state (there is a Bristol County in MA and in RI)."""
    c = (ctx.town_by_id.get(f"{state}:{town}") or {}).get("county") or ""
    return f"{state}:{c}" if c else ""


def county_keys(ctx, meetings):
    """The counties of these meetings, Massachusetts first."""
    keys = {county_key(ctx, m["state"], m["town"]) for m in meetings} - {""}
    return sorted(keys, key=lambda k: (k.split(":")[0] != "MA", k.split(":")[0], k.split(":", 1)[1]))


def county_label(key):
    st, name = key.split(":", 1)
    return f"{name} County" + ("" if st == "MA" else f", {st}")


def cant_read_by_county(ctx):
    """{"MA:Plymouth": "Duxbury, Hanover and Hanson (website blocks automatic reading); Kingston (...)"} for the
    towns we don't read, grouped by the reason."""
    by = defaultdict(lambda: defaultdict(list))
    for t in ctx.towns:
        if t.get("monitored") or not t.get("county"):
            continue
        why = ("zoning changes reach us through the county" if t.get("coverage") == "via_county"
               else REASON_TAG.get(t.get("reason_code") or "", "not worked out yet"))
        by[f"{t['state']}:{t['county']}"][why].append(place_name(t) if t["state"] in KIND_STATES else t["town"])
    out = {}
    for county, reasons in by.items():
        parts = [f"{join_and(sorted(towns))} ({why})" for why, towns in sorted(reasons.items(), key=lambda kv: -len(kv[1]))]
        out[county] = "; ".join(parts)
    return out


def list_tools_html(counties, cant=None, topics=None):
    """The row above a meeting list: county and town filters, the view switch, "only my towns" for people with
    alerts on this device, the count, Clear filters, and under a chosen county the towns there we can't read, with
    the reason. app.js (setupMeetingFilter, setupViewSwitch) runs it."""
    by_state = defaultdict(list)
    for c in counties:
        by_state[c.split(":")[0]].append(c)
    if len(by_state) > 1:  # several states: each state's counties under its name
        opts = "".join(f'<optgroup label="{e(STATE_NAMES.get(st, st))}">'
                       + "".join(f'<option value="{e(c)}">{e(c.split(":", 1)[1])}</option>' for c in cs) + "</optgroup>"
                       for st, cs in by_state.items())
    else:  # the box is labelled County, so the names stand alone ("Plymouth", not "Plymouth County")
        opts = "".join(f'<option value="{e(c)}">{e(c.split(":", 1)[1])}</option>' for c in counties)
    county = f'<label>County<select data-key="county"><option value="">All</option>{opts}</select></label>' if len(counties) > 1 else ""
    topic = ""
    if topics:
        t_opts = "".join(f'<option value="{e(k)}">{e(TOPIC_LABELS.get(k, k))}</option>' for k in TOPIC_LABELS if k in topics)
        topic = f'<label>Topic<select data-key="topic"><option value="">All</option>{t_opts}</select></label>'
    cant_html = ""  # the towns we can't read are listed on /towns under their county, not inside a filter
    return f"""<details class="narrow" data-narrow><summary>Narrow by county, subject or town</summary>
  <div class="filterbar list-tools" data-meeting-filter>
    {county}
    {topic}
    <label>Town<input type="search" data-key="town" autocomplete="off" aria-describedby="town-hint"></label>
    <p class="form-note" id="town-hint">One town, or several with commas. “Amherst, NY” picks that state.</p>
    <p class="count" data-count aria-live="polite"></p>
    <p class="form-note clear-row"><button type="button" class="link-btn" data-clear-filters hidden>Clear filters</button></p>
    <p class="form-note mine-row"><button type="button" class="link-btn" data-my-towns hidden>Only my towns</button></p>
    <p class="form-note cant-list" data-cant-mine hidden></p>
    {cant_html}
  </div></details>"""


SUBJECT_WORDS = ["solar", "battery storage", "data centers", "moratoriums", "clean-energy permit rules", "zoning changes",
                 "affordable housing", "cell towers", "wetlands permits"]
SUBJECTS = join_and(SUBJECT_WORDS)  # "solar, battery storage, ... and wetlands permits"
SUBJECTS_OR = ", ".join(SUBJECT_WORDS[:-1]) + " or " + SUBJECT_WORDS[-1]


def view_switch_html():
    """"Show: Titles only | With details". The page is built in the titles-only view (body.compact), so a reader
    without JavaScript sees what the pressed button says; app.js (setupViewSwitch) applies a remembered choice."""
    return ('<p class="view-switch" data-view-switch><span class="view-label">Show</span>'
            '<button type="button" class="link-btn" data-view="lines" aria-pressed="true">Titles only</button>'
            '<button type="button" class="link-btn" data-view="full" aria-pressed="false">With details</button></p>')


def week_folds(ctx, meetings):
    """Meetings beyond the next 7 days, one closed fold per week ("Week of Nov 2", its items and meetings), so the
    page is a screen of folds rather than a month-long scroll. app.js (setupMeetingFilter) recounts a fold under a
    filter and opens the ones with something left."""
    weeks = []
    for m in meetings:
        d = datetime.strptime(m["date"][:10], "%Y-%m-%d")
        monday = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        if weeks and weeks[-1][0] == monday:
            weeks[-1][1].append(m)
        else:
            weeks.append((monday, [m]))
    out = []
    for monday, ms in weeks:
        label = datetime.strptime(monday, "%Y-%m-%d").strftime("%b %-d")
        out.append(f'<section class="week" aria-labelledby="week-{monday}"><h2 id="week-{monday}" class="week-head">Week of {label}'
                   f' <span class="sub-count" data-week-count>{plural(len(ms), "meeting")}</span></h2>'
                   + day_groups(ctx, ms) + "</section>")
    return "".join(out)


def checkbox_html(name, value, label, i, checked=False):
    """One GOV.UK checkbox: the input, then its label."""
    return (f'<div class="checkbox"><input type="checkbox" id="{i}" name="{name}" value="{e(value)}"{" checked" if checked else ""}>'
            f'<label for="{i}">{e(label)}</label></div>')


def build_upcoming(ctx):
    """/upcoming: every meeting ahead, grouped by day, with a row of state and subject checkboxes above
    (app.js, setupRowFilter)."""
    meetings = ahead_rows(ctx)
    write("upcoming.csv", topic_csv(ctx, meetings, all_items=True))
    topics = {t for m in meetings for v in m["lines"].values() for t in (v.get("topics") or [])}
    state_boxes = "".join(checkbox_html("state", s, STATE_NAMES.get(s, s), f"st-{s.lower()}") for s in states_in_order(ctx))
    topic_boxes = "".join(checkbox_html("topic", k, TOPIC_LABELS[k], f"tp-{k}") for k in TOPIC_LABELS if k in topics)
    end = seven_days_end(ctx)
    soon = [m for m in meetings if m["date"] <= end]
    later = [m for m in meetings if m["date"] > end]
    later_html = (f'<details class="details later"><summary>Later meetings (<span data-later-count>{len(later)}</span>)</summary>'
                  f'<div class="details-body">{rows_by_day(ctx, later, show_town=True, show_state=True, level=3)}</div></details>' if later else "")
    body = f"""
<div class="wrap">
<h1>Coming up</h1>
<form class="filters" data-row-filter aria-label="Narrow the list">
<fieldset class="checkboxes small"><legend>State</legend>{state_boxes}</fieldset>
<fieldset class="checkboxes small"><legend>Subject</legend>{topic_boxes}</fieldset>
<p class="count" data-count aria-live="polite"></p>
</form>
<h2>Next 7 days</h2>
{rows_by_day(ctx, soon, show_town=True, show_state=True, level=3, empty="Nothing on the agendas posted so far.")}
{later_html}
<p><a href="/upcoming.csv" download>Download the list (CSV)</a>. <a href="/trending">Biggest stories, ranked</a>.</p>
</div>
"""
    return page(ctx, f"Coming up | {SITE_NAME}",
                f"Every town and county meeting coming up in {join_and(STATE_NAMES.get(s, s) for s in states_in_order(ctx))} with solar, "
                "battery storage, data centers, zoning, housing or cell towers on the agenda, with a link to each agenda.",
                body, "/upcoming")


# ---------------------------------------------------------------- biggest stories (/trending)
# trending.py ranks upcoming stories and writes data/trending.json (contract in ARCHITECTURE.md).
# The page shows the top 20 still ahead; trending.js re-ranks them toward the visitor's own towns.

def trending_stories(ctx):
    doc = load("trending.json", {"stories": []})
    hits_by_id = {h["id"]: h for h in ctx.hits}
    out = []
    seen_story = set()
    for st in doc.get("stories", []):
        d = st.get("meeting_date") or ""
        if d and d < ctx.today:
            continue
        if st.get("action") in ("withdrawn", "cancelled", "mention", "minutes") or \
                re.match(r"(?i)(?:withdrawn|mentions?|canceled|cancelled)\b", st.get("headline") or ""):
            continue  # not a story anyone acts on
        key = (st.get("state"), st.get("town"), d, re.sub(r"\W+", " ", (st.get("headline") or "").lower())[:50])
        if key in seen_story:
            continue
        seen_story.add(key)
        # The row describes the story's own meeting (its date and board), so the lead hit is one from that
        # meeting; the story's headline stands in when none of its hits is from that day.
        hits = [hits_by_id[i] for i in st.get("hit_ids", []) if i in hits_by_id]
        if st.get("hit_ids") and not hits:
            continue  # every item behind the story was dropped (off the subject): no story
        same_day = [h for h in hits if (h.get("meeting_date") or "")[:10] == d[:10]] if d else []
        # the row shows the meeting's biggest item: a vote or hearing before a discussion, a withdrawal or a mention
        same_day.sort(key=lambda h: (STORY_LEAD_ORDER.get((BRIEFS.get(h["id"]) or {}).get("action") or item_text(h).get("kind") or "", 5),
                                     item_text(h).get("rank", 60)))
        lead = next((h for h in same_day if board_label(h) == st.get("board")), None) or (same_day[0] if same_day else None)
        board = board_label(lead) if lead else st.get("board", "")
        anchor = "#m-" + slugify(f"{st.get('town', '')}-{board}-{d[:10]}") if d and board else ""
        warrant = st.get("board_key") == "town_meeting"
        item = item_text(lead) if lead else {}
        b = BRIEFS.get(lead["id"]) if lead else None
        if b is None and same_day:
            b = next((BRIEFS[h["id"]] for h in same_day if h["id"] in BRIEFS), None)
        line = (b.get("line") or b.get("what")) if b else (plain_say(item.get("say", "")) or plain_story(st.get("headline", "")))
        href = (st.get("town_path") or town_path(st.get("state", "MA"), st.get("town", ""))) + anchor
        if lead and d and d[:10] >= ctx.today:
            href = f"/m/{slugify(f'{lead['town']}-{board}-{d[:10]}')}"
        out.append({
            "line": line, "board": board,
            "stage": brief_stage(b) if b else item.get("stage", ""),
            "id": st["id"], "score": st.get("score", 0), "headline": plain_story(st.get("headline", "")),
            "dek": plain_story(st.get("dek", "")).replace("The warrant lists ", "The warrant (the list of what voters will decide) lists "),
            "quote": st.get("quote", ""), "reasons": story_reasons_for(st, b, item), "topics": st.get("topics", []), "warrant": warrant,
            "towns": st.get("towns", []), "town": st.get("town", ""), "state": st.get("state", ""),
            "href": href,
            "meeting_date": d, "source_url": st.get("source_url", ""),
            # "New on an agenda" only for a project with no earlier meeting in our records
            "new": (not (b and b.get("history")) and not any(w.startswith("Put off") for w in st.get("why", []))
                    and not str(st.get("stage") or "").startswith(("Postponed", "Asks", "Moved"))
                    and not any(((ANALYSIS.get(i) or {}).get("flags") or {}).get("continued") for i in st.get("hit_ids", []))
                    and any(ctx.is_new(hits_by_id[i]) for i in st.get("hit_ids", []) if i in hits_by_id)),
            "brief": b,
            # why it ranks: at most two signs of what is at stake or how stirred up people are
            "why": [w for w in st.get("why", []) if not w.startswith("First time")][:2],
        })
    return out, doc.get("personalize") or {"in_my_towns": 2.0, "in_neighbor_towns": 1.0, "topic_match": 0.5}


def plain_story(text):
    return re.sub(r"\b(?:a|the) Notice of Intent\b", "a wetlands permit request", text).replace("Notice of Intent", "wetlands permit request")


STORY_LEAD_ORDER = {"vote": 0, "hearing": 0, "adopted": 1, "continued": 2, "project": 3, "discussion": 4, "brief": 4,
                    "withdrawn": 8, "cancelled": 8, "mention": 9}


def story_reasons_for(st, b, item):
    """The story's reasons, minus any the item itself contradicts: "Public hearing" when the item's status isn't a
    hearing, "First time this has come up" when the item was put off from an earlier meeting or has a history."""
    stage = str((brief_stage(b) if b else item.get("stage", "")) or "")
    carried = any(w.startswith("Put off") for w in st.get("why", [])) or bool((b or {}).get("history")) \
        or any(w.startswith("Town has an earlier") for w in st.get("why", []))
    out = []
    for r in story_chips(st):
        if r == "Public hearing" and not stage.startswith("Hearing"):
            continue
        if r.startswith("First time") and carried:
            continue
        out.append(r)
    return out


def story_chips(st):
    """The story's reasons as short chips, without repeating the date shown above them."""
    day = ""
    if st.get("meeting_date"):
        d = datetime.strptime(st["meeting_date"][:10], "%Y-%m-%d")
        day = d.strftime("%b %-d")
    city = f"{st.get('state', 'MA')}:{st.get('town', '')}" in CITIES
    out = []
    for r in st.get("reasons", []):
        m = re.fullmatch(r"(Meeting|Hearing|Vote|Town Meeting) (\w{3} \d{1,2})", r)
        if m and m.group(2) == day:
            r = {"Meeting": "", "Hearing": "Public hearing", "Vote": "Vote", "Town Meeting": "Town Meeting vote"}[m.group(1)]
        if re.fullmatch(r"\d+ (?:town|city) boards", r):
            r = "Several boards are handling this" if not r.startswith("2 ") else "Two boards are handling this"
        also = re.fullmatch(r"Also on the (\w{3} \d{1,2}) agenda", r)
        if also:
            board = next((b.get("board") for b in st.get("boards", []) if b.get("meeting_date")
                          and datetime.strptime(b["meeting_date"][:10], "%Y-%m-%d").strftime("%b %-d") == also.group(1)), "")
            r = f"Also on the {board}’s {also.group(1)} agenda" if board else r
        if r == "Town has an earlier vote on this":
            r = "The city voted on this before" if city else "The town voted on this before"
        if r and r not in out:
            out.append(r)
    return out


def story_reasons(st):
    """The grey line under a story: up to two of its reasons, the neighbors' wave last."""
    chips = [c for c in (st.get("reasons") or []) if c and not c.startswith("Also next door")]
    wave = [c for c in (st.get("reasons") or []) if c.startswith("Also next door")]
    return (chips[:2] if len(chips) >= 2 else chips + wave[:1])[:2]


def story_html(ctx, st, level=3, rank=None, reasons=True):
    """One story as a compact row: its rank (or day), town · board · day, the item's line, and the stage word.
    The row links to the meeting's page, where the detail lives."""
    when = f'<time datetime="{st["meeting_date"]}">{e(day_label(st["meeting_date"], ctx))}</time>' if st["meeting_date"] else "Date not set"
    first = f'<span class="row-rank">{rank}</span>' if rank else f'<span class="row-day" data-slop-ignore>{when}</span>'
    day_meta = f'<span>{when}</span>' if rank else ""
    town = f'{e(st["town"])}{", " + e(st["state"]) if st["state"] != "MA" else ""}'
    # "New" rides the meta line, so every headline starts at the same edge
    new = '<span class="is-new">New on an agenda</span>' if st["new"] else ""
    board = f'<span>{e(st["board"])}</span>' if st.get("board") else ""
    stage = stage_html({"stage": st.get("stage")}, {"date": st.get("meeting_date")}, ctx)
    line = headline(st["line"])
    if stage and STATUS_PREFIX.match(line):
        line = STATUS_PREFIX.sub("", line)
        line = line[:1].upper() + line[1:]
    why_list = story_reasons(st) if reasons else []
    why = f'<span class="row-why">{"".join(f"<span>{e(r)}</span>" for r in why_list)}</span>' if why_list else ""
    subject, say = story_words(st)
    say = e(say)
    who = ", ".join(x for x in (town, e(st["board"]) if st.get("board") else "", when) if x)
    return f"""<li class="row" data-id="{e(st['id'])}" data-date="{e(st.get('meeting_date') or '')}" data-topics="{e(' '.join(st.get('topics') or []))}">
  <a href="{e(st['href'])}">{f'<span class="row-rank">{rank}</span>' if rank else ''}<span class="row-line">{e(subject)}</span>
  <span class="row-when" data-slop-ignore>{who}{new}</span>
  <span class="row-say">{say}</span>{why}</a>
</li>"""


def story_words(st):
    """(subject, sentence) for a story: "365-day moratorium on new data centers", "The Planning Board holds a
    public hearing. Anyone can go and speak." """
    line = st.get("line") or st.get("headline") or ""
    entry = {"stage": st.get("stage") or "", "kind": "mention" if re.match(r"Mentions\b", headline(line)) else ""}
    subject = item_subject(line, entry, st.get("meeting_date") or "")
    tm = bool(st.get("warrant")) or (st.get("board") or "") == "Town Meeting"
    pm = {"board_key": "town_meeting" if tm else "", "town": st["town"], "state": st.get("state") or "", "source": ""}
    stage_s = str(st.get("stage") or "")
    if stage_s.startswith(("Postponed", "Asks to postpone", "Moved", "Asked to move", "Canceled", "Withdrawn")):
        say = stage_word(stage_s) + "." if stage_word(stage_s) else ""
    else:
        say = stage_sentence(item_parts(line, entry, st.get("meeting_date") or ""), st.get("board") or "the board", pm)
    return subject, say


def story_meeting(ctx, st):
    """The upcoming meeting a story's row describes (its lead hit's meeting), or None."""
    cache = ctx.__dict__.setdefault("_meetings_by_id", {m["id"][2:]: m for m in upcoming_all(ctx)})
    href = st.get("href") or ""
    return cache.get(href[3:]) if href.startswith("/m/") else None


def trending_json(stories, weights, ctx=None):
    """site/data/trending.json: the stories still ahead, each with its row as the page draws it (trending.js re-ranks
    the rows toward the visitor's towns and redraws them from `html`)."""
    out = []
    for st in stories:
        m = story_meeting(ctx, st) if ctx else None
        html = row_html(ctx, m, attrs=f'data-id="{e(st["id"])}"') if m else ""
        out.append({k: v for k, v in st.items() if k not in ("brief",)} | {"html": html})
    return json.dumps({"personalize": weights, "stories": out}, separators=(",", ":"), ensure_ascii=False)


def build_trending(ctx):
    """/trending: the twenty biggest stories as rows, ranked; the visitor's towns can go first."""
    stories, _ = trending_stories(ctx)
    rows, seen = [], set()
    for st in stories:
        m = story_meeting(ctx, st)
        if not m or m["id"] in seen:
            continue
        seen.add(m["id"])
        rows.append((st, m))
        if len(rows) == 20:
            break
    items = "".join(row_html(ctx, m, rank=i + 1, attrs=f'data-id="{e(st["id"])}"') for i, (st, m) in enumerate(rows))
    topic_boxes = "".join(checkbox_html("topic", k, v, f"tr-{k}") for k, v in TOPIC_LABELS.items() if k not in GATED_TOPICS)
    radios = "".join(f'<div class="radio"><input type="radio" id="when-{v}" name="when" value="{v}"{" checked" if v == "year" else ""}>'
                     f'<label for="when-{v}">{lab}</label></div>' for v, lab in (("week", "This week"), ("month", "This month"), ("year", "This year")))
    body = f"""
<div class="wrap">
<h1>Biggest stories</h1>
<p>Ranked by what is at stake and how many boards are handling it. Add your towns to put theirs first.</p>
<noscript><p>Adding towns needs JavaScript. Without it, every story shows, biggest first.</p></noscript>
<form class="story-towns" id="story-towns" aria-label="Your towns">
<label class="label" for="story-town">Your towns</label>
<div class="field-row"><input class="input" id="story-town" type="text" list="story-town-list" autocomplete="off" autocapitalize="words" spellcheck="false"><button class="button" type="submit">Add</button></div>
<datalist id="story-town-list"></datalist>
<ul class="chips" id="story-chips" aria-label="Your towns"></ul>
<div class="checkbox small" id="story-near-row" hidden><input type="checkbox" id="story-near" checked><label for="story-near">Include the towns next to them</label></div>
<p class="field-error" id="story-town-error" role="alert" hidden></p>
</form>
<details class="details" id="trend-filter-box"><summary>Filter by date or topic</summary><div class="details-body">
<form class="trend-filters" id="trend-filters" aria-label="Narrow the list">
<fieldset class="radios small"><legend>When</legend>{radios}</fieldset>
<fieldset class="checkboxes small"><legend>Topics</legend>{topic_boxes}</fieldset>
</form>
</div></details>
<p class="count" id="trend-count" aria-live="polite"></p>
<ol class="rows" id="trend-all">{items}</ol>
<ol class="rows" id="trend-mine" hidden></ol>
{'' if rows else '<p>Nothing big on the agendas posted so far.</p>'}
<details class="details"><summary>How the ranking works</summary><div class="details-body">
<p>Each story gets points for what it is (a data center, battery storage, a ban or moratorium, large solar), how big it is, how final the step is (a vote or hearing counts more than a discussion), how many boards and meetings have taken it up, whether neighboring towns have the same subject on their agendas, whether regional news has named the town, and how soon the meeting is.</p>
</div></details>
</div>
"""
    return page(ctx, f"Biggest stories | {SITE_NAME}",
                f"Bans, moratoriums and large solar, battery storage and data center projects coming up at town and county meetings in "
                f"{join_and(STATE_NAMES.get(s, s) for s in states_in_order(ctx))}, ranked.",
                body, "/trending", scripts=("/trending.js",), og_title="Biggest stories")


# ---------------------------------------------------------------- town pages

def rules_count(tracked, ag_rows):
    ruled = {r.get("decision_date") for r in ag_rows}
    return len([i for i in tracked if not (i.get("key_date") in ruled and "attorney general" in (i.get("status") or "").lower())]) + len(ag_rows)


def rules_html(ctx, tracked, ag_rows, town):
    parts = []
    ruled = {r.get("decision_date") for r in ag_rows}
    tracked = [i for i in tracked if not (i.get("key_date") in ruled and "attorney general" in (i.get("status") or "").lower())]
    for i in sorted(tracked, key=lambda i: i.get("key_date") or "", reverse=True):
        parts.append(f"""<li><p><b>{e(i.get('action', ''))}</b>, {e(i.get('topic', '').lower())}. {e(i.get('status', ''))}, {fmt_date(i.get('key_date'))}.</p>
<p class="small">{e(i.get('summary', ''))}</p>{sources_html(i.get('sources', []))}</li>""")
    for r in sorted(ag_rows, key=lambda r: r.get("decision_date") or "", reverse=True):
        case = f", case {e(str(r['case_number']))}{e(r.get('letter_note', ''))}" if r.get("case_number") else ""
        kind = r.get("record_type")
        who = {"ag_decision": "Attorney General", "court_ruling": "Court ruling", "city_ordinance": "City council",
               "pending_ag_review": "Attorney General review"}.get(kind, "Ruling")
        dated = "letter dated" if kind == "ag_decision" else ("meeting" if (r.get("outcome") or "").startswith("proposed") else "decided")
        when = decided_text(r) if r.get("date_note") else f"{dated} {fmt_date(r.get('decision_date'))}"
        posted = "copy of the letter the town posted" in (r.get("portal_document_name") or "")
        label = r.get("source_label") or (("Town Clerk’s posting of the decision" if posted else "Decision letter") if kind == "ag_decision" else "Source")
        letter = (f'<a href="{e(r["letter_url"])}" rel="nofollow noopener" target="_blank">{label}{case}</a>' if r.get("letter_url") else "")
        parts.append(f"""<li><p><b>{who}: {e((r.get('outcome') or '').lower())}</b> ({e(when)}). {e(r.get('article', ''))}, {e(r.get('bylaw_type', ''))}.</p>
<p class="small">{e(r.get('summary', ''))} {letter}</p></li>""")
    return f'<ul class="plain rules">{"".join(parts)}</ul>'


def short_day(iso):
    return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b %-d")


def next_posted(ctx, t):
    """(date, board) of the soonest agenda already posted for a meeting still ahead, if any."""
    ahead = sorted(((d.get("meeting_date") or ctx.doc_dates.get(d.get("url")) or "")[:10], board_label(d))
                   for d in ctx.docs_by_town.get(t["id"], []))
    ahead = [x for x in ahead if x[0] >= ctx.today]
    return ahead[0] if ahead else None


def clerk_phone(t):
    return CLERKS.get(t["id"], "")


def upcoming_meetings(ctx, tid):
    """The town's upcoming meetings with items (cached: town pages also show the towns next door)."""
    cache = ctx.__dict__.setdefault("_upcoming", {})
    if tid not in cache:
        cache[tid] = group_meetings(ctx, sorted((h for h in ctx.hits_by_town.get(tid, []) if ctx.is_upcoming(h)),
                                                key=lambda h: (h.get("meeting_date") or "", h.get("board") or "")))
    return cache[tid]


# ---------------------------------------------------------------- the plain-voice paragraph
# One to three sentences per meeting, the way a neighbour would tell you: when, who, what, where, whether you can
# speak, what moved. Composed from the same lines the rows show; the rows stay under "Details".

def relative_when(ctx, m, with_time=True):
    """"Tonight at 6:30 pm", "Tomorrow at 7 pm", "Tuesday at 6:30 pm", "Next Tuesday (Nov 3) at 7 pm", "On Nov 17"."""
    if not m.get("date"):
        return "At a date not set yet"
    today = datetime.strptime(ctx.today, "%Y-%m-%d").date()
    d = datetime.strptime(m["date"][:10], "%Y-%m-%d").date()
    days = (d - today).days
    t = (m.get("time") or "") if with_time else ""
    at = f" at {t}" if t else ""
    # absolute, with the day name: a page built in the morning is read that night and the next day
    return d.strftime("%a %b %-d") + ("" if d.year == today.year else f", {d.year}") + at


ITEM_SUFFIX = re.compile(r"^(?P<what>.+?):\s*(?P<how>(?:[\w ,]*?\s)?(?:hearing|discussion|vote|Town Meeting vote)(?:\s*\(Article \d+\))?(?:\s+continues(?:\s+from)?(?:\s+[A-Z][a-z]{2}\s+\d{1,2})?)?)$")


def lower_first(s):
    return s[:1].lower() + s[1:] if s and not re.match(r"^(?:[A-Z]{2,}|\d|[A-Z][a-z]+ [A-Z])", s) else s


def sentence(s):
    s = s.strip()
    return s if s.endswith((".", "!", "?", "…")) else s + "."


ARTICLE_RE = re.compile(r"^(?:a|an|the)\s+", re.I)


def item_parts(text, entry, mdate=""):
    """What one item is and what the board does with it: {"kind": "hearing"|"continues"|"vote"|"maybe_vote"|"talk"|
    "talk_again"|"sign"|"mention"|"decide"|"takeup", "what": "a solar farm at 5 Main St", "art": "(Article 15)",
    "day": "Sep 23", "frm": True}. None for a bare mention or a moved, canceled or withdrawn item (those get their
    own sentence)."""
    stage = str(entry.get("stage") or "")
    t = headline(plain_say(text)).strip()
    t = STATUS_PREFIX.sub("", t)
    t = re.sub(r"\ban item (?:on|about) ", "", t, flags=re.I)
    continued = bool(re.search(r"\s*\(continued from an earlier meeting\)", t))
    t = re.sub(r"\s*\(continued from an earlier meeting\)", "", t)
    if entry.get("kind") == "mention" and re.match(r"Mentions\b", t):
        return None
    if stage.startswith(("Postponed", "Asks to postpone", "Moved", "Asked to move", "Canceled", "Withdrawn")):
        return None
    if re.match(r"^Withdraws ", t):
        return None
    out = {"kind": "takeup", "what": "", "art": "", "day": "", "frm": False}
    m = ITEM_SUFFIX.match(t)
    if m:
        what, how = lower_first(m.group("what").strip()), m.group("how")
        art = re.search(r"\(Article \d+\)", how)
        out["what"], out["art"] = what.rstrip("."), (art.group(0) if art else "")
        cont = re.search(r"continues(?:\s+from)?(?:\s+([A-Z][a-z]{2}\s+\d{1,2}))?", how)
        if cont:
            day = cont.group(1) or ""
            same_day = bool(day) and mdate and datetime.strptime(mdate[:10], "%Y-%m-%d").strftime("%b %-d") == day
            out.update(kind="continues", day="" if same_day else day, frm="from" in cont.group(0))
        elif "vote" in how:
            out["kind"] = "maybe_vote" if stage.startswith("Possible vote") else "vote"
        elif "hearing" in how:
            out["kind"] = "continues" if continued else "hearing"
        else:
            out["kind"] = "talk_again" if continued else "talk"
        return out
    for rx, kind in ((r"^Holds a hearing on (.+)$", "hearing"), (r"^Discusses (.+)$", "talk"), (r"^Votes on (.+)$", "vote"),
                     (r"^Decides on (.+)$", "decide"), (r"^Signs the decision: (.+)$", "sign"), (r"^Mentions (.+)$", "mention")):
        mm = re.match(rx, t)
        if mm:
            what = re.sub(r"\s*\(no vote listed\)$", "", mm.group(1)).rstrip(".")
            out["what"] = lower_first(what)
            if kind == "talk" and stage.startswith("Possible vote"):
                kind = "maybe_vote"
            elif continued and kind == "hearing":
                kind = "continues"
            elif continued and kind == "talk":
                kind = "talk_again"
            out["kind"] = kind
            return out
    out["what"] = lower_first(t.rstrip("."))
    return out


def clause_text(p, past=False):
    """The item as a verb phrase after "the Planning Board": "holds a hearing on a solar farm at 5 Main St"."""
    what, art = p["what"], (" " + p["art"] if p["art"] else "")
    k = p["kind"]
    if k == "continues":
        tail = (f" from {p['day']}" if p["frm"] else f" on {p['day']}") if p["day"] else ""
        return f"{'continued' if past else 'continues'} its hearing on {what}{tail}"
    now = {"hearing": f"holds a hearing on {what}", "vote": f"votes on {what}{art}", "maybe_vote": f"may vote on {what}{art}",
           "talk": f"talks about {what}", "talk_again": f"continues talking about {what}", "sign": f"signs its decision on {what}",
           "mention": f"mentions {what}", "decide": f"decides on {what}"}
    then = {"hearing": f"held a hearing on {what}", "vote": f"voted on {what}{art}", "maybe_vote": f"could vote on {what}{art}",
            "talk": f"talked about {what}", "talk_again": f"talked again about {what}", "sign": f"signed its decision on {what}",
            "mention": f"mentioned {what}", "decide": f"decided on {what}"}
    return (then if past else now).get(k, f"{'took' if past else 'takes'} up {what}")


def item_clause(text, entry, board, mdate=""):
    p = item_parts(text, entry, mdate)
    return clause_text(p) if p else None


GENERIC_SUBJECTS = {"zoning change", "zoning changes", "battery storage", "solar", "affordable housing", "data centers",
                    "a zoning change", "cell tower", "wetlands permit", "zoning"}


def tidy_subject(what):
    """Parcel codes and map-lot numbers out of a heading: "001- 0555 Morses Lane Solar 1 LLC at 001-0555 Morses Lane"
    -> "Morses Lane Solar 1 LLC on Morses Lane"."""
    what = re.sub(r"^(?:map|lot|parcel)?\s*\d{1,3}\s*-\s*\d{2,5}\s*[,:]?\s+", "", what, flags=re.I)
    what = re.sub(r"\bat\s+\d{1,3}\s*-\s*\d{2,5}\s+(?=[A-Z])", "on ", what)
    what = re.sub(r"\s*\((?:map|lot|parcel)[^)]*\)", "", what, flags=re.I)
    return what.strip()


def item_subject(text, entry, mdate=""):
    """The item as a heading: "Solar farm at 235 Main Street", "Temporary ban on new data centers (a moratorium)"."""
    p = item_parts(text, entry, mdate)
    if p and p["what"]:
        what = ARTICLE_RE.sub("", p["what"]).strip()
    else:
        t = STATUS_PREFIX.sub("", headline(plain_say(text))).strip().rstrip(".")
        t = re.sub(r"^(?:Withdraws|Mentions|Holds a hearing on|Discusses|Votes on|Decides on)\s+", "", t)
        t = re.sub(r"\s*\((?:the )?applicant asked\)", "", t)
        t = re.sub(r"\s+(?:moves|moved|is moved|postponed|continued|is continued|is canceled|is cancelled)\b.*$", "", t, flags=re.I)
        t = re.sub(r":\s*[^:]*\b(?:hearing|discussion|vote)\b[^:]*$", "", t)
        what = ARTICLE_RE.sub("", t)
    what = tidy_subject(what)
    what = what[:1].upper() + what[1:]
    return what[:110].rsplit(" ", 1)[0] + "…" if len(what) > 110 else what


def stage_sentence(p, board, m, speak="", past=False):
    """What the board does with the item whose subject is the heading, as a sentence or two a neighbour would say.
    `past` for a meeting that has happened: what the agenda listed, in the past tense."""
    b = "Town Meeting" if m["board_key"] == "town_meeting" else f"the {board}"
    B = b[:1].upper() + b[1:]
    k = p["kind"] if p else "mention"
    art = f" {p['art']}" if p and p["art"] else ""
    if m["board_key"] == "town_meeting":
        return (f"Town Meeting voted on this{art}." if past else f"Town Meeting votes on this{art}. Registered voters of {m['town']} decide.")
    if m.get("source") == "massdep_wetlands":
        return "Filed with the state; the Conservation Commission hasn’t heard it yet."
    can_speak = ("It was a public hearing." if past else (speak or speak_anyone(m)))
    own = B + ("’" if B.endswith("s") else "’s")
    if k == "hearing":
        return f"{B} held a public hearing." if past else f"{B} holds a public hearing. {can_speak}"
    if k == "continues":
        started = f"; it started {p['day']}" if p["day"] else ""
        return f"{own} hearing continued{started}." if past else f"{own} hearing continues{started}. {can_speak}"
    if k == "vote":
        return f"{B} was set to vote on this." if past else f"{B} votes on this."
    if k == "maybe_vote":
        return f"{B} could vote on this." if past else f"{B} may vote on this; the agenda doesn’t say for sure."
    if k == "talk":
        return f"{B} talked about this; no vote was listed." if past else "Discussion only; no vote is listed."
    if k == "talk_again":
        return f"{B} picked this up again." if past else "Discussion again; no vote is listed."
    if k == "sign":
        return f"{B} signed its decision." if past else f"{B} signs its decision."
    if k == "decide":
        return f"{B} decided on this." if past else f"{B} decides on this."
    if k == "mention":
        return (f"It came up on {b}’s agenda, with nothing set to be discussed or decided." if past
                else "Comes up on the agenda; nothing is set to be discussed or decided.")
    return f"{B} took this up." if past else f"{B} takes this up."


def moved_sentences(m):
    """"Federal Pond Solar’s hearing at 104 Tremont Street moves to Nov 10 (the applicant asked)." and the like."""
    out = []
    for text, entry in m["lines"].items():
        stage = str(entry.get("stage") or "")
        t = STATUS_PREFIX.sub("", headline(plain_say(text))).rstrip(".")
        if stage.startswith(("Postponed", "Asks to postpone", "Moved", "Asked to move")):
            t = re.sub(r"\bmoves to (Mon|Tue|Wed|Thu|Fri|Sat|Sun) ", "moves to ", t)
            t = re.sub(r"\s*\((?:the )?applicant asked\)", ", because the applicant asked", t)
            out.append(t[:1].upper() + t[1:] + ".")
        elif stage.startswith("Canceled"):
            out.append((t if re.search(r"\bcancel", t, re.I) else f"{t} is canceled")[:1].upper() + (t if re.search(r"\bcancel", t, re.I) else f"{t} is canceled")[1:] + ".")
        elif stage.startswith("Withdrawn"):
            t2 = re.sub(r"^Withdraws ", "The applicant withdraws ", t)
            out.append(t2[:1].upper() + t2[1:] + ".")
    return out


def meeting_paragraph(ctx, m):
    """The meeting in plain words. Returns (sentences, main_entry)."""
    board = meeting_board(m)
    ordered = sorted(m["lines"].items(), key=lambda kv: kv[1].get("rank", 60))
    clauses = []
    for t, en in ordered:
        p = item_parts(t, en, m.get("date") or "")
        c = clause_text(p) if p else None
        if not c:
            continue
        k = quote_key(c)
        if any(k[:48] == quote_key(c2)[:48] or k in quote_key(c2) or quote_key(c2) in k for c2, _, _ in clauses):
            continue
        clauses.append((c, en, p))
    when = relative_when(ctx, m)
    subject = "Town Meeting" if m["board_key"] == "town_meeting" else f"the {board}"
    out = []
    if m.get("cancelled"):
        out.append(f"{board}’s meeting {when[:1].lower() + when[1:]} is canceled.")
    elif clauses:
        first = clauses[0][0]
        if len(clauses) == 1:
            out.append(sentence(f"{when}, {subject} {first}"))
        elif len(clauses) == 2:
            out.append(sentence(f"{when}, {subject} {first}, and {clauses[1][0]}"))
        else:
            out.append(sentence(f"{when}, {subject} {first}"))
            rest = [c for c, _, _ in clauses[1:4]]
            out.append(sentence("Also on the agenda, it " + "; ".join(rest) + ("" if len(clauses) <= 4 else f"; and {len(clauses) - 4} more")))
    else:
        mentions = [t for t, en in ordered if en.get("kind") == "mention"]
        if mentions:
            subj = ", ".join(sorted({TOPIC_LABELS.get(x, x).lower() for en in m["lines"].values() for x in (en.get("topics") or [])})[:3])
            out.append(f"{when}, {subject} meets. {(subj or 'One of our subjects')[:1].upper() + (subj or 'one of our subjects')[1:]} comes up on the agenda, but there’s no separate item on it.")
    main = clauses[0][1] if clauses else (ordered[0][1] if ordered else {})
    b = (main or {}).get("brief") or {}
    what = (b.get("what") or "").strip()
    if what and len(what) <= 260 and quote_key(what)[:40] != quote_key(out[0] if out else "")[:40]:
        out.append(sentence(what))
    place = place_text(m["place"]) if m.get("place") and m.get("source") != "massdep_wetlands" else ""
    place = re.sub(rf",\s*{re.escape(m['town'])}\b,?\s*(?:MA|NY|RI|Massachusetts)?\.?\s*(?:\d{{5}})?(?=,|$)", "", place).strip(" ,")
    online = place == "Online meeting"
    where = "It’s online" if online else (f"It’s at {place}" if place else "")
    hearing = any(str(en.get("stage") or "").startswith("Hearing") for _, en in ordered)
    if m["board_key"] == "town_meeting":
        out.append((f"{where}; " if where else "") + f"registered voters of {m['town']} decide.")
    elif where and hearing:
        out.append(f"{where}, and anyone can go and speak.")
    elif where:
        out.append(where + ".")
    elif hearing:
        out.append("Anyone can go and speak.")
    out += moved_sentences(m)
    return out, main


def row_place(m):
    """"Town Hall", "online", "Town Hall, or online": the place without the town's own name and ZIP."""
    if not m.get("place") or m.get("source") == "massdep_wetlands":
        return ""
    place = place_text(m["place"])
    if place == "Online meeting":
        return "online"
    place = re.sub(rf",\s*{re.escape(m['town'])}\b,?\s*(?:MA|NY|RI|Massachusetts)?\.?\s*(?:\d{{5}})?(?=,|$)", "", place).strip(" ,")
    return place


def doc_link_html(ctx, m, verb=True, short=False, page=None):
    """"Read the Oct 28 agenda (PDF)": one link per meeting, named for what it opens, the town and board for a screen reader.
    With `page` (item_page) the link opens the PDF at the item's page and says which."""
    d = m["docs"][0] if m["docs"] else None
    if not d:
        return ""
    if m["source"] == "massdep_wetlands":
        what = "the state filing"
    elif m["board_key"] == "town_meeting":
        what = "the Town Meeting warrant"
    else:
        what = f"the {short_day(m['date'])} agenda" if m.get("date") else "the agenda"
    label = (f"Read {what}" if verb else what[:1].upper() + what[1:]) + (" (PDF)" if d["pdf"] else "")
    where = f"{m['town']} {meeting_board(m)}"
    if short:  # in a row's who-line: "Agenda (PDF)", the town, board and day for a screen reader
        label = ("Warrant" if m["board_key"] == "town_meeting" else ("Filing" if m["source"] == "massdep_wetlands" else "Agenda")) + (f", page {page}" if page else "") + (" (PDF)" if d["pdf"] else "")
        day = m.get("from_date") or m.get("date")  # a virtual meeting's document is the earlier agenda that set the day
        where = f"{m['town']} {meeting_board(m)}, {short_day(day) if day else 'undated'}"
    elif page:
        label = label.replace(" (PDF)", f", page {page} (PDF)")
    return (f'<a class="item-link" href="{e(page_href(d["url"], page))}" rel="nofollow noopener" target="_blank">{e(label)}'
            f'<span class="sr-only">: {e(where)}</span></a>')


# A bare acronym the first time it appears in a row gets its plain words. Applied once per row, subject first.
FIRST_USE = [
    (re.compile(r"\bZBA\b"), "Zoning Board of Appeals (ZBA)"),
    (re.compile(r"\bB\.?E\.?S\.?S\.?\b"), "battery storage (BESS)"),
    (re.compile(r"\bNOI\b"), "wetlands permit request (NOI)"),
    (re.compile(r"\bFRCOG\b"), "Franklin Regional Council of Governments (FRCOG)"),
    (re.compile(r"\bMBTA Communities\b"), "MBTA Communities (the state’s rule that towns near transit allow apartments by right)"),
    (re.compile(r"\b40R\b"), "40R (state-backed zoning for denser housing)"),
    (re.compile(r"\bANR\b"), "ANR (a lot split that needs no subdivision approval)"),
    (re.compile(r"\bRDA\b"), "RDA (a request to the Conservation Commission to rule whether wetlands rules apply)"),
    (re.compile(r"\bOSRD\b"), "OSRD (open-space residential design)"),
]


# The same for the four states' acronyms; the shared list runs first.
STATE_FIRST_USE = {
    "VA": [(re.compile(r"\bBZA\b"), "Board of Zoning Appeals (BZA)"), (re.compile(r"\bSUP\b"), "special use permit (SUP)"),
           (re.compile(r"\bCUP\b"), "conditional use permit (CUP)"), (re.compile(r"\bZTA\b"), "zoning text amendment (ZTA)"),
           (re.compile(r"\bZMAP\b"), "zoning map amendment (ZMAP)")],
    "MD": [(re.compile(r"\bZTA\b"), "zoning text amendment (ZTA)"), (re.compile(r"\bCPCN\b"), "state power-plant permit (CPCN)"),
           (re.compile(r"\bM-NCPPC\b"), "the Maryland-National Capital Park and Planning Commission (M-NCPPC)"),
           (re.compile(r"\bSMA\b"), "sectional map amendment (SMA)")],
    "MI": [(re.compile(r"\bSLU\b"), "special land use (SLU)"), (re.compile(r"\bCREO\b"), "compatible renewable energy ordinance (CREO)")],
    "OH": [(re.compile(r"\bBZA\b"), "Board of Zoning Appeals (BZA)"), (re.compile(r"\bOPSB\b"), "Ohio Power Siting Board (OPSB)")],
}


def explain_terms(parts, state=None):
    """The list of strings for one row, with each acronym's plain words on its first use only."""
    out, seen = [], set()
    for text in parts:
        for rx, words in FIRST_USE + STATE_FIRST_USE.get(state, []):
            if rx.pattern in seen:
                continue
            if rx.search(text) and words.lower() not in text.lower():
                text = rx.sub(words, text, count=1)
                seen.add(rx.pattern)
        out.append(text)
    return out


KIND_ORDER = {"hearing": 0, "continues": 0, "vote": 1, "maybe_vote": 1, "decide": 1, "sign": 2, "talk": 3, "talk_again": 3,
              "takeup": 3, "mention": 5, "none": 6}


def meeting_kind(m):
    """"hearing", "vote", "talk" or "mention": the main item's kind, so a day lists what people can act on first."""
    if m.get("cancelled"):
        return "none"
    best = None
    for t, en in sorted(m["lines"].items(), key=lambda kv: kv[1].get("rank", 60)):
        p = item_parts(t, en, m.get("date") or "")
        k = p["kind"] if p else ("mention" if en.get("kind") == "mention" else "none")
        if best is None or KIND_ORDER.get(k, 6) < KIND_ORDER.get(best, 6):
            best = k
    return best or "none"


def meeting_row(ctx, m, show_town=True):
    """The meeting as a neighbour tells it: (subject, who-line html, sentences, main entry). The subject is the
    main item; the who-line is town, board, time and place; the sentences say what the board does, what the
    write-up adds, what else is on the agenda, and what moved."""
    board = meeting_board(m)
    ordered = sorted(m["lines"].items(), key=lambda kv: kv[1].get("rank", 60))
    parts = []
    for t, en in ordered:
        p = item_parts(t, en, m.get("date") or "")
        if not p:
            continue
        k = quote_key(clause_text(p))
        if any(k[:48] == quote_key(clause_text(p2))[:48] or k in quote_key(clause_text(p2)) or quote_key(clause_text(p2)) in k
               for _, _, p2 in parts):
            continue
        parts.append((t, en, p))
    if parts:
        text, main, mp = parts[0]
    elif ordered:
        text, main, mp = ordered[0][0], ordered[0][1], None
    else:
        text, main, mp = "", {}, None
    subject = item_subject(text, main, m.get("date") or "") if text else board
    if show_town and subject.lower() in GENERIC_SUBJECTS:
        subject = f"{subject} in {m['town']}"  # nine rows that all say "Zoning change" tell nobody apart
    if m.get("cancelled"):
        subject = f"Canceled: {subject[:1].lower() + subject[1:] if not re.match(r'^[A-Z][A-Z0-9]|^\d', subject) else subject}"
    who = []
    if show_town:
        who.append(ctx.town_link(m["state"], m["town"]) + ("" if m["state"] == "MA" else e(f", {m['state']}")))
    at_county = county_meeting(m)  # a county body's agenda, filed under the township it concerns
    who.append(("at the " if at_county else "") + e(board) if m["board_key"] != "town_meeting" else "Town Meeting")
    if m.get("time") and m.get("date"):
        who.append(e(m["time"]))
    place = row_place(m)
    if place:
        who.append(e(place))
    who_html = ", ".join(who)
    sents = []
    if m.get("cancelled"):
        sents.append(for_place("The town canceled this meeting.", m["state"], m["town"]))
    else:
        rule = speak_rule(m)
        speak = rule if rule and len(rule) <= 140 else ""
        past = bool(m.get("date")) and m["date"] < ctx.today
        sents.append(stage_sentence(mp, board, m, speak=speak, past=past))
        if at_county:
            sents.append(f"This is the county’s meeting, not the {place_noun(PLACES.get(m['id'][:0] + m['state'] + ':' + m['town']))}’s own.")
        b = (main or {}).get("brief") or {}
        what = (b.get("what") or "").strip()
        # a write-up under 25 words rides the row; a longer one waits under Details, where the item row prints it
        if what and len(what.split()) <= LONG_SENTENCE_WORDS and quote_key(what)[:40] != quote_key(subject)[:40]:
            sents.append(sentence(what))
        rest = [clause_text(p, past=past) for _, _, p in parts[1:4]]
        if rest:
            more = f", and {len(parts) - 4} more" if len(parts) > 4 else ""
            where = "warrant" if m["board_key"] == "town_meeting" else "agenda"
            also = f"Also on the {where}, it " + join_and(rest) + more
            if len(also.split()) > LONG_SENTENCE_WORDS:  # the short names instead of the full clauses
                names = [lower_first(item_subject(t, en, m.get("date") or "")) for t, en, _ in parts[1:4]]
                also = f"Also on the {where}: " + "; ".join(names) + more
            if len(also.split()) > LONG_SENTENCE_WORDS:
                also = f"Also on the {where}: {names[0]}" + (f", and {len(parts) - 2} more" if len(parts) > 2 else "")
            sents.append(sentence(also))
    for x in moved_sentences(m):
        if m.get("date") and m["date"] < ctx.today:
            x = re.sub(r"\bmoves to\b", "moved to", x)
            x = re.sub(r"\bis canceled\b", "was canceled", x)
        sents.append(x)
    subject, *sents = explain_terms([subject] + sents, m["state"])
    return subject, who_html, sents, main


# ---------------------------------------------------------------- rows: the agenda's own line, one meta line, one link
# A row shows the agenda's own words for its main item (the headline), then one line of labels and facts in plain
# commas, then the source link. Nothing is composed into a sentence; the old reading (item_subject) is the fallback
# only when no clean agenda line exists.

HEAD_WORDS = re.compile(r"solar|photovoltaic|\bpv\b|batter|\bbess\b|energy|data cent|moratori|\b40\s?[br]\b|comprehensive permit|"
                        r"wireless|cell tower|telecom|antenna|\btowers?\b|zoning|rezon|ordinance|by-?laws?|wetland|notice of intent|"
                        r"\bnoi\b|housing|dwelling|apartment|special permit|variance|site plan|special (?:use|exception|land use)|"
                        r"conditional use|substation|\bwind\b|turbine|quarry|gravel|subdivision|overlay|district|warrant|article|"
                        r"\bpermit\b|planned development|interconnection|transmission|generat|electric|storage", re.I)
ROW_BULLET = re.compile(r"^(?:[\s«»+•·¢~*>\-–—|_]+|(?:[eo]|¢)\s+(?=[#A-Z0-9“\"]))")
ROW_NUMBER = re.compile(r"^(?:(?:\d{1,2}[a-z]?|[A-Za-z]|[ivxIVX]{1,4})[.)\]]\s+(?=[\w“\"#(])|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})\)\s+"
                        r"|[A-Z]\.\d{1,2}[.)]\s+|\d{1,2}(?:\.\d{1,2}){1,2}[.)]?\s+(?=[A-Z])"
                        r"|(?:Article|Art\.|Item|Agenda Item|Order|No\.)\s*#?\s*\d{1,3}[A-Z]?\s*[.:\-–—)]+\s*"
                        r"|\d{1,2}:\d{2}\s*(?:[ap]\.?\s?m\.?)?(?:\s*[-–—:]+\s*|\s+)|\d{1,2}/\d{1,2}/\d{2,4}\s*[-–—:]*\s*"
                        r"|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}\s*[-–—:]*\s*)", re.I)
ROW_HEADING = re.compile(r"^(?:(?:continued |cont['’]d )?public hearings?(?: cont['’]d| continued)?|continued|cont['’]d|new business|old business|"
                         r"unfinished business|other business|discussion items?|discussion|action items?|consent agenda|correspondence|"
                         r"what['’]s being considered|re|request by|applicant|agenda items?|legislative items?|regular agenda|hearings?|"
                         r"zoning items?|planning items?|public hearing items?|items? for discussion|presentations?|appointments?|reports?|"
                         r"announcements?|town board referral|received|business|minutes|signature|signing|new mail|mail|notice|"
                         r"general business|board discussion \d?)", re.I)
# "Purpose: To consider…", "Staff Contact(s): …": a label a clerk puts before the words; the words are the line.
ROW_LABEL = re.compile(r"^(?:[A-Z][A-Za-z()/]*\s){0,2}(?:Purpose|Description|Summary|Request|Subject|Title|Location|Applicant|Owner|Contact\(s\)|"
                       r"Contact|Presenter|Sponsor|Recommendation|Action|Background|Topic|Matter|Matters|Project|Address|Agenda|Hearing|Petitioner|"
                       r"Case|Docket|Property|Proposal):\s+(?=[A-Z0-9“\"(])")
ROW_MIDLABEL = re.compile(r"\s[A-Z][A-Za-z()/]{2,24}(?:\s[A-Z][A-Za-z()/]{2,24})?:\s+(?=[A-Z])")
NOTICE_VERB = re.compile(r"\bto (?:hear|consider|act (?:up)?on|review|discuss|take up|receive|open)\s+(?=(?:the|a|an)\s)", re.I)
# The legal boilerplate a clerk appends to an item ("… pursuant to Section 290-3-1 of the Zoning By Law, located at
# Assessor's Map 123, Lot 13"): the line ends where it starts.
LEGAL_CUT = re.compile(r"[,;]?\s+(?:pursuant to|in accordance with|under (?:Section|Sec\.|§|M\.?G\.?L\.?|G\.?L\.?\s+c\.|Chapter|Article|the provisions)|"
                       r"per (?:M\.?G\.?L\.?|G\.?L\.?|Section|Chapter)|as provided (?:in|by|under|for)|as required (?:by|under)|as set forth in|"
                       r"as defined in|in conformance with|in compliance with)\b.*$", re.I)
PARCEL_CUT = re.compile(r"[,;]?\s+located (?:at|on)\s+\(?\s*(?:assessor|map|lot|parcel|plat|block|tax map|tm\b)\b.*$", re.I)
FUNCTION_WORDS = {"to", "of", "for", "and", "the", "a", "an", "in", "on", "at", "by", "with", "or", "that", "from", "is", "which", "as",
                  "under", "per", "its", "their", "this", "these", "those", "be", "are", "was", "were", "has", "have", "will", "shall"}
# Minutes narrative and table text are not an agenda line.
JUNK_START = re.compile(r"^(?:(?:She|He|They)\b|(?:Mr|Ms|Mrs|Dr)\.\s|The Board voted\b|Motion by\b|Proof of\b|Correspondence\b|Approval of Minutes\b)", re.I)
JUNK_VERBS = re.compile(r"\b(?:said|stated|noted|addressed|asked|moved|seconded|discussed|reported)\b", re.I)
ROW_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])|\s+(?=(?:\d{1,2}|[A-Ha-h]|[IVX]{1,4})[.)]\s+[A-Z])|\s+(?=[A-Z][A-Z ]{3,}:)")
ABBR = re.compile(r"\b(Inc|LLC|Corp|Co|St|Rd|Ave|Dr|Ln|Blvd|No|Art|Sec|Mr|Mrs|Ms|Jr|Sr|vs|etc|Esq|Rev|Hwy|Pkwy|Mt|Ft|Pl|Ct|Exp|Ste|Assoc|Bros|M\.G\.L|G\.L|c|Ch)\.")
SMALL_WORDS = {"the", "of", "for", "to", "a", "an", "and", "on", "by", "or", "in", "at", "with", "from", "as", "is"}
ADDRESS_TAIL = re.compile(r"^(?:Road|Street|Avenue|Drive|Lane|Way|Court|District|Map|Lot|Lots|Township|County|City|Town|Village|Plat|Block|Parcel|Hall),\s")
ROW_ANCHOR = re.compile(r"\b(?:Ordinance|Resolution|Article|Order|Petition|Application|Case|Docket|Request|Proposal|Bill|Local Law|Measure|Warrant Article)"
                        r"\s*(?:No\.?\s*)?#?\s*\d|\b(?:Z|ZON|ZTA|ZMAP|SP|SUP|CUP|SE|SPEX|CMPT|LEGI|PB|ZBA|BZA|CPA|LD|SD|ZC|CSUP|SPR)-?\d", re.I)
ACRONYMS = {"LLC", "LP", "LLP", "INC", "BESS", "PV", "MW", "MWH", "KW", "KWH", "AC", "DC", "ZBA", "DEP", "NOI", "RDA", "ANR", "ZTA", "ZMAP",
            "SUP", "CUP", "BZA", "CREO", "OPSB", "PA", "ORC", "MCL", "OSRD", "MBTA", "ADU", "ADUS", "HVAC", "EV", "RFP", "RFQ", "FY",
            "USA", "US", "PC", "II", "III", "IV", "VI", "VII", "VIII", "IX", "MA", "NY", "RI", "VA", "MD", "MI", "OH", "CT", "NH", "VT",
            "ME", "NJ", "SPR", "SP", "CPCN", "SMA", "SLU", "BVW", "OOC", "TBD", "ZOA", "ZON", "LEGI", "SPEX", "CMPT", "RTE", "TM", "STM",
            "ATM", "SE", "PUD", "GIS", "DPW", "PFAS", "AT&T", "T-MOBILE", "EPA", "DOER", "EFSB", "PILOT", "CMR", "MGL", "G.L."}


def agenda_segments(text):
    """The sentences and numbered items of an agenda passage, abbreviations left whole."""
    guard = ABBR.sub(lambda mt: mt.group(1) + "\u0001", text)
    return [p.replace("\u0001", ".").strip() for p in ROW_END.split(guard) if p.strip()]


def sentence_case(text):
    """"PROPOSED ZONING AMENDMENT, LLC" -> "Proposed zoning amendment, LLC": a clerk's all-capitals line in sentence case."""
    out = []
    for i, w in enumerate(text.split(" ")):
        core = re.sub(r"[^A-Za-z&.-]", "", w)
        if core.upper() not in ACRONYMS and not re.fullmatch(r"[A-Z]{1,3}\d+[A-Z]?|\d+[A-Z]{1,3}", core):
            w = w.lower()
        out.append(w)
    text = " ".join(out)
    return text[:1].upper() + text[1:]


def all_caps(text):
    letters = [c for c in text if c.isalpha()]
    return len(letters) > 12 and sum(1 for c in letters if c.isupper()) / len(letters) > 0.85


def strip_lead(text):
    """Numbering, bullets, times, labels and section headings off the front of an agenda line, as often as they repeat."""
    t = text
    for _ in range(8):
        before = t
        t = ROW_BULLET.sub("", t)
        t = ROW_NUMBER.sub("", t)
        t = ROW_LABEL.sub("", t)
        t = re.sub(r"^\([^()]{0,80}\)\s*(?=[A-Z0-9“\"])", "", t)  # a leading aside: "(requested to continue until Nov 10) A Special Permit…"
        mh = ROW_HEADING.match(t)
        if mh:
            rest = t[mh.end():]
            sep = re.match(r"\s*[:\-–—*|]+\s*", rest)
            if sep:
                t = rest[sep.end():]
            elif mh.group(0).isupper() and re.match(r"\s+[A-Z#\d“\"(]", rest):
                t = rest.lstrip()
        t = t.lstrip(" …")
        if t == before:
            break
    return t


def tidy_line(text):
    """Dashes and pipes the clerk used as separators become commas, straight quotes curly, spaces single, a final
    period or a stray next-item marker dropped."""
    t = re.sub(r"\s*[–—]+\s*", ", ", text)
    t = re.sub(r"\s*\|\s*", ", ", t)
    t = re.sub(r"(?<=\w)[-_]\s+(?=[A-Z(“\"])", ", ", t)
    t = re.sub(r"\s+-\s+", ", ", t)
    t = re.sub(r"\s*,(?:\s*,)+", ",", t)
    t = re.sub(r"\s+([,;:.])", r"\1", t)
    t = re.sub(r"\(\s+", "(", t)
    t = re.sub(r"\s+\)", ")", t)
    t = " ".join(t.split())
    t = smart_quotes(t)
    # the next item's marker ("… Zoning Amendments A.", "… (Planning Board) ii)"), caught at the end; a number that
    # closes a parenthesis of its own ("(Continued from Oct 28)") stays
    cut = re.sub(r"(?<=[a-z,;)])\s+(?:[A-Za-z]|\d{1,2}|[ivx]{1,4})[.)]$", "", t)
    if cut.count("(") <= cut.count(")"):
        t = cut
    t = t.strip(" ,;:*|-")
    if t.count("(") > t.count(")"):
        t = t[:t.rfind("(")].rstrip(" ,;:")
    if re.search(r"[a-z0-9)”]\.$", t) and not re.search(r"\b(?:St|Rd|Ave|Dr|Ln|Blvd|Mt|No|Art|Sec|Inc|Corp|LLC|Co|Jr|Sr)\.$", t):
        t = t[:-1]
    return t


def cut_boilerplate(line):
    """The line up to its first legal connector ("pursuant to", "in accordance with", "under Section", "as required
    by") or a "located at" that only cites a parcel, when enough of the line comes before it."""
    for rx in (LEGAL_CUT, PARCEL_CUT):
        mt = rx.search(line)
        if mt and mt.start() >= 25:
            line = line[:mt.start()].rstrip(" ,;:")
    return line


def trim_line(text, limit=90):
    """At most about `limit` characters: cut at a comma or semicolon in the second half of the room when there is one,
    else at a word, never inside a parenthesis or an open quote."""
    if len(text) <= limit:
        return text
    head = text[:limit + 1]
    punct = max(head.rfind(", "), head.rfind("; "))
    cut = head[:punct] if punct >= limit * 0.55 else head.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-–—(")
    if cut.count("(") > cut.count(")"):
        cut = cut[:cut.rfind("(")].rstrip(" ,;:")
    if cut.count("“") > cut.count("”"):
        cut = cut[:cut.rfind("“")].rstrip(" ,;:")
    return cut + "…"


def end_on_a_word(line):
    """A headline never ends on a function word: the trailing "to", "of", "and" go, and the line is marked as cut."""
    body = line.rstrip("…")
    cut = body
    while True:
        words = cut.rstrip(" ,;:").split(" ")
        if len(words) > 3 and re.sub(r"[^a-z]", "", words[-1].lower()) in FUNCTION_WORDS:
            cut = " ".join(words[:-1]).rstrip(" ,;:")
        else:
            break
    if cut != body:
        return cut + "…"
    return line


def clean_line(text):
    """Whether a trimmed line can stand as a headline: whole words from a capital, enough of them, no file names, no
    letterhead or table header, and a word that says what it is about."""
    body = text.rstrip("…")
    words = body.split()
    if len(body) < 12 or len(words) < 3:
        return False
    if not re.match(r"^[A-Z0-9#“\"(]", body) or re.match(r"^\d+\s*[,;§]", body):
        return False
    if body[:60].count("”") > body[:60].count("“"):
        return False  # starts inside a quotation the clerk closed ("…Ordinance No. 299.” Board discussion")
    if junk(body) or TR.junk_ratio(body) > 0.3 or BOILERPLATE.search(body):
        return False
    if re.search(r"\.pdf\b|https?://|www\.|\.docx?\b|\bpage \d+ of \d+", body, re.I):
        return False
    if JUNK_START.match(body) or JUNK_VERBS.search(body):
        return False  # minutes narrative ("She addressed water…", "The Board voted…"), not an agenda item
    if ADDRESS_TAIL.match(body):
        return False  # the tail of an address a join cut through ("Road, Request to Continue…")
    first8 = [re.sub(r"[^a-z]", "", w.lower()) for w in words[:8]]
    if len(words) >= 8 and not any(w in SMALL_WORDS for w in first8):
        return False  # table cells run together ("Ac Utilities Private utilities Current zoning…")
    caps = sum(1 for w in words if w[:1].isupper())
    if len(words) >= 8 and caps / len(words) >= 0.85 and not re.search(r"[,.;:()\d]", body):
        return False  # a table's header row, not an item
    return bool(HEAD_WORDS.search(body))


def line_score(line, anchored):
    """How much a candidate reads as the item itself: an anchor or a subject word up front helps, so does a fuller
    line; a clerk's label left in the middle ("… Purpose: To consider …") says the words start later."""
    score = 2 if anchored else 0
    kw = HEAD_WORDS.search(line)
    if kw and kw.start() < 50:
        score += 1
    if len(line) >= 40:
        score += 1
    if ROW_MIDLABEL.search(line[:80]):
        score -= 2
    return score


def shape_line(t, limit):
    """One candidate passage into a headline: lead stripped, the first sentence or two, case and marks tidied."""
    t = strip_lead(t)
    segs = agenda_segments(t)
    if not segs:
        return None
    line = segs[0]
    for s in segs[1:]:
        if len(line) >= 25 or len(line) + len(s) > limit + 20:
            break
        line += " " + s
    line = strip_lead(line)
    if all_caps(line):
        line = sentence_case(line)
    line = tidy_line(line)
    line = cut_boilerplate(line)
    if len(line) > 110:
        line = trim_line(line, limit)
    line = end_on_a_word(line)
    return line if clean_line(line) else None


def own_line(raw, limit=90):
    """The agenda's own line for an item, trimmed to about `limit` characters, numbering and boilerplate stripped, case
    as the clerk wrote it unless all capitals. None when no clean line can be made from this passage."""
    best = own_line_scored(raw, limit)
    return best[0] if best else None


def own_line_scored(raw, limit=90):
    """(line, score) for the best headline this passage gives, or None."""
    text = " ".join((raw or "").split()).strip(" …")
    if not text:
        return None
    if "…" in text:  # a passage joined from two places in the agenda: each piece on its own, the best wins
        found = [own_line_scored(piece, limit) for piece in re.split(r"\s*…\s*", text)]
        found = [f for f in found if f]
        return max(found, key=lambda f: f[1]) if found else None
    guard = ABBR.sub(lambda mt: mt.group(1) + "\u0001", text)
    sentence_cuts = [mt.end() for mt in ROW_END.finditer(guard)]
    anchors = [mt.start() for mt in ROW_ANCHOR.finditer(text)]
    labels = [mt.end() for mt in re.finditer(r"\b[A-Z][A-Za-z()/]{2,24}(?:\s[A-Z][A-Za-z()/]{2,24})?:\s+(?=[A-Z])", text)]
    seps = [mt.end() for mt in re.finditer(r"[;]\s+|\s[-–—]\s", text)]
    # a legal notice's preamble ("… at 7:00 p.m. in Room 1 at Town Hall to hear the Notice of Intent …"): the words
    # after the verb are the item
    notices = [mt.end() for mt in NOTICE_VERB.finditer(text)]
    starts = [(0, False)]
    for kw in HEAD_WORDS.finditer(text):
        near = [a for a in anchors if kw.start() - 140 <= a <= kw.start()]
        if near:
            starts.append((max(near), True))
        cuts = [c for c in sentence_cuts + labels + seps + notices if kw.start() - 140 <= c <= kw.start()]
        if cuts:
            starts.append((max(cuts), False))
    best, best_score, seen = None, None, set()
    for at, anchored in starts:
        if at in seen:
            continue
        seen.add(at)
        piece = text[at:]
        if at in notices:
            piece = piece[:1].upper() + piece[1:]
        line = shape_line(piece, limit)
        if not line:
            continue
        score = line_score(line, anchored)
        if best is None or score > best_score:
            best, best_score = line, score
    return (best, best_score) if best else None


def best_own_line(passages, limit=90):
    """The best headline across the passages we hold for an item (the write-up's quote, the item, the snippet), the
    earlier passage winning a tie."""
    best = None
    for raw in passages:
        found = own_line_scored(raw, limit) if raw else None
        if found and (best is None or found[1] > best[1]):
            best = found
    return best[0] if best else None


def hit_of(ctx, entry):
    cache = ctx.__dict__.setdefault("_hit_by_id", {h["id"]: h for h in getattr(ctx, "hits", [])})
    return cache.get(entry.get("hit") or "") or {}


def continued_to(m, entry):
    """The later day the agenda itself moves this item to (a date), or None."""
    mt = STAGE_DATE.match(str(entry.get("stage") or ""))
    if not mt or mt.group(1) != "Postponed" or not m.get("date"):
        return None
    md = date.fromisoformat(m["date"][:10])
    try:
        d = datetime.strptime(f"{mt.group(3)} {mt.group(4)} {md.year}", "%b %d %Y").date()
    except ValueError:
        return None
    if d < md:
        d = d.replace(year=md.year + 1)
    return d if d > md else None


def live_lines(ctx, m):
    """The meeting's items that say something and are not moved to a later day still ahead."""
    today = date.fromisoformat(ctx.today)
    out = []
    for t, en in real_lines(m):
        d = continued_to(m, en)
        if d and d >= today:
            continue
        out.append((t, en))
    return out


def main_line(ctx, m):
    """The item a meeting's row is about: the first that says something and is not moved to a later day, else the
    first moved one, else the first line."""
    lines = live_lines(ctx, m) or real_lines(m) or list(m["lines"].items())
    return lines[0] if lines else ("", {})


def upcoming_all(ctx):
    """Every meeting ahead with an item (cached)."""
    cache = ctx.__dict__
    if "_upcoming_all" not in cache:
        cache["_upcoming_all"] = group_meetings(ctx, upcoming_hits(ctx))
    return cache["_upcoming_all"]


def split_moved(ctx, meetings):
    """Items an agenda moves to a later day that has no agenda of its own yet are listed under that day: one virtual
    meeting per board and day holding them ("Continued from Nov 10"), with the earlier agenda as its document. Returns
    (kept, moved_only, virtual): the meetings as they are (a meeting keeps its other items), the meetings ahead whose
    every item moved (they read as "Continued to Dec 8" and belong with the recent ones), and the virtual meetings."""
    today = date.fromisoformat(ctx.today)
    posted = {(m["state"], m["town"], m["board_key"], m["date"]) for m in upcoming_all(ctx)}
    kept, moved_only, virtual = [], [], {}
    for m in meetings:
        if m.get("virtual"):
            kept.append(m)
            continue
        moved = []
        for t, en in m["lines"].items():
            d = continued_to(m, en)
            if d and d >= today and not OFF_ITEM.search(t) and (m["state"], m["town"], m["board_key"], d.isoformat()) not in posted:
                moved.append((d, t, en))
        for d, t, en in moved:
            key = (m["state"], m["town"], m["board_key"], d.isoformat())
            v = virtual.get(key)
            if v is None:
                v = virtual[key] = {**m, "id": "m-" + slugify(f"{m['town']}-{m['board']}-{d.isoformat()}"), "date": d.isoformat(),
                                    "time": "", "place": "", "lines": {}, "topics": [], "cancelled": False, "virtual": True,
                                    "from_date": m["date"], "watch": []}
            if t not in v["lines"]:
                v["lines"][t] = en
                v["topics"] += [x for x in (en.get("topics") or []) if x not in v["topics"]]
        if moved and m.get("date") and m["date"] >= ctx.today and not m.get("cancelled") and not live_lines(ctx, m):
            moved_only.append(m)
        else:
            kept.append(m)
    return kept, moved_only, sorted(virtual.values(), key=lambda v: (v["date"], v["town"]))


def virtual_all(ctx):
    """The virtual meetings for every item any agenda we hold moves to a day still ahead (cached)."""
    cache = ctx.__dict__
    if "_virtual_all" not in cache:
        _, _, cache["_virtual_all"] = split_moved(ctx, group_meetings(ctx, ctx.hits))
    return cache["_virtual_all"]


def ahead_rows(ctx, keep=lambda m: True):
    """The meetings to list as ahead: those with a live item, plus the virtual ones, soonest first."""
    kept, _, _ = split_moved(ctx, upcoming_all(ctx))
    rows = [m for m in kept if keep(m)] + [v for v in virtual_all(ctx) if keep(v)]
    return sorted(rows, key=lambda m: (m["date"], m["state"] != "MA", m["town"], m["board"]))


def row_headline(ctx, m, text, entry):
    """(headline, from the agenda?) for one item: the agenda's own line when one is clean, else the old reading."""
    b = entry.get("brief") or {}
    a = ANALYSIS.get(entry.get("hit") or "") or {}
    h = hit_of(ctx, entry)
    line = best_own_line(candidate_passages(b.get("quote"), a.get("item"), entry.get("quotes") or [], h.get("snippet")))
    if line:
        return line, True
    subject = item_subject(text, entry, m.get("date") or "") if text else meeting_board(m)
    return subject, False


def candidate_passages(quote, item, quotes, snippet):
    """The agenda passages to try for a headline, best first: the write-up's quote, unless it starts in the middle
    of the item's sentence (then the item itself leads), then the item, the other quotes and the snippet."""
    order = [quote, item]
    if quote and item:
        head = " ".join(quote.split())[:30].strip("…“\" ")
        pos = " ".join(item.split()).find(head) if head else -1
        if pos > 0 and re.search(r"[a-z,]\s*$", " ".join(item.split())[:pos]):
            order = [item, quote]
    return [x for x in order + list(quotes) + [snippet] if x]


ROW_CONT = re.compile(r"\b(?:continued|cont['’]d)\s+(?:from|hearing from)\s+(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?"
                      r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2})", re.I)


def row_label(ctx, m, text, entry):
    """The fixed words that say what the board does with the item: "Public hearing, anyone can speak", "Vote",
    "Discussion", "Continued from Nov 10", "Canceled"... "" for a subject that only comes up on the agenda."""
    if m.get("cancelled"):
        return "Canceled"
    if m.get("virtual"):
        return f"Continued from {short_day(m['from_date'])}"
    stage = str(entry.get("stage") or "")
    b = entry.get("brief") or {}
    mt = STAGE_DATE.match(stage)
    if mt:
        day = f"{mt.group(3)} {int(mt.group(4))}"
        same_day = bool(m.get("date")) and datetime.strptime(m["date"][:10], "%Y-%m-%d").strftime("%b %-d") == day
        if same_day:  # "continued to Nov 9" on the Nov 9 agenda: the hearing goes on at this meeting
            return "Continued hearing"
        return f"Continued to {day}" if mt.group(1) == "Postponed" else f"Continuance asked, to {day}"
    if stage.startswith("Postponed"):
        return "Continued, no date given"
    if stage.startswith("Asks to postpone"):
        return "Continuance asked"
    if stage.startswith("Withdrawn"):
        return "Withdrawn"
    if stage.startswith("Canceled"):
        return "Canceled"
    if stage == "Filing" or m.get("source") == "massdep_wetlands":
        return "Filed with the state"
    if stage == "Signing":
        return "Decision signing"
    p = item_parts(text, entry, m.get("date") or "")
    hearing = stage.startswith("Hearing") or bool(p and p["kind"] in ("hearing", "continues"))
    if p and p["kind"] == "continues":
        day = p["day"]
        if not day:
            cm = ROW_CONT.search(" ".join([b.get("quote") or "", *(entry.get("quotes") or [])]))
            day = cm.group(1).replace(".", "") if cm else ""
        return f"Continued from {day}" if day else "Continued hearing"
    if hearing:
        return "Public hearing" if b.get("can_speak") is False else "Public hearing, anyone can speak"
    comment = ", public comment" if b.get("can_speak") is True else ""
    if stage.startswith("Possible vote"):
        return "Possible vote" + comment
    if stage in ("Vote", "Final vote", "Decided", "Warrant") or m.get("board_key") == "town_meeting" or (p and p["kind"] in ("vote", "decide")):
        return "Vote" + comment
    if entry.get("kind") == "mention" and (not p or p["kind"] == "mention") and not stage:
        return ""
    return "Discussion" + comment


def row_facts(ctx, m, text, entry, show_town=True, show_state=True):
    """The facts of the meeting as a list for one comma line: town, board, day, time, place, how many more items."""
    facts = []
    if show_town:
        name = shown_town(m)
        link = f'<a href="{town_path(m["state"], m["town"])}">{e(name)}</a>' if f"{m['state']}:{m['town']}" in ctx.town_by_id else e(name)
        facts.append(link + (e(f", {m['state']}") if show_state and m["state"] != "MA" else ""))
    facts.append(e(meeting_board(m)))
    ahead = bool(m.get("date")) and m["date"] >= ctx.today
    if m.get("date"):
        facts.append(e(day_label(m["date"], ctx)))
        if m.get("time"):
            facts.append(e(m["time"]))
        elif ahead and m.get("source") != "massdep_wetlands":
            facts.append("time not yet posted")
    else:
        facts.append("date not on the warrant" if m.get("board_key") == "town_meeting" else "date not posted")
    place = row_place(m)
    if place:
        facts.append(e(place))
    others = [t for t in m["lines"] if t != text and not OFF_ITEM.search(t)]
    if others:
        facts.append(plural(len(others), "more item"))
    return facts


def row_html(ctx, m, show_town=True, show_state=True, rank=None, attrs=""):
    """One meeting as a row: the headline (a link to the meeting's page while it is ahead), the meta line, the link."""
    text, entry = main_line(ctx, m)
    head, own = row_headline(ctx, m, text, entry)
    ahead = bool(m.get("date")) and m["date"] >= ctx.today
    quoted = " data-slop-ignore" if own else ""  # the clerk's words, not ours: the copy lint leaves them alone
    head_html = f'<a href="/m/{m["id"][2:]}"{quoted}>{e(head)}</a>' if ahead else f"<b{quoted}>{e(head)}</b>"
    label = row_label(ctx, m, text, entry)
    facts = row_facts(ctx, m, text, entry, show_town, show_state)
    meta = (e(label) + ". " if label else "") + ", ".join(facts) + "."
    link = doc_link_html(ctx, m, short=True, page=item_page(ctx, m, entry))
    proof = proof_text(ctx, m, short=True)
    if proof:
        link = (link + " " if link else "") + f'<span class="proof">{e(proof)}.</span>'
    county = county_key(ctx, m["state"], m["town"])
    subjects = sorted({t for v in m["lines"].values() for t in (v.get("topics") or [])})
    num = f'<span class="row-rank">{rank}</span> ' if rank else ""
    return (f'<li class="row{" canceled" if m.get("cancelled") else ""}" id="{m["id"]}"{" " + attrs if attrs else ""} data-county="{e(county)}" data-state="{e(m["state"])}" '
            f'data-town="{e(m["town"])}" data-topics="{e(" ".join(subjects))}" data-date="{e(m.get("date") or "")}">'
            f'<p class="row-head">{num}{head_html}</p><p class="row-meta">{meta}{" " + link if link else ""}</p></li>')


def rows_html(ctx, meetings, show_town=True, show_state=True, empty=""):
    if not meetings:
        return f"<p>{e(empty)}</p>" if empty else ""
    return f'<ol class="rows">{"".join(row_html(ctx, m, show_town, show_state) for m in meetings)}</ol>'


def rows_by_day(ctx, meetings, show_town=True, show_state=True, level=3, empty=""):
    """Rows under a heading per day, the day's count in the heading; within a day in time order, no time last."""
    if not meetings:
        return f"<p>{e(empty)}</p>" if empty else ""
    groups = []
    for m in sorted(meetings, key=lambda m: (m.get("date") or "9999", time_key(m), m["town"])):
        key = m.get("date") or ""
        if groups and groups[-1][0] == key:
            groups[-1][1].append(m)
        else:
            groups.append((key, [m]))
    out = []
    for key, ms in groups:
        if key:
            label = f'<time datetime="{key}">{e(day_label(key, ctx))}</time>'
        else:
            label = "Date not on the warrant"
        n = f'<span class="count" data-day-count>{plural(len(ms), "meeting")}</span>'
        today = " today" if key == ctx.today else ""
        out.append(f'<section class="day-group{today}"{f" id=\"d-{key}\"" if key else ""}><h{level} class="day">{label}, {n}</h{level}>'
                   f'{rows_html(ctx, ms, show_town, show_state)}</section>')
    return "".join(out)


def item_excerpt(ctx, m, text, entry, limit=420):
    """The agenda's words behind an item, for the meeting page: the brief's quote, else the item's sentences."""
    b = entry.get("brief") or {}
    if b.get("quote"):
        return b["quote"]
    a = ANALYSIS.get(entry.get("hit") or "") or {}
    url = entry.get("url") or (hit_of(ctx, entry).get("source_url") or "")
    for q in entry.get("quotes") or []:
        full = whole_sentence(q, url, limit)
        if full and not junk_quote(full):
            return full
    item = " ".join((a.get("item") or "").split()).strip(" …")
    if item:
        segs = agenda_segments(strip_lead(item))
        out = ""
        for s in segs:
            if out and len(out) + len(s) > limit:
                break
            out = (out + " " + s).strip()
        if out and not junk_quote(out):
            return out if len(out) <= limit else out[:limit].rsplit(" ", 1)[0] + "…"
    snippet = " ".join((hit_of(ctx, entry).get("snippet") or "").split())
    return clean_quote(snippet, limit) if snippet else ""


def plain_say(say):
    """A sentence for a summary: the agenda quote left out (it is one click away)."""
    return re.sub(r":\s*“.*”$", ".", say)


def best_meeting(meetings):
    return min(meetings, key=lambda m: (min((v["rank"] for v in m["lines"].values()), default=99), m["date"]))


def near_ids(ctx, t):
    tid = t["id"]
    listed = ctx.neighbors.get(tid)
    if listed:
        return listed, True
    m = ctx.maps.get(map_group(t["state"]))
    return ([o for o, _ in m.nearby(ctx, tid)] if m and m.ok else []), False


def next_door_html(ctx, t):
    """"Next door: Plympton has solar on its agenda for Tue Nov 17. Nothing is coming up in Kingston, Plymouth or
    Wareham. We can’t read Middleborough’s agendas yet." One short paragraph of links."""
    ids, listed = near_ids(ctx, t)
    has, quiet, cant = [], [], []
    inside = set(t.get("covers_counties") or [t.get("county")]) if place_kind(t) == "county" else set()
    for other in ids:
        o = ctx.town_by_id.get(other)
        if not o:
            continue
        if inside and place_kind(o) != "county" and (o.get("county") or "") in inside:
            continue  # a county's page lists the places inside it on its own; next door is what touches it
        st = f", {o['state']}" if o["state"] != t["state"] else ""
        shown = o["town"] if place_paren(o) else place_name(o)  # two Harrison Townships keep their counties
        link = f'<a href="{town_path(o["state"], o["town"])}">{e(shown)}{e(st)}</a>'
        if o["state"] in KIND_STATES and the_place(o) != place_name(o):
            link = "the " + link
        ups = upcoming_meetings(ctx, other)
        if ups:
            first = min(ups, key=lambda m: m["date"])
            tops = ordered_topics({tp for en in first["lines"].values() for tp in (en.get("topics") or [])})
            about = join_and([topic_label(k, o["state"]).lower() for k in tops[:2]])
            has.append(f"{link} has {e(about) if about else 'one of our subjects'} on its agenda for {e(day_label(first['date'], ctx))}")
        elif o["monitored"]:
            quiet.append(link)
        else:
            cant.append(link)
    if not (has or quiet or cant):
        return ""
    sents = []
    if has:
        sents.append(join_and(has) + ".")
    if quiet:
        sents.append(("Nothing is coming up in " + join_and(quiet) + ".") if not has else ("Nothing in " + join_and(quiet) + "."))
    if cant:
        sents.append(f"We can’t read {join_and(cant)}’s agendas yet" + (" (<a href=\"/how-it-works#gaps\">why</a>)." if len(cant) == 1 else " (<a href=\"/how-it-works#gaps\">why</a>)."))
    return (f'<section class="next-door" aria-labelledby="next-door-title"><h2 id="next-door-title">{"Next door" if listed else "Nearby"}</h2>'
            f'<p>{" ".join(sents)}</p></section>')


def about_agendas_html(ctx, t):
    """One sentence on where the town's agendas come from, behind "About <town>'s agendas"."""
    town = the_place(t)
    boards = []
    for listing in t.get("listings") or []:
        name = board_label({"board": listing.get("board"), "board_key": listing.get("board_key"), "state": t["state"], "town": t["town"]})
        name = first_up(name)
        if name and name not in boards and name != t["town"]:  # a regional body's one board is itself
            boards.append(name)
    health = (ctx.health or {}).get(t["id"]) or {}
    last = et_when(health["last_success"]) if health.get("last_success") else ""
    ri = "ri_sos" in (t.get("platforms") or [])
    where = "the Rhode Island Secretary of State’s open meetings website" if ri else "its website"
    what = f"{e(town)}’s {e(join_and(boards))} agendas" if boards else f"{e(town)}’s agendas"
    sentence = f"We read {what} from {where}" + (f", most recently {e(last)}." if last else " every morning.")
    website = (f' <a href="{e(t["website"])}" rel="nofollow noopener" target="_blank">{e(first_up(town))}’s website</a>.'
               if t.get("website") else "")
    return f"""<details class="disclose"><summary>About {e(town)}’s agendas</summary>
<p>{sentence}{website} <a href="/how-it-works#gaps">Towns we can’t check yet</a>.</p></details>"""


def cant_check_html(ctx, t, up_m, past_m=(), after_lead=""):
    """A town we can't read: the plain answer, the towns next door, one button, then the request. A Michigan or Ohio
    township whose zoning changes reach us through its county says so instead, and lists those county items."""
    tid, town, state = t["id"], t["town"], t["state"]
    kinded = state in KIND_STATES
    name, the, The = (place_name(t), the_place(t), the_place(t, cap=True)) if kinded else (town, town, town)
    noun = place_noun(t)
    reason = reason_text(t.get("reason_code"), the if kinded else town)
    phone = clerk_phone(t)
    host = re.sub(r"^https?://(www\.)?", "", (t.get("website") or "")).rstrip("/")
    site = (f' or check <a href="{e(t["website"])}" rel="nofollow noopener" target="_blank">{e(host)}</a>' if host else "")
    if kinded:
        call = f"Call {e(clerk_phrase(t))}" + (f" at {e(phone)}" if phone else "")
    else:
        call = for_town(f"Call the {e(town)} Town Clerk", state, town) + (f" at {e(phone)}" if phone else "")
    ids, _ = near_ids(ctx, t)
    n_near = len([x for x in ids if x in ctx.town_by_id])
    via = t.get("coverage") == "via_county" and t.get("coverage_county_body")
    if via:
        lead = via_county_lead(ctx, t)
        listing = ""
        if up_m:
            listing = f'<h2 class="sub-title">At the county</h2>{meeting_list(ctx, up_m, show_town=False, shown=3, more="More at the county")}'
        past = [m for m in (past_m or []) if county_meeting(m)][:5]
        if past:
            listing += (f'<details class="disclose"><summary>Earlier at the county</summary>'
                        f'{meeting_list(ctx, past, show_town=False, shown=5, details=False)}</details>')
    else:
        lead = f"We can’t read {e(the)}’s agendas yet. {e(first_up(for_town(reason, state, town)))}."
        body_name = t.get("coverage_county_body")
        if kinded and place_kind(t) == "township":
            lead += (f" {e(body_name)} would be the other way in, but we can’t read its agendas either." if body_name
                     else " No county planning commission we can read covers it.")
        lead += f" {call}{site}."
        listing = f'<h2 class="sub-title">Filed with the state</h2>{meeting_list(ctx, up_m, show_town=False, shown=3, more="More coming up")}' if up_m else ""
    near_word = f"the {plural(n_near, 'place')} next to" if kinded else f"the {n_near} towns next to"
    ask = (f"We’ll ask the {noun} to let us read its agendas." if kinded
           else for_town("We’ll ask the town hall to let us read its agendas.", state, town))
    return f"""<section class="cant{' via-county' if via else ''}" aria-labelledby="town-title">
  {lead if via else f'<p class="lead cant-lead">{lead}</p>'}{after_lead}
  {listing if via else ''}{next_door_html(ctx, t)}
  <p class="actions"><a class="btn" href="{e(alerts_url(tid))}">Follow {near_word} {e(the)}</a></p>
  <div class="request" data-request-town="{e(tid)}" data-town-name="{e(town)}, {state}">
    <p>Want {e(name)}{'’s own agendas' if via else ''} added? {ask}</p>
    <label class="field">Email, if you want to hear when {e(name)} is added<input type="email" name="request_email" autocomplete="email" spellcheck="false"></label>
    <button type="button" class="btn quiet">Ask us to add {e(name)}</button>
    <p class="form-status" role="status" aria-live="polite"></p>
  </div>
  {'' if via else listing}
</section>"""


def via_county_lead(ctx, t):
    """A township we don't read, whose zoning changes reach us through the county: what we see, by what law, and what
    we won't. The row's coverage_note is the crawler's own sentence; the rest is fixed."""
    state, body = t["state"], t["coverage_county_body"]
    The = the_place(t, cap=True)
    note = (t.get("coverage_note") or "").rstrip(".")
    law = ("Michigan law (MCL 125.3307) sends every township zoning text and map amendment to the county planning commission "
           "for review" if state == "MI" else
           "Ohio law (ORC 519.12) sends a township’s zoning text and map amendments to the county or regional planning "
           "commission for a recommendation")
    reason = reason_text(t.get("reason_code"), The)
    body_row = county_body_row(ctx, t)
    body_link = (f'<a href="{town_path(body_row["state"], body_row["town"])}">{e(body_name_of(body_row))}</a>'
                 if body_row else e(body))
    first = f"We don’t read {e(The)}’s own agendas: {e(lower_first(for_town(reason, state, t['town'])))}."
    second = (f"Zoning changes still reach us through the {body_link}. {e(law)}, so those appear on its agendas. "
              f"We won’t see special land uses, site plans, conditional uses, moratorium votes taken by the {e(place_noun(t))} "
              f"board itself, or anything else the county body doesn’t review.")
    third = ""
    if body_row:
        ups = [m for m in upcoming_meetings(ctx, body_row["id"]) if not m.get("cancelled")]
        if ups:
            subject, _, _, _ = meeting_row(ctx, ups[0], show_town=False)
            third = (f" Its next meeting on these subjects is on {e(day_label(ups[0]['date'], ctx))}, "
                     f"about {e(lower_first(subject))}.")
        elif body_row.get("monitored"):
            third = " Nothing is coming up there on these subjects."
    return f'<p class="lead cant-lead">{first}</p><p class="lead cant-lead">{second}{third}</p>'


def body_name_of(row):
    """The body a county row stands for: its county_body when named, else the row's name."""
    return row.get("county_body") or row["town"]


def county_body_row(ctx, t):
    """The county row (or regional body row) whose agendas carry a township's zoning changes."""
    body = t.get("coverage_county_body") or ""
    for r in ctx.towns:
        if r["state"] != t["state"] or place_kind(r) != "county":
            continue
        if r["town"] == body or r.get("county_body") == body:
            return r
    c = county_row(ctx, t)
    if c and body.startswith(c["town"]):
        return c
    return {}


def county_line_html(ctx, t):
    """One short paragraph linking a town, city or township up to its county: who decides zoning, and what the county
    has coming up on these subjects. Only for the states whose rows carry counties as places of their own."""
    if t.get("state") not in KIND_STATES or place_kind(t) == "county":
        return ""
    c = county_row(ctx, t)
    if not c:
        return ""
    st, kind = t["state"], place_kind(t)
    The, county = the_place(t, cap=True), c["town"]
    link = f'<a href="{town_path(c["state"], c["town"])}">{e(county)}</a>'
    if st == "VA":
        first = f"{e(The)} is in {link}, which decides zoning outside the {kind}."
    elif st == "MD" and t.get("zoning_power") == "county":
        board = "Prince George’s Planning Board" if "Prince George" in county else "Montgomery Planning Board"
        first = (f"{e(The)} is in {link}. The County Council, sitting as the District Council, and the {e(board)} decide "
                 f"zoning for the {kind}; the {kind}’s own council doesn’t.")
    elif st == "MD":
        first = f"{e(The)} is in {link}."
    elif st == "MI" and kind == "township":
        first = f"{e(The)} is in {link}; the county planning commission reviews its zoning changes before the Township Board adopts them."
    elif st == "OH" and kind == "township":
        body = t.get("coverage_county_body") or "the county planning commission"
        first = f"{e(The)} is in {link}; the {e(body)} reviews its zoning changes before the trustees vote."
    else:
        first = f"{e(The)} is in {link}."
    body = county_body_row(ctx, t) or c  # an Ohio regional planning commission, else the county itself
    Body = the_place(body, cap=True)
    ups = [m for m in upcoming_meetings(ctx, body["id"]) if not m.get("cancelled")]
    if ups:
        m = ups[0]
        subject, _, _, _ = meeting_row(ctx, m, show_town=False)
        second = f"{e(Body)}’s next meeting on these subjects is the {e(meeting_board(m))} on {e(day_label(m['date'], ctx))}, about {e(lower_first(subject))}."
    elif body.get("monitored"):
        second = f"Nothing is coming up at {e(the_place(body))} on these subjects."
    else:
        second = f"We can’t read {e(the_place(body))}’s agendas yet."
    return f'<p class="county-line">{first} {second}</p>'


def place_status(ctx, r):
    """A place's read status in a county's list, as words: meetings coming up, read every morning, zoning changes via
    the county, or not read yet with the short reason."""
    n_up = len([m for m in upcoming_meetings(ctx, r["id"]) if not m.get("cancelled")])
    if n_up:
        return f"{plural(n_up, 'meeting')} coming up"
    if r.get("state") == "MD" and r.get("zoning_power") == "county":
        return "read every morning; the county decides its zoning" if r.get("monitored") else "the county decides its zoning"
    if r.get("monitored"):
        return "read every morning"
    if r.get("coverage") == "via_county":
        return "zoning changes reach us through the county; we don’t read its own agendas"
    why = REASON_SHORT.get(r.get("reason_code") or "")
    return f"not read yet ({why})" if why else "no agendas we can read yet"


def county_places_html(ctx, t):
    """On a county's page: the towns, cities and townships inside it, each with its read status."""
    if place_kind(t) != "county":
        return ""
    covered = set(t.get("covers_counties") or [t.get("county")])
    rows = [r for r in ctx.towns if r["state"] == t["state"] and r["id"] != t["id"] and place_kind(r) != "county"
            and (r.get("county") or "") in covered]
    if not rows:
        return ""
    rows.sort(key=lambda r: (place_kind(r) == "township", place_name(r)))
    def link(r, tail=""):
        name = e(place_name(r)) + (f" ({e(r['county'])} County)" if len(covered) > 1 else "")
        return f'<a href="{town_path(r["state"], r["town"])}">{name}</a>{tail}'
    up, read, via, none = [], [], [], []
    for r in rows:
        n_up = len([m for m in upcoming_meetings(ctx, r["id"]) if not m.get("cancelled")])
        county_zoned = r.get("state") == "MD" and r.get("zoning_power") == "county"
        if n_up:
            up.append(link(r, f" ({plural(n_up, 'meeting')})"))
        elif r.get("monitored"):
            read.append(link(r, " (the county decides its zoning)" if county_zoned else ""))
        elif r.get("coverage") == "via_county":
            via.append(link(r))
        else:
            why = REASON_SHORT.get(r.get("reason_code") or "")
            none.append(link(r, f" ({e(why)})" if why else ""))
    paras = []
    if up:
        paras.append(f"{join_and(up)} {'has' if len(up) == 1 else 'have'} meetings coming up on these subjects.")
    if read:
        paras.append(f"We read {join_and(read)} every morning.")
    if via:
        paras.append(f"Zoning changes from {join_and(via)} reach us through the county; we don’t read "
                     f"{'its' if len(via) == 1 else 'their'} own agendas.")
    if none:
        paras.append(f"We can’t read {join_and(none)} yet.")
    what = "The townships it covers" if t.get("covers_counties") else f"The places inside {e(t['town'])}"
    body = "".join(f"<p>{p}</p>" for p in paras)
    return f'<section class="county-places" aria-labelledby="places-title"><h2 id="places-title">{what}</h2>{body}</section>'


def county_reviews_html(ctx, t):
    """On a county planning body's page (Michigan, Ohio): the township items it reviewed, each linked to its township."""
    if place_kind(t) != "county" or t["state"] not in ("MI", "OH"):
        return ""
    covered = set(t.get("covers_counties") or [t.get("county")])
    hits = [h for h in ctx.hits if h["state"] == t["state"] and h["town"] != t["town"] and COUNTY_BODY.search(h.get("board") or "")
            and (place(h["state"], h["town"]).get("county") or "") in covered]
    if not hits:
        return ""
    meetings = sorted(group_meetings(ctx, hits), key=lambda m: (m["date"] < ctx.today, m["date"] if m["date"] >= ctx.today else "", m["date"]), reverse=False)
    ahead = sorted([m for m in meetings if m["date"] >= ctx.today], key=lambda m: m["date"])
    past = sorted([m for m in meetings if m["date"] < ctx.today], key=lambda m: m["date"], reverse=True)
    items = []
    for m in (ahead + past)[:15]:
        r = place(m["state"], m["town"])
        subject, _, _, _ = meeting_row(ctx, m, show_town=False)
        where = (f'<a href="/m/{m["id"][2:]}">{e(subject)}</a>' if m["date"] >= ctx.today else e(subject))
        items.append(f'<li><time datetime="{m["date"]}">{e(day_label(m["date"], ctx))}</time>: '
                     f'<a href="{town_path(m["state"], m["town"])}">{e(place_name(r) if r else m["town"])}</a>, {where}</li>')
    return (f'<section class="county-reviews" aria-labelledby="reviews-title"><h2 id="reviews-title">Township items reviewed here</h2>'
            f'<ul class="plain place-list">{"".join(items)}</ul></section>')


STAGE_DATE = re.compile(r"^(Postponed|Asks to postpone) to (Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{1,2})$")
LONG_DATE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})(?:,\s*(\d{4}))?\b")


def continued_ahead(ctx, meetings, up_m):
    """What earlier agendas say is coming on a day that has no agenda yet: hearings moved to a later day,
    and Town Meeting votes a write-up names with a date. [(day, meeting, item text, note)], soonest first.
    Once that day's agenda is posted the item shows under it and this list drops it."""
    today = date.fromisoformat(ctx.today)
    posted = {(m["board_key"], m["date"]) for m in up_m}
    out, seen = [], set()

    def add(board_key, d, m, text, note):
        key = (board_key, d, quote_key(text)[:40])
        if d < today or (board_key, d.isoformat()) in posted or key in seen:
            return
        seen.add(key)
        out.append((d, m, text, note))

    for m in meetings:
        if not m.get("date"):
            continue
        md = date.fromisoformat(m["date"])
        when = day_label(m["date"], ctx)
        for text, entry in m["lines"].items():
            mt = STAGE_DATE.match(str(entry.get("stage") or ""))
            if mt:
                try:
                    d = datetime.strptime(f"{mt.group(3)} {mt.group(4)} {md.year}", "%b %d %Y").date()
                except ValueError:
                    continue
                if d < md:
                    d = d.replace(year=md.year + 1)
                if mt.group(1) == "Asks to postpone":
                    note = (f"asked to move on {when}" if m["date"] < ctx.today
                            else f"if the board agrees at its {when} meeting")
                else:
                    note = f"moved from {when}"
                add(m["board_key"], d, m, text, note)
            # a write-up that names the Town Meeting day an article goes to
            b = entry.get("brief") or {}
            for sentence in re.split(r"(?<=[.;])\s+", b.get("next") or ""):
                if not re.search(r"town meeting", sentence, re.I):
                    continue
                ld = LONG_DATE.search(sentence)
                if not ld:
                    continue
                # the Town Meeting's own day, not a moratorium's end date in the same sentence ("until October 16, 2027")
                before = sentence[max(0, ld.start() - 14):ld.start()]
                if re.search(r"\b(?:until|through|thru|to|ending|expir\w*|before)\s*$", before, re.I):
                    continue
                if not re.search(r"town meeting", sentence[max(0, ld.start() - 80):ld.end() + 80], re.I):
                    continue
                try:
                    d = datetime.strptime(f"{ld.group(1)} {ld.group(2)} {ld.group(3) or md.year}", "%B %d %Y").date()
                except ValueError:
                    continue
                if not ld.group(3) and d < md:
                    d = d.replace(year=md.year + 1)
                if d > md + timedelta(days=120):
                    continue
                add("town_meeting", d, m, text, f"named on the {when} {meeting_board(m)} agenda; the warrant isn’t posted yet")
    return sorted(out, key=lambda x: x[0])


def continued_status(note):
    """The short status beside an "Also ahead" box: "moved from Tue Oct 13" -> "Moved from Oct 13"."""
    if note.startswith("named on"):
        return "Warrant not posted yet"
    if note.startswith(("asked to move", "if the board agrees")):
        return "Asked to move here"
    m = re.match(r"moved from \w{3} (\w{3} \d{1,2})", note)
    return f"Moved from {m.group(1)}" if m else first_up(note)


def continued_html(ctx, rows):
    if not rows:
        return ""
    items = []
    for d, m, text, note in rows:
        board = "Town Meeting" if note.startswith("named on") else meeting_board(m)
        entry = m["lines"].get(text) or {}
        subject = item_subject(text, entry, m.get("date") or "")
        p = item_parts(STATUS_PREFIX.sub("", headline(plain_say(text))), {**entry, "stage": "Hearing" if re.search(r"\bhearing\b", text, re.I) else ""}, "")
        hearing = bool(re.search(r"\bhearing\b", text, re.I)) or str(entry.get("stage") or "").startswith("Hearing")
        say = []
        if hearing and board != "Town Meeting":
            say.append("It’s a public hearing, so anyone can go and speak.")
        say.append(f"The town hasn’t posted that agenda yet, so there’s no time; the date comes from the {short_day(m['date'])} agenda.")
        why = continued_status(note)
        if why.startswith("Moved from") and re.search(r"\bcontinued\b", text, re.I) and "applicant" not in text.lower():
            say.append(why.replace("Moved from", "The hearing continues from") + ".")
        elif why.startswith("Moved from"):
            say.append(why.replace("Moved from", "It moved from") + (" because the applicant asked." if "applicant" in text.lower() else "."))
        elif why == "Asked to move here":
            say.append("The applicant asked for this date; the board decides.")
        elif why == "Warrant not posted yet":
            say[0] = f"The town hasn’t posted the warrant yet; the date comes from the {short_day(m['date'])} agenda."
        link = (f'<a class="item-link" href="{e(m["docs"][0]["url"])}" rel="nofollow noopener" target="_blank">Read the {e(short_day(m["date"]))} agenda that set the date'
                f'{" (PDF)" if m["docs"][0]["pdf"] else ""}<span class="sr-only">: {e(m["town"])} {e(board)}</span></a>') if m.get("docs") else ""
        items.append(f'<li class="meeting" id="ahead-{m["id"]}-{d.isoformat()}" data-state="{e(m["state"])}" data-town="{e(m["town"])}">'
                     f'<p class="meet-subject">{e(subject)}</p>'
                     f'<p class="meet-who" data-slop-ignore>{e(board)}, <time datetime="{d.isoformat()}">{e(day_label(d.isoformat(), ctx))}</time></p>'
                     f'<p class="meet-say">{e(" ".join(say))}</p>'
                     + (f'<p class="meet-link">{link}</p>' if link else "") + '</li>')
    return f"""<section class="continued" aria-labelledby="continued-title">
<h2 id="continued-title">Coming up</h2>
<ol class="meetings continued-list">{"".join(items)}</ol>
</section>"""


def news_html(ctx, t):
    """"In the news": up to three regional headlines from the last 45 days naming the town and a siting subject
    (crawler/watch351/sources/news.py), each linking to the newsroom's story."""
    if "_news" not in ctx.__dict__:
        ctx._news = (load("news/matches.json", {}) or {}).get("towns", {})
    since = (datetime.strptime(ctx.today, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
    arts, seen = [], set()
    for a in ctx._news.get(t["id"], []):
        if (a.get("published") or "")[:10] >= since and a["title"] not in seen:
            seen.add(a["title"])
            arts.append(a)
    if not arts:
        return ""
    items = "".join(f'<li><a href="{e(a["link"])}" rel="nofollow noopener" target="_blank">{e(a["title"])}</a> '
                    f'<span class="news-src">{e(a["source"])}, {e(short_day(a["published"]))}</span></li>' for a in arts[:3])
    return f'<section class="in-news" aria-labelledby="news-title"><h2 id="news-title">In the news</h2><ul class="news-list">{items}</ul></section>'


def town_lead_text(ctx, t, up_m, past_m=None):
    """What's coming up in the town, in at most three short sentences: "Carver has two meetings coming up, on solar
    and battery storage. The first is the Conservation Commission on Wed Nov 4." or what moved and the next agenda."""
    town, Town = the_place(t), the_place(t, cap=True)
    live = [m for m in up_m if not m.get("cancelled")]
    if live:
        topics = Counter(tp for m in live for en in m["lines"].values() for tp in ordered_topics(en.get("topics") or [])[:1])
        about = join_and([topic_label(k, t["state"]).lower() for k, _ in topics.most_common(2)])
        first = live[0]
        subject, _, _, _ = meeting_row(ctx, first, show_town=False)
        subj = lower_first(subject)
        at = "at the " if county_meeting(first) else "the "
        if len(live) == 1:
            return (f"One meeting is coming up in {town}: {at}{meeting_board(first)} on {day_label(first['date'], ctx)}, "
                    f"about {subj}.")
        return (f"{Town} has {NUM_WORDS.get(len(live), str(len(live)))} meetings coming up"
                + (f", on {about}" if about else "") + f". The first is {at}{meeting_board(first)} on "
                f"{day_label(first['date'], ctx)}, about {subj}.")
    moved = continued_ahead(ctx, (past_m or [])[:12], up_m)
    out = [f"Nothing is on {town}’s agendas right now about solar, batteries, data centers, zoning or housing."]
    if moved:
        # the lead agrees with the rows under it: the hearings, their boards and days, and the right to speak
        parts, hearings = [], 0
        for d, m, text, note in moved[:3]:
            subject = item_subject(text, m["lines"].get(text) or {}, m.get("date") or "")
            if re.search(r"\bhearing\b", text, re.I):
                hearings += 1
            parts.append(f"the {meeting_board(m)} on {day_label(d.isoformat(), ctx)} about {lower_first(subject)}")
        n = NUM_WORDS.get(len(moved), str(len(moved)))
        if hearings == len(moved):
            out = [f"{n.capitalize()} public hearing{'s are' if len(moved) > 1 else ' is'} coming up in {town}: " + join_and(parts) + ". Anyone can go and speak."]
        else:
            out = [f"{n.capitalize()} meeting{'s are' if len(moved) > 1 else ' is'} coming up in {town}: " + join_and(parts) + "."]
    elif past_m:
        last = next((m for m in past_m if real_lines(m)), None)
        n_items = sum(len(real_lines(m)) for m in past_m)
        since = past_m[-1]["date"]
        since_word = datetime.strptime(since[:10], "%Y-%m-%d").strftime("%B") if since else ""
        out.append(f"We check again every morning. {Town} has had {plural(n_items, 'item')} on these subjects"
                   + (f" since {since_word}" if since_word else "") + ".")
        if last:
            text, _ = real_lines(last)[0]
            subject = item_subject(text, last["lines"].get(text) or {}, last.get("date") or "")
            out.append(f"The last was {'at the ' if county_meeting(last) else 'the '}{meeting_board(last)} on {day_label(last['date'], ctx)}, about {lower_first(subject)}.")
    return " ".join(out)


def next_agenda_html(ctx, t, up_m):
    """"The Select Board meets Thu Oct 29; its agenda has nothing on these subjects. Read the Oct 29 agenda (PDF)."
    A line only when the agenda is posted and we can link it; never a date without its document."""
    if up_m:
        return ""
    ahead = []
    for d in ctx.docs_by_town.get(t["id"], []):
        day = (d.get("meeting_date") or ctx.doc_dates.get(d.get("url")) or "")[:10]
        if day >= ctx.today and d.get("url"):
            ahead.append((day, board_label(d), d["url"], d))
    if not ahead:
        return ""
    day, board, url, d = sorted(ahead)[0]
    pdf = " (PDF)" if (d.get("text_source") in ("pdf", "ocr") or url.lower().split("?")[0].endswith(".pdf")) else ""
    return (f'<p class="small next-agenda">The {e(board)} meets {e(day_label(day, ctx))}; its agenda has nothing on these subjects. '
            f'<a href="{e(url)}" rel="nofollow noopener" target="_blank">Read the {e(short_day(day))} agenda{pdf}</a>.</p>')


NUM_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def town_summary(ctx, t, up_m, past_m=None):
    """The town page's opening: the lead, then when we last read the town's agendas, small."""
    lead = town_lead_text(ctx, t, up_m, past_m)
    health = (ctx.health or {}).get(t["id"]) or {}
    when = et_when(health["last_success"]) if health.get("last_success") else ""
    checked = f'<p class="checked small">Read {e(when)}.</p>' if when else ""
    return f'<p class="lead">{e(lead)}</p>{checked}'


def source_line(ctx, t, meetings=()):
    """"Source: carverma.gov, read Nov 6, 7:31 am": where the agendas come from and when they were last read."""
    host = re.sub(r"^https?://(?:www\.)?", "", (t.get("website") or "")).split("/")[0]
    if "ri_sos" in (t.get("platforms") or []):
        host = "sos.ri.gov"
    if not host:
        for m in meetings:
            url = m["docs"][0]["url"] if m.get("docs") else ""
            if "//" in url:
                host = re.sub(r"^www\.", "", url.split("/")[2])
                break
    health = (ctx.health or {}).get(t["id"]) or {}
    when = et_when(health["last_success"]) if health.get("last_success") else ""
    parts = [x for x in (host, f"read {when}" if when else "") if x]
    return f'<p class="source">Source: {e(", ".join(parts))}.</p>' if parts else ""


def next_door_line(ctx, t):
    """"Next door: Plympton, Wareham, Middleborough" as links to the places on the site that touch this one."""
    ids, _ = near_ids(ctx, t)
    inside = set(t.get("covers_counties") or [t.get("county")]) if place_kind(t) == "county" else set()
    links = []
    for other in ids:
        o = ctx.town_by_id.get(other)
        if not o:
            continue
        if inside and place_kind(o) != "county" and (o.get("county") or "") in inside:
            continue  # a county's page lists the places inside it on its own line
        shown = o["town"] if place_paren(o) else place_name(o)
        st = f", {o['state']}" if o["state"] != t["state"] else ""
        links.append(f'<a href="{town_path(o["state"], o["town"])}">{e(shown)}{e(st)}</a>')
    return f'<p class="next-door">Next door: {", ".join(links)}.</p>' if links else ""


def county_places_line(ctx, t):
    """On a county's page: the places inside it, as links, the unread ones marked."""
    if place_kind(t) != "county":
        return ""
    covered = set(t.get("covers_counties") or [t.get("county")])
    rows = [r for r in ctx.towns if r["state"] == t["state"] and r["id"] != t["id"] and place_kind(r) != "county"
            and (r.get("county") or "") in covered]
    if not rows:
        return ""
    rows.sort(key=lambda r: (place_kind(r) == "township", place_name(r)))
    links = [f'<a href="{town_path(r["state"], r["town"])}">{e(place_name(r))}</a>' + ("" if r["monitored"] or r.get("coverage") == "via_county" else " (not read yet)")
             for r in rows]
    return f'<p class="in-county">In this county: {", ".join(links)}.</p>'


def request_form_html(t):
    """Label, input, button: ask for a place we can't read to be added (app.js, setupRequestButtons)."""
    name = place_name(t) if t["state"] in KIND_STATES else t["town"]
    return f"""<div class="request" data-request-town="{e(t["id"])}" data-town-name="{e(t["town"])}, {t["state"]}">
<label class="label" for="request-email">Email, to hear when {e(name)} is added</label>
<input class="input" id="request-email" type="email" name="request_email" autocomplete="email" spellcheck="false">
<button type="button" class="button">Ask for {e(name)}</button>
<p class="form-status" role="status" aria-live="polite"></p>
</div>"""


def year_hits(ctx, tid):
    """A place's items from meetings in the last 12 months (before today), newest first: the current data and the archive."""
    year_ago = (date.fromisoformat(ctx.today) - timedelta(days=365)).isoformat()
    hs = [h for h in ctx.hits_by_town.get(tid, []) + ctx.archive_by_town.get(tid, [])
          if year_ago <= (h.get("meeting_date") or "")[:10] < ctx.today]
    return sorted(hs, key=lambda h: (h["meeting_date"], h["id"]), reverse=True)


def next_agenda(ctx, tid):
    """The next meeting with an agenda posted, any board: (date, board), from every agenda we hold for the place."""
    ahead = sorted(((d["meeting_date"][:10], d.get("board") or "") for d in ctx.docs_by_town.get(tid, [])
                    if (d.get("meeting_date") or "")[:10] >= ctx.today), key=lambda x: x)
    return ahead[0] if ahead else None


def moratorium_status(ctx, t, year_m, coming):
    """One line on moratoriums: the ledger's record of a data-center moratorium if there is one, else the latest
    agenda that named one, else that none of the agendas we read did. Never says more than the record shows."""
    rows = [r for r in ledger_rows(ctx) if r.get("state", "MA") == t["state"] and r.get("town") == t["town"]]
    if rows:
        r = rows[0]
        label = dict(LEDGER_STATUS).get(r.get("status"), r.get("status") or "")
        until = f" until {fmt_date(r['in_effect_to'])}" if r.get("status") == "in effect" and r.get("in_effect_to") else ""
        what = "Data-center moratorium" if (r.get("measure") or "moratorium") == "moratorium" else "Data-center " + r["measure"]
        return f'{e(what)}: {e(label.lower())}{e(until)}. <a href="/attorney-general/data-centers">The record</a>'
    def with_mor(ms):
        return [m for m in ms if any("moratorium" in (v.get("topics") or []) for v in m["lines"].values())]
    ahead = with_mor(coming)
    if ahead:
        m = ahead[0]
        return (f'On the {e(meeting_board(m))} agenda for {e(day_label(m["date"], ctx))}. '
                f'<a href="/m/{m["id"][2:]}">The item</a>')
    past = with_mor(year_m)
    if past:
        m = past[0]
        return f'Last on an agenda {e(fmt_date(m["date"]))} ({e(meeting_board(m))}). We don’t yet track whether it passed.'
    return "None on the agendas we read in the last 12 months."


def town_glance_html(ctx, t, coming, year_m):
    """The free lookup: next meeting, moratoriums, siting items in the last 12 months, the boards we read."""
    tid = t["id"]
    rows = []
    nxt = next_agenda(ctx, tid)
    first = coming[0] if coming else None
    if first and (not nxt or first["date"] <= nxt[0]):
        rows.append(("Next meeting", f'{e(meeting_board(first))}, {e(day_label(first["date"], ctx))}. '
                                     f'<a href="/m/{first["id"][2:]}">On the agenda</a>'))
    elif nxt:
        later = f' The next one with a siting item: <a href="/m/{first["id"][2:]}">{e(short_day(first["date"]))}</a>.' if first else ""
        rows.append(("Next meeting", f'{e(nxt[1] or "A board")}, {e(day_label(nxt[0], ctx))}. Nothing on solar, storage, data centers or zoning.{later}'))
    else:
        rows.append(("Next meeting", "No agenda posted yet for a meeting ahead."))
    rows.append(("Moratoriums", moratorium_status(ctx, t, year_m, coming)))
    counts = Counter(tp for m in year_m for v in m["lines"].values() for tp in (v.get("topics") or []) if tp in TOPIC_LABELS)
    n_items = sum(len([v for v in m["lines"].values()]) for m in year_m)
    if year_m:
        low = lambda w: w if w[1:2].isupper() else w[:1].lower() + w[1:]  # "Cell towers" -> "cell towers", "40B" stays
        top = ", ".join(f"{low(TOPIC_LABELS[k])} {n}" for k, n in counts.most_common(4))
        rows.append(("Last 12 months", f'{plural(n_items, "item")} at {plural(len(year_m), "meeting")}' + (f": {e(top)}" if top else "")
                                       + '. <a href="#year">See them</a>'))
    else:
        rows.append(("Last 12 months", "No items on solar, storage, data centers or zoning on the agendas we read."))
    year_ago = (date.fromisoformat(ctx.today) - timedelta(days=365)).isoformat()
    docs = [d for d in ctx.docs_by_town.get(tid, []) if (d.get("meeting_date") or d.get("first_seen") or "")[:10] >= year_ago]
    boards = [b for b, _ in Counter(d.get("board") for d in docs if d.get("board")).most_common(5)]
    if boards:
        rows.append(("Boards we read", f'{e(join_and(boards))}: {plural(len(docs), "agenda")} read. We check every day.'))
    return ('<dl class="summary-list glance">'
            + "".join(f'<div class="summary-row"><dt>{k}</dt><dd>{v}</dd></div>' for k, v in rows) + "</dl>")


def build_town_page(ctx, t):
    """/ma/carver: the name, the follow button, Coming up, Recent, next door, the source. A place we can't read gets
    the one-line reason, the places next door and the request form; a township read through its county, that line
    and the county's rows."""
    tid, state, town = t["id"], t["state"], t["town"]
    hits = ctx.hits_by_town.get(tid, [])
    upcoming, past, undated = split_hits(ctx, hits)
    up_m, past_m = upcoming_meetings(ctx, tid), group_meetings(ctx, past)
    tracked = ctx.tracker_by_town.get(tid, [])
    ag_rows = ctx.ag_by_town.get(tid, []) if state == "MA" else []
    thin = not (hits or tracked or ag_rows)
    state_name = STATE_NAMES.get(state, state)
    kinded = state in KIND_STATES
    name = place_name(t) if kinded else town
    the = the_place(t) if kinded else town
    via = bool(t.get("coverage") == "via_county" and t.get("coverage_county_body") and not t["monitored"])
    parts = [f'<h1>{e(name)}, {e(state_name)}</h1>']
    if t["monitored"]:
        parts.append(f'<p class="follow"><a class="button" href="{e(alerts_url(tid))}">Follow {e(name)}</a></p>'
                     '<p class="hint">Email or calendar feed. Free.</p>')
        # an item the agenda moves to a later day is listed under that day; a meeting whose every item moved reads as
        # recent, with "Continued to Dec 8"
        kept, moved_only, _ = split_moved(ctx, up_m)
        coming = sorted(kept + [v for v in virtual_all(ctx) if v["state"] == state and v["town"] == town], key=lambda m: (m["date"], m["board"]))
        recent = moved_only + past_m
        year_m = [m for m in group_meetings(ctx, year_hits(ctx, tid)) if m not in moved_only]
        year_m = sorted(year_m, key=lambda m: m.get("date") or "", reverse=True)
        parts.append(town_glance_html(ctx, t, coming, year_m))
        parts.append("<h2>Coming up</h2>")
        parts.append(rows_html(ctx, coming, show_town=False, empty="Nothing on the agendas posted so far."))
        recent = moved_only + year_m
        if recent:
            shown, rest = recent[:5], recent[5:]
            more = (f'<details class="more-rows"><summary>{plural(len(rest), "more meeting")}</summary>'
                    f'{rows_html(ctx, rest, show_town=False)}</details>') if rest else ""
            parts.append('<h2 id="year">Last 12 months</h2>' + rows_html(ctx, shown, show_town=False) + more)
        parts.append(county_places_line(ctx, t))
        parts.append(next_door_line(ctx, t))
        parts.append(source_line(ctx, t, up_m + past_m))
    elif via:
        body_row = county_body_row(ctx, t)
        body_name = t["coverage_county_body"] or (body_name_of(body_row) if body_row else "county planning commission")
        body_link = f'<a href="{town_path(body_row["state"], body_row["town"])}">{e(body_name)}</a>' if body_row else e(body_name)
        parts.append(f'<div class="inset"><p>{e(name)}’s zoning changes reach us through the {body_link}; its own agendas are not online.</p></div>')
        rows = up_m or (upcoming_meetings(ctx, body_row["id"]) if body_row else [])
        parts.append("<h2>Coming up</h2>")
        parts.append(rows_html(ctx, rows, show_town=True, show_state=False, empty="Nothing on the county’s agendas posted so far."))
        parts.append(next_door_line(ctx, t))
        parts.append(request_form_html(t))
    else:
        why = REASON_SHORT.get(t.get("reason_code") or "", "no agenda page a program can read yet")
        parts.append(f'<div class="inset"><p>We can’t read {e(the)}’s agendas yet: {e(why)}.</p></div>')
        if up_m:  # filings with the state for a place whose own agendas we can't read
            parts.append("<h2>Coming up</h2>" + rows_html(ctx, up_m, show_town=False))
        parts.append(county_places_line(ctx, t))
        parts.append(next_door_line(ctx, t))
        parts.append(request_form_html(t))
    body = f'\n<div class="wrap">\n{chr(10).join(p for p in parts if p)}\n</div>\n'
    title = f"{name}, {state_name} | {SITE_NAME}"
    if up_m:
        first = best_meeting(up_m)
        text, entry = main_line(ctx, first)
        head, _ = row_headline(ctx, first, text, entry)
        desc = f"{name}, {state}, {meeting_board(first)}, {when_text(ctx, first)}: {head}"
        if len(desc) > 165:
            desc = desc[:160].rsplit(" ", 1)[0] + "…"
        og_title = f"{name}: {plural(len(up_m), 'meeting')} coming up"
    elif t["monitored"]:
        desc = f"{name}, {state_name}: meetings coming up on solar, battery storage, data centers and zoning, with a link to each agenda."
        og_title = f"{name}, {state_name}"
    elif via:
        desc = f"{name}, {state_name}: zoning changes reach us through the {t['coverage_county_body']}; its own agendas are not online."
        og_title = f"{name}, {state_name}"
    else:
        desc = f"{name}, {state_name}: its agendas can’t be read yet. The places next door, and how to ask for it to be added."
        og_title = f"{name}, {state_name}"
    return page(ctx, title, desc, body, town_path(state, town), noindex=thin, og_title=og_title), thin


def town_item_html(ctx, t):
    """One town in the directory: a link, a count badge when meetings are coming up, greyed when we can't read it."""
    n_up = len(upcoming_meetings(ctx, t["id"]))
    county = f"{t['county']} County" if t.get("county") else ""  # so "Worcester County" finds every town in it
    search = f"{t['town']} {county} {STATE_NAMES.get(t['state'], t['state'])} {t['state']}".lower()
    via = t.get("coverage") == "via_county" and not t["monitored"]
    status = "up" if n_up else ("monitored" if t["monitored"] else ("via" if via else "not"))
    note_html = f' <span class="n">{plural(n_up, "meeting")}</span>' if n_up else ""
    if via:  # the third look: not read, but its zoning changes reach us through the county
        note_html += ' <span class="via">zoning changes via the county</span>'
    elif t.get("state") in KIND_STATES and place_kind(t) == "county" and t.get("county"):
        note_html += ' <span class="kind">the county</span>'
    why = REASON_SHORT.get(t.get("reason_code") or "")
    noun = place_noun(t) if t.get("state") in KIND_STATES else "town"
    title = "" if t["monitored"] or via else f' title="We can’t read this {noun}’s agendas yet{": " + why if why else ""}"'
    label = place_name(t) if t.get("state") in KIND_STATES else t["town"]
    return (f'<li data-search="{e(search)}" data-status="{status}">'
            f'<a href="{town_path(t["state"], t["town"])}"{title}>{e(label)}</a>{note_html}</li>')


def build_towns_index(ctx):
    """/towns: a search box, then each state as a heading with its places in one comma-separated run of links; a
    place we can't read yet says so after its name. No counts, no map."""
    sections = []
    for state in states_in_order(ctx):
        towns = [t for t in ctx.towns if t["state"] == state]
        if not towns:
            continue
        kinded = state in KIND_STATES
        towns = sorted(towns, key=lambda t: (place_kind(t) != "county", place_name(t) if kinded else t["town"]))
        items = []
        for t in towns:
            label = place_name(t) if kinded else t["town"]
            if kinded and place_paren(t):
                label = t["town"]
            county = f"{t['county']} County" if t.get("county") else ""
            search = f"{label} {county} {STATE_NAMES.get(state, state)} {state}".lower()
            read = t["monitored"] or t.get("coverage") == "via_county"
            items.append(f'<li data-search="{e(search)}"><a href="{town_path(state, t["town"])}">{e(label)}</a>{"" if read else " (not read yet)"}</li>')
        sections.append(f'<section class="state-places" id="{state.lower()}"><h2>{e(STATE_NAMES.get(state, state))}</h2>'
                        f'<ul class="inline-list" data-filter-list>{"".join(items)}</ul></section>')
    body = f"""
<div class="wrap wide places">
<h1>Places</h1>
<details class="coverage-check" id="check">
<summary>Do you cover my places? Check a list</summary>
<form data-coverage action="/towns#check" method="get">
<label class="label" for="coverage-q">Your towns, cities or counties</label>
<p class="hint" id="coverage-hint">One a line, or commas between, with the state if you know it: Carver, MA</p>
<textarea class="input" id="coverage-q" name="list" rows="5" aria-describedby="coverage-hint" spellcheck="false"></textarea>
<p><button class="button" type="submit">Check</button></p>
</form>
<div id="coverage-result" aria-live="polite"></div>
</details>
<form class="filter" data-list-filter data-noun="places" role="search" action="/towns" method="get">
<label class="label" for="place-q">Town or county</label>
<input class="input" id="place-q" type="search" name="q" data-search autocomplete="off" autocapitalize="words" spellcheck="false">
<p class="count" data-count aria-live="polite"></p>
</form>
<p data-empty hidden>No place matches.</p>
{''.join(sections)}
</div>
"""
    return page(ctx, f"Places | {SITE_NAME}",
                f"Every town, city and county in {join_and(STATE_NAMES.get(s, s) for s in states_in_order(ctx))} on the site, by state.",
                body, "/towns", scripts=("/coverage.js",))


# ---------------------------------------------------------------- topics

def build_topic_page(ctx, tp):
    """/topics/solar: the meetings ahead on one subject, grouped by day, then the spreadsheet and the other topics."""
    c = topic_counts(ctx, tp["key"])
    ids = {h["id"] for h in c["hits"]}
    up_m = ahead_rows(ctx, lambda m: any(en.get("hit") in ids for en in m["lines"].values()))
    write(f"topics/{tp['slug']}.csv", topic_csv(ctx, up_m))
    others = ", ".join(f'<a href="/topics/{o["slug"]}">{e(o["name"])}</a>' for o in TOPIC_PAGES if o is not tp)
    ledger = ('<p><a href="/attorney-general/data-centers">Every data-center moratorium and ban, town by town</a>.</p>'
              if tp["slug"] == "data-centers" and ledger_rows(ctx) else "")
    body = f"""
<div class="wrap">
<h1>{e(tp['name'])} on agendas</h1>
{ledger}
{rows_by_day(ctx, up_m, show_town=True, show_state=True, level=2, empty="Nothing on the agendas posted so far.")}
<p>{f'<a href="/topics/{tp["slug"]}.csv" download>Download the list (CSV)</a>. ' if up_m else ''}Other topics: {others}.</p>
</div>
"""
    return page(ctx, f"{tp['name']} on agendas | {SITE_NAME}",
                f"{tp['name']} on town and county agendas: the board, the day and a link to each agenda.",
                body, f"/topics/{tp['slug']}")


def topic_summary(ctx, up_m):
    """"12 items at 9 meetings coming up in 8 towns. Next: the Easthampton Conservation Commission, Mon Oct 19." """
    if not up_m:
        return "Nothing on town agendas about this right now. We check every morning."
    n_items = sum(len(m["lines"]) for m in up_m)
    n_towns = len({(m["state"], m["town"]) for m in up_m})
    dated = [m for m in up_m if m.get("date")]
    nxt = ""
    if dated:
        first = min(dated, key=lambda m: (m["date"], time_key(m)))
        day = datetime.strptime(first["date"][:10], "%Y-%m-%d").strftime("%a %b %-d")
        nxt = f" Next: the {e(first['town'])} {e(first['board'])}, {day}."
    if dated:
        first = min(dated, key=lambda m: (m["date"], time_key(m)))
        subject, _, _, _ = meeting_row(ctx, first, show_town=False)
        subj = lower_first(subject)
        return (f"{ctx.places(n_towns)} have this on an agenda in the next few weeks. The first is the {e(first['town'])} "
                f"{e(meeting_board(first))} on {e(day_label(first['date'], ctx))}, about {e(subj)}.")
    return f"{plural(n_items, 'item')} at {plural(len(up_m), 'meeting')} coming up in {ctx.places(n_towns)}."


def moratorium_word(b):
    """A headline says "ban" where the agenda says moratorium: a pause is not a ban, so it says moratorium."""
    src = f"{b.get('quote') or ''} {b.get('what') or ''}"
    line = b.get("line") or ""
    if (re.search(r"\bmoratori", src, re.I) and not re.search(r"\b(?:ban|prohibit\w*)\b", b.get("quote") or "", re.I)
            and re.search(r"\bban\b", line, re.I)):
        line = re.sub(r"\b(?:temporary )?ban\b", "moratorium", line, flags=re.I)
        line = re.sub(r"\bban\b", "moratorium", line, flags=re.I)
        b = {**b, "line": line[:1].upper() + line[1:]}
    return b


OFF_ITEM = re.compile(r"\(not an? [a-z0-9 -]+ item\)|\(attachment text\b|^(?:Existing|Standing notice)\b[^(]*\(not a project\)", re.I)
TM_WARRANT_DOC = re.compile(r"\btown meeting\b[^|]{0,60}\bwarrant\b|\bwarrant\b[^|]{0,60}\btown meeting\b", re.I)  # a writer's note that the flagged words were incidental


def carried_over(entry):
    """An item continued, postponed or moved from an earlier meeting, or with a history in its write-up:
    not "New on an agenda", whatever day we first read this agenda."""
    b = entry.get("brief") or {}
    if b.get("history"):
        return True
    if str(entry.get("stage") or "").startswith(("Postponed", "Asks to postpone", "Moved", "Asked to move")):
        return True
    if ((ANALYSIS.get(entry.get("hit") or "") or {}).get("flags") or {}).get("continued"):
        return True  # "Continued Discussion – Data Centers": the reading found the continuation
    text = " ".join([str(entry.get("say") or ""), str(entry.get("quote") or "")] + [str(q) for q in (entry.get("quotes") or [])])
    return bool(CONTINUED.search(text))


def staying_lines(m):
    """real_lines without the items the agenda itself moves to a later meeting: they count on their new day."""
    return [(t, en) for t, en in real_lines(m) if not str(en.get("stage") or "").startswith(("Postponed", "Asks to postpone", "Moved"))]


def real_lines(m):
    """A meeting's items that say something (not a bare mention of a word, not an item a writer marked as
    off the subject), best first."""
    return [(t, en) for t, en in m["lines"].items() if en.get("kind") != "mention" and not OFF_ITEM.search(t)]


def week_list_text(ctx, meetings):
    """The week as text to paste: one line per meeting, grouped by state, mention-only meetings left out."""
    blocks = []
    for st in sorted({m["state"] for m in meetings}, key=lambda x: (x != "MA", x)):
        rows = []
        for m in meetings:
            if m["state"] != st or m.get("cancelled"):
                continue
            lines = real_lines(m)
            if not lines:
                continue
            rows.append(share_text(ctx, m, lines[0][0], lines[0][1]) + f" {meeting_share_url(ctx, m)}")
        if rows:
            blocks.append(f"{STATE_NAMES.get(st, st)}\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def topic_csv(ctx, meetings, all_items=False):
    """One row per agenda item at a meeting still ahead: town, state, board, date, time, place, item, status,
    the agenda's URL and the meeting's page. `all_items` keeps the mention-only lines too (status Mentioned), so
    the file holds every item the page counts."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["town", "county", "state", "board", "date", "time", "place", "item", "status", "topics", "agenda_url", "page_url"])
    for m in meetings:
        doc = m["docs"][0]["url"] if m["docs"] else ""
        place = place_text(m["place"]) if m["place"] and m["source"] != "massdep_wetlands" else ""
        county = (ctx.town_by_id.get(f"{m['state']}:{m['town']}") or {}).get("county") or ""
        rows = [(t, en) for t, en in m["lines"].items() if not OFF_ITEM.search(t)] if all_items else real_lines(m)
        for text, entry in rows:
            status = "Canceled" if m.get("cancelled") else (entry.get("stage") or ("Mentioned" if entry.get("kind") == "mention" else ""))
            subjects = "; ".join(TOPIC_LABELS.get(t, t) for t in (entry.get("topics") or []))
            w.writerow([m["town"], county, m["state"], meeting_board(m), m["date"] or "", m.get("time") or "", place,
                        plain_say(text), status, subjects, doc, meeting_share_url(ctx, m)])
    return out.getvalue()



def build_topics_index(ctx):
    """/topics: each subject with how many meetings are ahead on it."""
    items = []
    for tp in TOPIC_PAGES:
        c = topic_counts(ctx, tp["key"])
        n = len(group_meetings(ctx, [h for h in c["hits"] if ctx.is_upcoming(h)]))
        items.append(f'<li><a href="/topics/{tp["slug"]}">{e(tp["name"])}</a>, {plural(n, "meeting")} coming up</li>')
    body = f"""
<div class="wrap">
<h1>Topics</h1>
<ul class="list">{''.join(items)}</ul>
</div>
"""
    return page(ctx, f"Topics | {SITE_NAME}",
                "Solar, battery storage, data centers, moratoriums, clean-energy permit rules, zoning changes, affordable housing, "
                "cell towers and wetlands permits on town and county agendas.",
                body, "/topics")


# ---------------------------------------------------------------- search

def build_search(ctx):
    states = "".join(f'<option value="{s}">{e(STATE_NAMES.get(s, s))}</option>' for s in ctx.states)
    live = {t for h in ctx.hits for t in h.get("topics", [])}
    topics = "".join(f'<option value="{k}">{e(v)}</option>' for k, v in TOPIC_LABELS.items() if k in live or k not in GATED_TOPICS)
    boards = "".join(f'<option value="{k}">{e(v)}</option>' for k, v in BOARD_NAMES.items())
    multi = len(ctx.states) > 1
    towns = "".join(f'<option value="{e(t["town"])}{", " + t["state"] if multi else ""}" data-id="{e(t["id"])}"></option>' for t in ctx.towns)
    body = f"""
<div class="wrap">
<h1 id="search-title">Search agendas</h1>
<p>The words of every agenda read, past and ahead: a project, a street, a company, a bylaw.</p>
<form id="search-form" class="searchform" action="/search" method="get" role="search" data-towns="{sum(m for _, m, _ in ctx.coverage())}">
  <label class="label" for="search-q">Search for</label>
  <div class="field-row">
    <input class="input" name="q" id="search-q" type="search" autocomplete="off">
    <button class="button" type="submit">Search</button>
  </div>
  <details class="details filters" id="search-filters"><summary>Filters</summary><div class="details-body">
  <div class="search-sort">
    <label>Sort<select name="sort"><option value="date">Newest meeting first</option><option value="">Best match</option></select></label>
    <label class="check"><input type="checkbox" name="upcoming" value="1" checked> Meetings still ahead first</label>
    <label class="check"><input type="checkbox" name="flagged" value="1"> Only meetings with a flagged item</label>
    <label class="check"><input type="checkbox" name="week" value="1"> Only the next 7 days</label>
  </div>
  <div class="search-filters">
    <label>State<select name="state"><option value="">All states</option>{states}</select></label>
    <label>Topic<select name="topic"><option value="">All topics</option>{topics}</select></label>
    <label>Board<select name="board"><option value="">All boards</option>{boards}</select></label>
    <div class="town-pick" id="town-pick">
      <label for="town-add">Towns</label>
      <div class="field-row"><input id="town-add" type="text" list="search-towns" autocomplete="off" autocapitalize="words" spellcheck="false" placeholder="All towns">
      <button type="button" class="btn quiet" id="town-add-btn">Add</button></div>
      <datalist id="search-towns">{towns}</datalist>
      <ul class="chips" id="town-chips" aria-label="Towns to search"></ul>
      <p class="form-note"><button type="button" class="link-btn" id="my-towns-btn" hidden>Search my towns</button></p>
      <p class="field-error" id="town-add-error" role="alert" hidden></p>
    </div>
  </div>
  </div></details>
</form>
<p id="search-status" aria-live="polite"></p>
<p class="hint search-examples">Try <a href="/search?q=battery+storage&amp;upcoming=1">battery storage</a>, <a href="/search?q=data+center+moratorium">data center moratorium</a>, <a href="/search?q=cell+tower&amp;upcoming=1">cell tower</a> or <a href="/search?q=40B&amp;upcoming=1">40B</a>.</p>
<p class="notice" id="search-exact" hidden></p>
<ol id="search-results" class="results"></ol>
<noscript><p class="notice">Search needs JavaScript. You can still <a href="/towns">find a place</a>.</p></noscript>
</div>
"""
    return page(ctx, f"Search town agendas | {SITE_NAME}",
                f"Search the full text of town board agendas in {ctx.region()}. Filter by state, town, topic and board.",
                body, "/search", scripts=("/search.js",))


# ---------------------------------------------------------------- alerts (/watch) and the alert list view (/w)

def build_watch(ctx, groups=False):
    """Alert setup. /watch is for residents: a town, the towns next door, subjects, an email address.
    /alerts-for-groups adds chat webhooks, a name and per-town choices, for businesses and groups."""
    topic_count = Counter(t for h in ctx.hits for t in h.get("topics", []))
    topics = [k for k in TOPIC_LABELS if topic_count.get(k) or k not in GATED_TOPICS | {"wetlands_filing"}]
    topics += sorted(k for k in topic_count if k not in TOPIC_LABELS)
    preset = tuple(topics)  # every subject, unless the person narrows them: following for 40B or cell towers must not come up empty
    topic_boxes = "".join(
        f'<li><label class="check"><input type="checkbox" name="topics" value="{e(k)}"{" checked" if k in preset else ""}>'
        f'<span>{e(TOPIC_LABELS.get(k, k))}</span></label></li>'
        for k in topics)
    near_more = """<details class="disclose" id="near-details"><summary>Choose which towns</summary>
        <ul class="check-cols" id="near-list"></ul>
        <div id="extra-wrap" hidden>
          <p class="form-note">Also in these alerts:</p>
          <ul class="check-cols" id="extra-list"></ul>
        </div>
      </details>"""
    hook = """
    <fieldset class="group-box" id="hook-details">
      <legend>Post to Slack, Teams or Discord <small>(optional)</small></legend>
      <label class="field">Webhook URL<input name="webhook_url" id="webhook-url" type="url" inputmode="url" autocomplete="off" spellcheck="false" placeholder="https://hooks.slack.com/services/…" aria-describedby="webhook-help"></label>
      <p class="form-note" id="webhook-help">Your chat app gives you this link when you add an incoming webhook. For Teams, use a Workflows webhook. Before saving, we send one test message to check the link. After that we post once a day, only when something new is posted.</p>
      <label class="check" id="webhook-remove-row" hidden><input type="checkbox" id="webhook-remove"> Stop posting and remove the saved webhook</label>
      <label class="field">Message format
        <select name="webhook_format"><option value="auto">Made for your chat app</option><option value="json">Plain JSON, for your own tools</option></select>
      </label>
      <div class="actions"><button type="button" class="btn quiet" id="send-test">Send a test message</button></div>
      <p class="form-status" id="test-status" role="status" aria-live="polite"></p>
      <p class="field-error" id="webhook_url-error" hidden></p>
    </fieldset>
    <label class="field" id="name-details">Name for these alerts <small>(optional)</small><input name="name" maxlength="80" autocomplete="off" placeholder="Carver and neighbors"></label>""" if groups else ""
    if groups:
        title, lead = "Post to Slack, Teams or Discord", "New agendas on your topics, posted to your team’s chat, at most once a day."
        more = '<p class="hint">Watching project sites? <a href="/sites">Watch by address or upload a KMZ</a>. Watching many towns? <a href="/contact">Say what you need</a>.</p>'
        switch = ""
    else:
        title, lead, more = "Follow a town", "A page and a calendar feed of the meetings in your town and the towns next to it. Free.", ""
        switch = ('Want them in Slack, Teams or Discord? <a href="/alerts-for-groups">Post to a chat app</a>. '
                  'Only care about what’s near your street? <a href="/sites">Watch an address</a>.')

    body = f"""
<div class="wrap watch">
<p class="notice" id="edit-banner" hidden>You’re changing <b id="edit-name">the alerts you set up</b> on this device. <a href="{'/alerts-for-groups' if groups else '/watch'}">Start new alerts instead</a></p>
<p class="notice err" id="watch-error" role="alert" hidden></p>
<h1 id="watch-title" tabindex="-1" data-start="{e(title)}">{e(title)}</h1>
{f'<p>{e(lead)}</p>' if lead else ""}
{more}
<noscript><p class="notice">Following a town needs JavaScript. You can still <a href="/towns">find your town</a> and read what’s coming up there.</p></noscript>
<form id="watch-form" class="watch-form" data-mode="{'groups' if groups else 'residents'}" novalidate>
  <div class="step" id="step-town">
    <label for="home-town" class="big-q">Your town</label>
    <p class="form-note" id="town-help">Start typing and pick it from the list.</p>
    <div class="combo" data-town-box="pick">
      <input id="home-town" class="big-input" type="text" list="town-names" autocomplete="off" autocapitalize="words" spellcheck="false" aria-describedby="town-help home-read towns-error">
      <ul class="suggest" id="home-town-list" role="listbox" aria-label="Matching towns" hidden></ul>
    </div>
    <datalist id="town-names"></datalist>
    <p class="form-note" id="home-read" aria-live="polite"></p>
    <div class="request" id="home-request" hidden>
      <p id="home-request-text"></p>
      <button type="button" class="btn quiet" id="home-request-btn">Ask us to add this town</button>
      <p class="form-status" id="home-request-status" role="status" aria-live="polite"></p>
    </div>
    <p class="field-error" id="towns-error" hidden></p>
    <div class="actions"><button type="button" class="btn" id="town-next">Next: what you get</button></div>
    {f'<p class="form-note">{switch}</p>' if switch else ""}
  </div>

  <div class="step" id="step-send" hidden>
    <p class="back"><button type="button" class="link-btn" id="change-town">Change town</button></p>
    <div class="preview" id="preview" aria-live="polite"></div>
    <div id="email-option" hidden>
      <label class="field big-label">Your email address{' <small>(optional)</small>' if groups else ''}<input name="email" id="email" type="email" inputmode="email" autocomplete="email" spellcheck="false" aria-describedby="email-help"></label>
      <p class="form-note" id="email-help">At most one email a day, only when something new is posted. We email you a link to confirm the address first, and never sell or share it.</p>
      <label class="check" id="email-remove-row" hidden><input type="checkbox" id="email-remove"> Stop emails and remove the address</label>
      <p class="field-error" id="email-error" hidden></p>
    </div>
    <p class="form-note" id="no-email" hidden>You get this two ways: a page you can bookmark that updates every morning, and a feed for your phone’s calendar. We can’t email yet.</p>
    {hook}
    <div class="hp" aria-hidden="true"><label>Website<input name="website" tabindex="-1" autocomplete="off" aria-hidden="true"></label></div>
    <fieldset class="near" id="near-step">
      <legend class="sr-only">Towns</legend>
      <label class="check big" id="near-all-row"><input type="checkbox" id="near-all" checked> <span id="near-all-text">Also the towns next to <span id="home-name">your town</span></span></label>
      <p class="field-error" id="near-error" hidden></p>
      <p class="form-note" id="near-note" hidden></p>
      <p class="form-note cant-note" id="cant-note" hidden></p>
    </fieldset>
    <p class="topic-line" id="topic-line">Topics: <span id="topic-names">{e(join_and(TOPIC_LABELS.get(k, k)[0].lower() + TOPIC_LABELS.get(k, k)[1:] for k in topics))}</span>. <button type="button" class="link-btn" id="topics-change">Change topics</button></p>
    <details class="disclose" id="other-ways"><summary>Choose topics or towns</summary>
      <fieldset class="near" id="topics-step">
        <legend class="big-legend">Topics</legend>
        <ul class="check-cols topic-list" id="topics-details">{topic_boxes}</ul>
        <p class="field-error" id="topics-error" hidden></p>
      </fieldset>
      {near_more}
      <p class="form-note">After you save, the next page has a calendar link and a feed for a news app.</p>
    </details>
    <div class="submit-row">
      <button class="btn" type="submit" id="watch-submit">Make my page and calendar feed</button>
      <p class="form-status" id="watch-status" role="status" aria-live="polite"></p>
    </div>
  </div>
</form>
{owner_html()}

<section id="my-lists" aria-labelledby="my-lists-title" hidden>
  <h2 id="my-lists-title">Alerts you set up on this device</h2>
  <ul class="plain" id="my-lists-items"></ul>
</section>
</div>
"""
    if groups:
        return page(ctx, f"Post town agendas to Slack, Teams or Discord | {SITE_NAME}",
                    "Post new town agendas on solar, battery storage, data centers and zoning to Slack, Teams or "
                    "Discord, at most once a day.",
                    body, "/alerts-for-groups", scripts=("/watch.js",))
    return page(ctx, f"Follow a town | {SITE_NAME}",
                "Follow your town and the towns next to it: a private page and a calendar feed of meetings on solar, "
                "battery storage, data centers and zoning. Free, no account needed.",
                body, "/watch", scripts=("/watch.js",))


def build_viewer(ctx):
    topics = e(json.dumps({k: [v, TOPIC_PHRASES.get(k, (v.lower(), False))[0], TOPIC_PHRASES.get(k, ("", False))[1]]
                           for k, v in TOPIC_LABELS.items()}))
    body = f"""
<div class="wrap narrow" id="wl-app" data-topics="{topics}" data-order="{e(json.dumps(TOPIC_ORDER))}" data-tags="{e(json.dumps(TOPIC_TAGS))}" data-mention="{e(json.dumps(MENTION_NOUN))}" data-base="{BASE_URL}">
<p class="crumbs-plain">Your alerts</p>
<h1 id="wl-title">Loading your alerts…</h1>
<p id="wl-summary"></p>
<div class="notice err" id="wl-error" role="alert" hidden></div>

<div id="wl-created" hidden>
  <p id="created-lead"><span id="created-how"></span><span id="inbox-note" hidden> Check your inbox and click the link to confirm your address.</span></p>
  <p id="sample-lead">Here is what the first one will look like:</p>
  <div id="sample"></div>
  <p class="actions"><a class="btn" id="created-cal" href="#">Add these meetings to my calendar</a></p>
  <p class="keep">To change or stop these alerts later, keep this link.</p>
  <div class="copy-row" id="created-row"></div>
  <p class="more-link"><a id="see-all" href="#">See everything coming up in these towns</a></p>
</div>

<div id="wl-body" hidden>
  <p class="notice ok" id="created-banner" tabindex="-1" hidden></p>
  <p class="notice" id="readonly-banner" hidden>Someone shared these alerts with you. You can see them but not change them.</p>
  <div class="get-buttons">
    <a class="btn" id="webcal-link" href="#">Add to calendar</a>
    <a class="btn quiet" id="rss-link" href="#">RSS feed</a>
  </div>

  <section aria-labelledby="items-title">
    <h2 id="items-title">Coming up</h2>
    <p class="status" id="items-lead"></p>
    <div id="items-upcoming"></div>
    <details class="disclose" id="past-wrap"><summary id="past-summary">Earlier meetings</summary><div id="items-past"></div></details>
    <details class="disclose" id="undated-wrap" hidden><summary>Town Meeting warrants</summary><div id="items-undated"></div></details>
  </section>

  <details class="disclose" id="other-get"><summary>Other ways to get these</summary>
    <div class="feed-rows" id="feed-rows"></div>
    <p class="small"><a id="json-link" href="#">Data feed (JSON), for your own tools</a></p>
  </details>

  <details class="disclose settings" id="settings" hidden><summary>Change or delete these alerts</summary>
    <section id="links-section" aria-labelledby="links-title" hidden>
      <h2 id="links-title">Your links</h2>
      <p class="linkcard-title"><b>Private link</b>: changes or deletes these alerts. Keep it to yourself.</p>
      <div class="copy-row" id="private-row"></div>
      <p class="linkcard-title"><b>Share link</b>: shows these alerts to anyone, without letting them change anything.</p>
      <div class="copy-row" id="share-row"></div>
    </section>
    <section id="hook-section" aria-labelledby="hook-title" hidden>
      <h2 id="hook-title">Where alerts go</h2>
      <p id="email-status" hidden></p>
      <p id="hook-status"></p>
      <div class="actions"><button type="button" class="btn small quiet" id="hook-test" hidden>Send a test message</button></div>
      <p class="form-status" id="hook-test-status" role="status" aria-live="polite"></p>
    </section>
    <section id="manage-section" aria-labelledby="manage-title" hidden>
      <h2 id="manage-title">Change or delete</h2>
      <p id="plan-line"></p>
      <div class="actions">
        <a class="btn quiet" id="edit-link" href="/watch">Change towns, topics or email</a>
        <button type="button" class="btn quiet danger" id="delete-start">Delete alerts</button>
      </div>
      <div class="confirm" id="delete-confirm" hidden>
        <p><b>Delete these alerts?</b> Emails, posts and calendar updates stop, and this page goes away. You can’t undo this.</p>
        <div class="actions"><button type="button" class="btn danger" id="delete-yes">Delete alerts</button><button type="button" class="btn quiet" id="delete-no">Keep them</button></div>
      </div>
      <p class="form-status" id="manage-status" role="status" aria-live="polite"></p>
    </section>
  </details>
</div>
</div>
"""
    return page(ctx, f"Your alerts | {SITE_NAME}", f"Alerts from {SITE_NAME} for towns you follow.",
                body, "/w", scripts=("/w.js",), noindex=True)


# ---------------------------------------------------------------- how it works

def build_how(ctx):
    census, leadtime, ag = ctx.census, ctx.leadtime, ctx.ag
    auto = census.get("automated", {})
    boards = census.get("boards", {})
    first = leadtime.get("summary", {}).get("first_posting_only", {})
    window = leadtime.get("meeting_window", {})
    headline, _, record = moratorium_lines(ag)
    headline += ""
    ag_dates = sorted(r["decision_date"] for r in ag if r.get("record_type") == "ag_decision" and r.get("decision_date"))
    regulating = [r for r in ag if r.get("record_type") == "ag_decision" and r.get("bylaw_type") == "zoning regulation"
                  and r.get("outcome") in ("approved", "approved in part", "disapproved")]
    reg_ok = sum(1 for r in regulating if r["outcome"] in ("approved", "approved in part"))
    letters = sum(1 for r in ag if r.get("record_type") == "ag_decision")
    not_auto = census.get("not_automated", {})
    blocked = sorted(not_auto.items(), key=lambda kv: -kv[1]["towns"])
    upcoming = sum(1 for h in ctx.hits if ctx.is_upcoming(h))
    median_ahead = ctx.ahead_median()
    monitored = sum(m for _, m, _ in ctx.coverage())
    coverage_parts = [
        f'<a href="/towns#ma">{m} of the 351 cities and towns</a> in Massachusetts' if s == "MA" and n == 351
        else (f'<a href="/towns#ri">all {n} cities and towns</a> in Rhode Island' if s == "RI" and m == n
              else f'<a href="/towns#{s.lower()}">{m} {"places" if s in KIND_STATES else "towns"}</a> in {STATE_NAMES.get(s, s)}')
        for s, m, n in ctx.coverage()]
    kinded = sorted(set(KIND_STATES) & set(ctx.states), key=ctx.states.index)
    kinded_note = ""
    if kinded:
        parts = []
        if {"VA", "MD"} & set(kinded):
            parts.append("in Virginia and Maryland, boards of supervisors and county councils, planning commissions and boards of zoning appeals, for counties, independent cities and towns")
        if {"MI", "OH"} & set(kinded):
            parts.append("in Michigan and Ohio, township boards, planning and zoning commissions, and the county planning commissions that review township zoning changes")
        kinded_note = f"<p>{first_up('; '.join(parts))}.</p>"
    board_rows = "".join(
        f"<tr><th scope='row'>{BOARD_NAMES[k]}</th><td class='num' data-label='Towns'>{v['towns']} of {v['of']}</td></tr>"
        for k, v in boards.items() if k in BOARD_NAMES)
    gap_rows = "".join(
        f"<li>{e(REASON_LABELS.get(k, k))}: {plural(v['towns'], 'town')}"
        f"{', such as ' + e(join_and(v.get('examples', [])[:3])) if v.get('examples') else ''}.</li>"
        for k, v in blocked)
    body = f"""
<div class="wrap prose">
<h1 id="how-title">How it works</h1>
<p>Every morning a program reads the new agendas towns post online and lists the items about solar, battery storage, data centers, zoning, affordable housing and cell towers, in the agenda’s own words, with a link to the agenda. Not legal advice; the town clerk is the last word on dates.</p>

<section aria-labelledby="coverage">
  <h2 id="coverage">Which towns we check</h2>
  <p>{join_and(coverage_parts)[:1].upper() + join_and(coverage_parts)[1:]}.</p>
  <details class="disclose"><summary>Which boards and topics</summary>
    <p>Planning boards, zoning boards of appeals, conservation commissions, select boards and city councils, and Town Meeting warrants, wherever the town posts them online. We also include wetlands permit requests for solar and battery projects filed with the state.</p>{kinded_note}
    <p data-slop-ignore>Topics: {" · ".join(f'<a href="/topics/{tp["slug"]}">{e(tp["name"])}</a>' for tp in TOPIC_PAGES)} · <a href="/topics">all topics</a>.</p>
  </details>
</section>

<section aria-labelledby="timing">
  <h2 id="timing">How early you hear</h2>
  <p>Half of agendas go up {first.get('median_days', 0):.0f} or more days before the meeting. Massachusetts law requires at least 48 hours’ notice, not counting weekends and holidays.</p>
  <details class="disclose"><summary>How we know</summary>
    <p>We looked at {first.get('n', 0):,} agendas from {first.get('towns', 0)} towns, for meetings from {fmt_date(window.get('start'))} to {fmt_date(window.get('end'))}, and counted the days from when each was first posted to the meeting.</p>
  </details>
</section>

<section aria-labelledby="labels">
  <h2 id="labels">What the labels mean</h2>
  <p>Each row starts with the agenda’s own line for the item, trimmed, then one label taken from the agenda’s wording.</p>
  <dl class="summary-list">
    <div class="summary-row"><dt>Public hearing, anyone can speak</dt><dd>The agenda lists the item as a public hearing.</dd></div>
    <div class="summary-row"><dt>Vote</dt><dd>The board is listed to decide it at this meeting; at Town Meeting, the voters decide.</dd></div>
    <div class="summary-row"><dt>Possible vote</dt><dd>The agenda says the board may vote.</dd></div>
    <div class="summary-row"><dt>Discussion</dt><dd>On the agenda to talk about, with no vote listed.</dd></div>
    <div class="summary-row"><dt>Continued from Nov 10</dt><dd>A hearing carried on from an earlier meeting.</dd></div>
    <div class="summary-row"><dt>Continued to Dec 8</dt><dd>The agenda itself moves the item to a later meeting. “Continuance asked”: the applicant asked and the board has not said.</dd></div>
    <div class="summary-row"><dt>Canceled</dt><dd>The town canceled the meeting or withdrew the item.</dd></div>
    <div class="summary-row"><dt>Filed with the state</dt><dd>A wetlands permit application filed with the state, before the Conservation Commission hears it.</dd></div>
    <div class="summary-row"><dt>Time not yet posted</dt><dd>The agenda gives no start time.</dd></div>
  </dl>
  <p>A row with no label is an item where the subject comes up in the agenda’s words with nothing listed to discuss or decide.</p>
</section>

<section aria-labelledby="gaps">
  <h2 id="gaps">Towns we can’t check yet</h2>
  <p>Some town websites turn away programs like ours, and some don’t post agendas with dates. We don’t get around those limits. We ask the town hall instead, and you can ask us to add a town from its page.</p>
  <details class="disclose"><summary>Why, town by town</summary>
    <ul class="plain gaps">{gap_rows}</ul>
  </details>
</section>

<section aria-labelledby="attorney-general">
  <h2 id="attorney-general">Attorney General rulings</h2>
  <p>In Massachusetts, the Attorney General reviews every town bylaw before it can take effect. {headline} <a href="/attorney-general">Every ruling, with its letter</a>.</p>
</section>

<section aria-labelledby="crawler">
  <h2 id="crawler">How we collect agendas</h2>
  <p>Our program, {BOT_NAME}, visits town websites once a day and reads only public agenda pages. It follows each website’s rules for programs like ours. <a href="/bot">For website managers</a>.</p>
</section>

<section aria-labelledby="free">
  <h2 id="free">What it costs</h2>
  <p>Following a town and the towns next to it is free, with no account. Companies that watch many towns for work can pay for a team plan. <a href="/pricing">Prices</a>.</p>
</section>

<section aria-labelledby="more-about">
  <h2 id="more-about">More</h2>
  <ul class="plain-list">
    <li><a href="/privacy">Privacy</a>: what we keep about you and why.</li>
    <li><a href="/contact">Contact</a>: corrections, town records, anything else.</li>
    <li><a href="/bot">For website managers</a>: how our program visits town websites.</li>
  </ul>
</section>
</div>
"""
    return page(ctx, f"How it works | {SITE_NAME}",
                f"How {SITE_NAME} checks town agendas every morning, which towns it includes, how early agendas go up, "
                "and what we keep about you.",
                body, "/how-it-works")


def build_privacy(ctx):
    body = f"""
<div class="wrap prose">
<h1 id="privacy-title">Privacy</h1>
<p>No accounts, cookies or tracking; only what your alerts need is kept.</p>
  <h2 id="keep">What we keep</h2>
    <p>For your alerts we keep your towns and subjects, and, if you give them, your email address, a name for the alerts and a chat webhook link.</p>
    <p>Your alerts have two links. The private link can change or delete them. The share link can only show them.</p>
    <p>If you give us an email address, we email only the alerts you asked for: at most once a day, only when something new is posted, and only after you confirm the address.</p>
    <p>Our email provider, Resend, sends the emails. We never sell or share your email. We delete it when you unsubscribe or delete your alerts. Every email has a one-click unsubscribe link.</p>
    <p>This browser remembers the alerts you set up here. Clearing this site’s data removes them.</p>
    <p>Anything you sent through the contact form, we delete on request.</p>
</div>
"""
    return page(ctx, f"Privacy | {SITE_NAME}", "What {SITE_NAME} keeps about you and why: no accounts, cookies or tracking.",
                body, "/privacy")


def build_contact(ctx):
    body = f"""
<div class="wrap prose">
<h1 id="contact-title">Contact</h1>
<p>Every message is read; add your email address if you want an answer.</p>
  <form id="contact-form" class="contact" novalidate>
    <label class="field">What is this about?
      <select name="kind">
        <option value="correction">A correction, a problem on a page, or town records</option>
        <option value="removal">Delete my alerts or my details</option>
        <option value="teams">A team plan, a free trial or the data feed</option>
        <option value="message">Something else</option>
      </select>
    </label>
    <label class="field">Message<textarea name="message" id="contact-message" required maxlength="2000"></textarea></label>
    <div class="hp" aria-hidden="true"><label>Website<input name="website" tabindex="-1" autocomplete="off"></label></div>
    <button class="btn" type="submit">Send message</button>
    <p class="form-status" role="status" aria-live="polite"></p>
  </form>
</div>
"""
    return page(ctx, f"Contact | {SITE_NAME}", "Send {SITE_NAME} a correction, town records, or a question.", body, "/contact")


def build_bot(ctx):
    body = f"""
<div class="wrap prose">
<h1 id="bot-title">For website managers</h1>
<p>{BOT_NAME} visits town websites once a day, reads only public agenda pages and follows each website’s robots.txt rules.</p>
<p>If you run a town website and want it to stay away, add this to your robots.txt:</p>
<pre><code>User-agent: {BOT_NAME}
Disallow: /</code></pre>
<p>It identifies itself on every visit as:</p>
<pre><code>{e(BOT_UA)}</code></pre>
<p>Visits are signed with <a href="https://developers.cloudflare.com/bots/reference/bot-verification/web-bot-auth/">Web Bot Auth</a>. The public key is at <a href="/.well-known/http-message-signatures-directory">/.well-known/http-message-signatures-directory</a>.</p>
<ul>
  <li>It checks robots.txt before every visit, including redirects.</li>
  <li>It asks a website for at most one page a second, or less often if the website says so.</li>
  <li>It opens each agenda page about once a day and each agenda once.</li>
  <li>It never logs in, fills in forms or gets past a bot check.</li>
  <li>It skips files larger than 40 MB.</li>
</ul>
<p>Want something different? <a href="/contact">Send us a note</a>.</p>
</div>
"""
    return page(ctx, f"For website managers | {SITE_NAME}",
                f"How {BOT_NAME} reads town agenda pages: once a day, public pages only, following robots.txt, "
                "signed with Web Bot Auth. How to keep it away.",
                body, "/bot")


# ---------------------------------------------------------------- Attorney General and local actions

def framework_list(framework):
    """State rules and rulings as a dated list, oldest first; undated entries last."""
    entries = []
    for f in sorted(framework, key=lambda f: (not f.get("date"), f.get("date") or "")):
        d = f.get("date") or ""
        shown = fmt_date(d) if len(d) == 10 else datetime.strptime(d, "%Y-%m").strftime("%b %Y") if len(d) == 7 else d
        when = (f'<time datetime="{e(d)}">{shown}</time>' if d else "No single date")
        entries.append(f"""<li><p class="when">{when}</p><div><h3>{e(f['title'])}</h3><p>{e(f.get('summary', ''))}</p>{sources_html(f.get('sources', []))}</div></li>""")
    return f'<ol class="timeline">{"".join(entries)}</ol>'


def ag_numbers(ctx):
    """The figures every Attorney General page states, all from the same rows."""
    ag = ctx.ag
    dec = [r for r in ag if r.get("record_type") == "ag_decision"]
    # One letter can rule on two things (Gill: battery storage struck, data centers allowed); it is one decision.
    letters = {(str(r.get("case_number") or ""), ag_town(r["town"])) for r in dec}
    dates = sorted(r["decision_date"] for r in dec if r.get("decision_date"))
    headline, also, rec = moratorium_lines(ag)
    ruled = [r for r in dec if r.get("bylaw_type") == "zoning regulation" and r["outcome"] in ("approved", "approved in part", "disapproved")]
    return {
        "ag": ag, "dec": dec, "letters": len(letters), "dates": dates, "towns": len({ag_town(r["town"]) for r in dec}),
        "rt": Counter(r.get("record_type") for r in ag), "headline": headline, "also": also, "rec": rec,
        "ruled": len(ruled), "ruled_ok": sum(1 for r in ruled if r["outcome"] in ("approved", "approved in part")),
        "ruled_full": sum(1 for r in ruled if r["outcome"] == "approved"), "ruled_part": sum(1 for r in ruled if r["outcome"] == "approved in part"),
        "ok_any": sum(1 for r in dec if r["outcome"] in ("approved", "approved in part")),
    }


def ag_summary_line(n):
    return (f'{n["rec"]["disapproved"]} of {n["rec"]["total"]} moratoriums disapproved since Tracer Lane II; '
            f'{n["ruled_ok"]} of {n["ruled"]} zoning bylaws approved in whole or in part; {n["letters"]} decisions in {n["towns"]} towns, '
            f'{fmt_date(n["dates"][0]) if n["dates"] else ""} to {fmt_date(n["dates"][-1]) if n["dates"] else ""}.')


AG_PAGES = [("/attorney-general", "What a town can do"), ("/attorney-general/rulings", "Every ruling"),
            ("/attorney-general/town-actions", "Town actions"), ("/attorney-general/data-centers", "Data-center ledger"),
            ("/attorney-general/law", "State law")]

# The data-center ledger: one row per town measure (moratorium or ban), with every date the record has.
# Rows come from data/data_center_ledger.json, compiled by hand from the towns' warrants, the Attorney General's
# decision letters and the towns' bylaws; each row lists its sources. Status order is the reading order.
LEDGER_STATUS = [("in effect", "In effect"), ("adopted", "Adopted"), ("proposed", "Proposed"), ("expired", "Expired"),
                 ("disapproved", "Disapproved"), ("withdrawn", "Withdrawn"), ("reported", "Reported in the press, not confirmed")]
LEDGER_COLS = ["state", "town", "county", "measure", "body", "proposed_date", "adopted_date", "ag_decision", "ag_decision_date",
               "ag_case_number", "ag_decision_date_note", "in_effect_from", "in_effect_to", "proposed_term_from", "proposed_term_to",
               "status", "summary", "sources", "confidence"]
LEDGER_BADGE = {"in effect": "active", "adopted": "pending", "proposed": "pending", "expired": "cleared",
                "disapproved": "cleared", "withdrawn": "cleared", "reported": "info"}


def ledger_rows(ctx):
    """Ledger rows in reading order: in effect, adopted, proposed, then ended. A row still marked in effect whose end
    date has passed reads as expired. Missing file or no rows: an empty list, and the page is not built."""
    path = DATA / "data_center_ledger.json"
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text()).get("rows", [])
    except (OSError, ValueError):
        return []
    today = date.today().isoformat()
    order = {k: i for i, (k, _) in enumerate(LEDGER_STATUS)}
    out = []
    for r in rows:
        r = dict(r)
        if r.get("status") == "in effect" and r.get("in_effect_to") and r["in_effect_to"] < today:
            r["status"] = "expired"
        if r.get("status") not in order:
            continue
        if r["status"] in ("proposed", "withdrawn", "disapproved", "reported"):
            # a measure not in effect has a proposed term, not in-effect dates
            r["proposed_term_from"], r["proposed_term_to"] = r.get("in_effect_from"), r.get("in_effect_to")
            r["in_effect_from"] = r["in_effect_to"] = None
        out.append(r)
    out.sort(key=lambda r: (order[r["status"]], r.get("state") or "", r.get("town") or ""))
    return out


def ledger_csv(rows):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(LEDGER_COLS)
    for r in rows:
        w.writerow([" | ".join(abs_url(u) for u in (r.get("sources") or [])) if c == "sources" else (r.get(c) or "") for c in LEDGER_COLS])
    return out.getvalue()


def ledger_date(value, missing="Not found"):
    return fmt_date(value) if value else missing


POSTED_LETTERS = set()  # decision letters we hold only as the Town Clerk's posting (filled by Ctx from ag_decisions.json)


def ledger_source_name(url):
    """What a source is, from its address: the letter, the warrant, an agenda, a news report, or the site's name."""
    u = url.lower()
    if url in POSTED_LETTERS:
        return "Town Clerk’s posting of the Attorney General decision"
    if "massago.hylandcloud" in u or "/letters/" in u or "ago%20" in u or "ago " in u:
        return "Attorney General letter"
    if "warrant" in u:
        return "Warrant"
    if re.search(r"agenda|opengov\.sos\.ri\.gov|legistar|civicclerk|granicus|boarddocs|novusagenda|meeting", u):
        return "Agenda"
    if re.search(r"masslive|yahoo|news|gazette|telegram|globe|patch\.com|wbur|wwlp|reporter|chronicle|herald|times", u):
        return "News report"
    if re.search(r"documentcenter|civicalerts|bylaw|ordinance|ecode360", u):
        return "Town document"
    host = re.sub(r"^www\.", "", urlparse(url).netloc)
    return host or "Source"


def ledger_sources_html(urls):
    seen = Counter()
    out = []
    for u in urls:
        name = ledger_source_name(u)
        seen[name] += 1
        label = f"{name} {seen[name]}" if seen[name] > 1 else name
        out.append(f'<a href="{e(u)}" rel="nofollow noopener" target="_blank">{e(label)}</a>')
    return ", ".join(out)


def smart_quotes(text):
    """Curly quotes for display: "word" becomes “word” and it's becomes it’s."""
    if not text:
        return text or ""
    out = re.sub(r'(^|[\s(\[\u2014\u2013/-])"', "\\1\u201c", text)
    out = out.replace('"', "\u201d")
    out = re.sub(r"(^|[\s(\[\u2014\u2013/-])'", "\\1\u2018", out)
    return out.replace("'", "\u2019")


def abs_url(url):
    return BASE_URL + url if url and url.startswith("/") else (url or "")


def source_dates(ctx):
    """{document url: meeting date} from the agendas we hold and the Attorney General's letters, to label sources."""
    cache = ctx.__dict__.get("_source_dates")
    if cache is None:
        cache = {}
        for path in sorted((DATA / "search").glob("*/*.jsonl")):
            for line in path.open():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("meeting_date"):
                    for k in ("url", "source_url"):
                        if row.get(k):
                            cache.setdefault(row[k], row["meeting_date"][:10])
        for r in ctx.ag:
            if r.get("letter_url") and len(r.get("decision_date") or "") == 10:
                cache.setdefault(abs_url(r["letter_url"]), r["decision_date"])
        ctx.__dict__["_source_dates"] = cache
    return cache


def ledger_sources_html_dated(ctx, urls):
    """"Agenda, Oct 5, 2026; Warrant, Oct 17, 2026; News report": each source named, with its date when we hold it."""
    dates = source_dates(ctx)
    seen = Counter()
    out = []
    for u in urls:
        u = abs_url(u)
        name = ledger_source_name(u)
        day = dates.get(u)
        label = f"{name}, {fmt_date(day)}" if day else name
        seen[label] += 1
        if seen[label] > 1:
            label += f" ({seen[label]})"
        out.append(f'<li><a href="{e(u)}" rel="nofollow noopener" target="_blank">{e(label)}</a></li>')
    return f'<ul class="ledger-srcs" aria-label="Sources">{"".join(out)}</ul>' if out else ""


def term_text(start, end):
    return (fmt_date(start) if start else "From adoption") + (f" to {fmt_date(end)}" if end else "")


def build_data_center_ledger(ctx):
    rows = ledger_rows(ctx)
    if not rows:
        return None
    counts = Counter(r["status"] for r in rows)
    label = dict(LEDGER_STATUS)
    tally = "; ".join(f"{counts[k]} {label[k].lower()}" for k, _ in LEDGER_STATUS if counts.get(k))
    generated = fmt_date((json.loads((DATA / "data_center_ledger.json").read_text()).get("generated") or date.today().isoformat())[:10])
    status_opts = "".join(f'<option value="{e(k)}">{e(v)}</option>' for k, v in LEDGER_STATUS if counts.get(k))
    body_rows = []
    ids = Counter()
    for r in rows:
        town = r.get("town") or ""
        st = r.get("state") or "MA"
        rid = "dc-" + slugify(f"{st}-{town}-{r.get('measure') or 'measure'}")
        ids[rid] += 1
        if ids[rid] > 1:
            rid += f"-{ids[rid]}"
        ag = ""
        ag_plain = ""
        if r.get("ag_decision"):
            bits = ([fmt_date(r["ag_decision_date"]) + (f" ({r['ag_decision_date_note']})" if r.get("ag_decision_date_note") else "")]
                    if r.get("ag_decision_date") else []) + ([f"case {r['ag_case_number']}"] if r.get("ag_case_number") else [])
            ag_plain = first_up(r["ag_decision"]) + (f", {', '.join(bits)}" if bits else "")
            ag = e(ag_plain)
        elif st == "MA":
            ag = "None yet"
        else:
            ag = "No state review"
        # A measure still proposed prints the dates it has and stops; one that passed prints every step.
        pairs = []
        if r["status"] in ("proposed", "withdrawn", "reported"):
            pairs.append(("Proposed", ledger_date(r.get("proposed_date"), "Date not found")))
            if r.get("proposed_term_from") or r.get("proposed_term_to"):
                pairs.append(("Proposed term", term_text(r.get("proposed_term_from"), r.get("proposed_term_to"))))
        else:
            if r.get("proposed_date"):
                pairs.append(("Proposed", fmt_date(r["proposed_date"])))
            pairs.append(("Adopted", ledger_date(r.get("adopted_date"))))
            pairs.append(("Attorney General", ag))
            if r["status"] == "in effect":
                if r.get("in_effect_from"):
                    pairs.append(("In effect", term_text(r["in_effect_from"], r.get("in_effect_to"))
                                  + ("" if r.get("in_effect_to") else ", no end date in the record")))
                else:
                    pairs.append(("In effect", "Yes (start date not found)"))
                if r.get("proposed_term_to"):
                    pairs.append(("Proposed extension", f"to {fmt_date(r['proposed_term_to'])}"))
            elif r["status"] == "expired":
                pairs.append(("In effect", term_text(r.get("in_effect_from"), r.get("in_effect_to")) if r.get("in_effect_to")
                              else "Ended; dates not found"))
            elif r.get("proposed_term_from") or r.get("proposed_term_to"):
                pairs.append(("Proposed term", term_text(r.get("proposed_term_from"), r.get("proposed_term_to"))))
        level, _, note = (r.get("confidence") or "").partition(":")
        level = level.strip()
        if level:
            pairs.append(("How sure", e(first_up(level))))
        dates_html = "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in pairs)
        srcs = ledger_sources_html_dated(ctx, r.get("sources") or [])
        why = (f'<details class="ledger-why"><summary>Why we rate it {e(level)}</summary><p>{e(smart_quotes(first_up(note.strip())))}</p></details>'
               if note.strip() else "")
        search = " ".join(filter(None, [town, r.get("county") or "", f"{r['county']} County" if r.get("county") else "",
                                        STATE_NAMES.get(st, st), st, r.get("measure") or "", r.get("body") or "",
                                        label[r["status"]], r.get("summary") or ""]))
        cite_dates = "; ".join(x for x in [
            f"proposed {fmt_date(r['proposed_date'])}" if r.get("proposed_date") else "",
            f"adopted {fmt_date(r['adopted_date'])}" if r.get("adopted_date") else "",
            f"Attorney General {ag_plain[:1].lower()}{ag_plain[1:]}" if ag_plain else "",
            f"in effect {term_text(r['in_effect_from'], r.get('in_effect_to'))}" if r.get("in_effect_from") else "",
            f"proposed term {term_text(r.get('proposed_term_from'), r.get('proposed_term_to'))}"
            if (r.get("proposed_term_from") or r.get("proposed_term_to")) and r["status"] != "in effect" else "",
            f"proposed extension to {fmt_date(r['proposed_term_to'])}" if r["status"] == "in effect" and r.get("proposed_term_to") else "",
        ] if x)
        citation = (f"{town}, {st}: {r.get('measure') or 'measure'} on data centers, {label[r['status']].lower()}"
                    + (f" ({cite_dates})" if cite_dates else "") + f". {smart_quotes(r.get('summary') or '')} "
                    f"Sources: {' | '.join(abs_url(u) for u in (r.get('sources') or []))}. "
                    f"{SITE_NAME} data-center ledger, {BASE_URL}/attorney-general/data-centers#{rid}, checked {generated}.")
        cite_btn = f'<button type="button" class="link-btn cite" data-copy="{e(citation)}" hidden>Copy citation</button>'
        # the next meeting with a data-center item in this town, from the same agendas as Coming up
        nxt = next((m for m in upcoming_meetings(ctx, f"{st}:{town}")
                    if any("data_center" in (en.get("topics") or []) for en in m["lines"].values())), None)
        if nxt and r["status"] in ("proposed", "adopted", "reported", "in effect"):
            pairs.insert(0, ("Next on an agenda", f'<a href="/m/{nxt["id"][2:]}">{e(meeting_board(nxt))}, {e(day_label(nxt["date"], ctx))}</a>'))
        # the group heading names the status, so the row's key is the date that matters for it
        key = {"in effect": f"To {fmt_date(r['in_effect_to'])}" if r.get("in_effect_to") else "No end date",
               "expired": f"Ended {fmt_date(r['in_effect_to'])}" if r.get("in_effect_to") else "Ended",
               "adopted": fmt_date(r["adopted_date"]) if r.get("adopted_date") else "Date not found",
               "proposed": fmt_date(r["proposed_date"]) if r.get("proposed_date") else "Date not found",
               "reported": "In the press"}.get(r["status"], label[r["status"]])
        if nxt and r["status"] in ("proposed", "adopted", "reported"):
            key = f"On the agenda {short_day(nxt['date'])}"
        place = town + ("" if st == "MA" else f", {st}")
        where = (f"{r['county']} County" if r.get("county") else "") + (f", {STATE_NAMES.get(st, st)}" if st != "MA" else "")
        more = f' <a href="{town_path(st, town)}">Everything about {e(town)}</a>' if f"{st}:{town}" in ctx.town_by_id else ""
        lead_pairs = [(k, e(v)) for k, v in (("Where", where), ("Decided by", r.get("body") or "")) if v]
        dates_html = "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in lead_pairs) + dates_html
        body = (f'<dl class="ledger-dates">{dates_html}</dl>{why}'
                f'<p>{e(smart_quotes(r.get("summary") or ""))}</p>'
                f'{srcs}<p class="rec-links">{cite_btn}{more}</p>')
        body_rows.append((r["status"], rec_li(e(place), e(first_up(r.get("measure") or "")), e(key), body,
                                              f' data-search="{e(search)}" data-status="{e(r["status"])}"', rid)))
    body = f"""
<div class="wrap">
{ag_nav("/attorney-general/data-centers")}
<h1 id="ledger-title">Data-center ledger</h1>
<p class="lead">Every town and city with a data-center moratorium or ban, proposed, in effect or ended: {plural(len(rows), 'measure')} in {len({(r.get('state'), r.get('town')) for r in rows})} places. Tap one for its dates and sources.</p>
{ag_checked(ctx)}
<form class="filterbar" data-list-filter data-noun="measures">
  <label>Status<select data-status><option value="">All</option>{status_opts}</select></label>
  <label>Town, county, state or words<input type="search" data-search autocomplete="off"></label>
  <p class="count" data-count aria-live="polite"></p>
</form>
<div class="rec-list" id="ledger">{"".join(
        f'<section class="rec-group" data-status-group="{e(k)}"><h2 class="rec-head">{e(v)} <span class="sub-count">{plural(counts[k], "measure")}</span></h2>'
        f'<ul class="recs" data-filter-list>{"".join(li for s, li in body_rows if s == k)}</ul></section>'
        for k, v in LEDGER_STATUS if counts.get(k))}</div>
<p class="muted" data-empty hidden>No measure matches.</p>
<p class="action-row"><a href="/attorney-general/data-centers.csv" download>Download the ledger (CSV)</a></p>
<p class="form-note">A Massachusetts town can pause data centers: state law protects solar and battery storage, not data centers. The Attorney General approved the moratoriums in {ag_letter_links(ctx, ("Shutesbury", "Templeton", "Gill"), "data center")}. Once the Attorney General approves a town’s moratorium and the town posts it, it counts from the Town Meeting vote (G.L. c. 40A, § 5); a city’s counts from the council vote. Each runs to the end date it names. Dates come from the warrant, the decision letter and the bylaw; a date we could not find in those reads “Not found”.</p>
</div>
"""
    write("attorney-general/data-centers.csv", ledger_csv(rows))
    return page(ctx, f"Data-center moratoriums and bans, town by town | {SITE_NAME}",
                f"{len(rows)} data-center moratoriums and bans in Massachusetts and nearby states, each with the date it was "
                "proposed, adopted, approved and took effect, and a link to every source. With a CSV.",
                body, "/attorney-general/data-centers")


COMING_TABS = [("/upcoming", "By date"), ("/trending", "Biggest stories")]


def tabs(items, current, label):
    """One row of tabs inside a page: the current one is plain text, underlined."""
    return (f'<nav class="tabs" aria-label="{e(label)}"><ul>' + "".join(
        f'<li><span aria-current="page">{e(t)}</span></li>' if href == current else f'<li><a href="{href}">{e(t)}</a></li>'
        for href, t in items) + "</ul></nav>")


def site_checked(ctx):
    """"Checked Oct 17, 9:15 am from the agendas towns post online": when the morning's reading finished."""
    when = et_when(ctx.hits_doc.get("generated") or "")
    return f'<p class="checked">Checked {e(when)} from the agendas towns post online.</p>' if when else ""


def ag_nav(current):
    ledger = (DATA / "data_center_ledger.json").exists()
    crumbs = "" if current == "/attorney-general" else (
        '<nav class="crumbs" aria-label="Breadcrumb"><ol><li><a href="/attorney-general">Rulings</a></li>'
        f'<li><span aria-current="page">{e(dict(AG_PAGES).get(current, ""))}</span></li></ol></nav>')
    return crumbs + '<nav class="tabs" aria-label="Rulings pages"><ul>' + "".join(
        f'<li>{"<span aria-current=\"page\">" + e(label) + "</span>" if href == current else f"<a href={chr(34)}{href}{chr(34)}>{e(label)}</a>"}</li>'
        for href, label in AG_PAGES if ledger or not href.endswith("/data-centers")) + "</ul></nav>"


def city_words_count(ag):
    """"1 city ordinance adopted and 2 proposed": city items by what happened to them."""
    rows = [r for r in ag if r.get("record_type") == "city_ordinance"]
    done = [r for r in rows if not (r.get("outcome") or "").startswith("proposed")]
    prop = len(rows) - len(done)
    return (f"{plural(len(done), 'city ordinance')} adopted" + (f" and {prop} proposed" if prop else "")) if done else f"{plural(prop, 'city ordinance')} proposed"


def ag_checked(ctx):
    """"Checked Oct 10 from the Attorney General’s decision letters": when the rulings data was last gone over."""
    when = ctx.tracker.get("generated") or ""
    return f'<p class="checked">Checked {fmt_date(when)} from the Attorney General’s decision letters and the towns’ postings.</p>' if when else ""


def build_ag(ctx):
    n = ag_numbers(ctx)
    ag, dec, rec = n["ag"], n["dec"], n["rec"]
    dates = n["dates"]

    def counts(rows):
        c = Counter(r["outcome"] for r in rows)
        return c.get("approved", 0), c.get("approved in part", 0), c.get("disapproved", 0), len(rows)

    def examples(rows, k=3):
        latest = sorted(rows, key=lambda r: r["decision_date"], reverse=True)
        seen, out = set(), []
        for r in latest:
            t = ag_town(r["town"])
            if t not in seen:
                seen.add(t)
                out.append(ctx.town_link("MA", t))
            if len(out) == k:
                break
        return ", ".join(out)

    zr = [r for r in dec if r.get("bylaw_type") == "zoning regulation"]
    zp = [r for r in dec if r.get("bylaw_type") == "zoning prohibition"]
    gl = [r for r in dec if (r.get("bylaw_type") or "").startswith("general bylaw")]
    # a ban on stand-alone or principal-use battery storage, whatever kind of article carried it
    sb = [r for r in dec if "stand-alone battery storage ban" in (r.get("provisions") or [])]
    sb_struck = [r for r in sb if r["outcome"] in ("disapproved", "approved in part")]
    sb_ok = [r for r in sb if r["outcome"] == "approved"]
    cp = [r for r in dec if r.get("bylaw_type") == "consolidated permit bylaw"]
    part = [r for r in dec if r["outcome"] == "approved in part"]
    herb = [r for r in part if re.search(r"herbicid|pesticid", r.get("summary", "") + " " + r.get("legal_basis", ""), re.I)]
    dc = [r for r in ag if "data cent" in r.get("summary", "").lower()]

    def ratio(rows):
        a, p, d, k = counts(rows)
        return f"{a} approved, {p} in part, {d} disapproved (of {k})"

    patterns = [
        ("Moratorium on solar or battery storage, of any length or area, since Tracer Lane II (June 2, 2022)",
         "Disapproved", f"{rec['disapproved']} of {rec['total']} ruled on, in {plural(rec['towns'], 'town')}", examples(rec["rows"])),
        ("Zoning that sets rules for solar or battery storage: size tiers, districts, special permits, site plan review, setbacks",
         "Approved, often with some parts struck", ratio(zr), examples(zr)),
        ("A ban on stand-alone or principal-use battery storage, in a zoning regulation or prohibition article",
         "Struck every time since March 2023", f"{len(sb_struck)} struck, {len(sb_ok)} approved (of {len(sb)})"
         + (f"; the approval was {', '.join(ag_town(r['town']) + ' on ' + fmt_date(r['decision_date']) for r in sb_ok)}" if sb_ok else ""),
         examples(sb_struck)),
        ("Licensing or another general (non-zoning) bylaw",
         "Disapproved: it has to be adopted as zoning", ratio(gl), examples(gl)),
        ("Bans on weed killers or pesticides at solar or battery storage sites",
         "Struck: state pesticide law (G.L. c. 132B) overrides town rules", f"In {len(herb)} of {len(part)} partial approvals", examples(herb)),
        ("A bylaw for the state’s new clean-energy permit (225 CMR 29.00)", "Approved", ratio(cp), examples(cp)),
        ("Data-center moratorium", "Approved: data centers aren’t protected the way solar is",
         "Shutesbury, Templeton and Gill, all in 2026", examples(dc)),
    ]
    pattern_rows = "".join(
        f"<tr><th scope='row'>{e(p)}</th><td data-label='Result'><span class='badge'>{e(res)}</span></td><td data-label='Count'>{e(cnt)}</td><td data-label='Recent examples'>{ex}</td></tr>"
        for p, res, cnt, ex in patterns)
    all_n = rec["total"]
    body = f"""
<div class="wrap">
{ag_nav("/attorney-general")}
<h1 id="ag-title">What a town can do</h1>
<p>The Massachusetts Attorney General reviews every town bylaw before it takes effect: rules for solar and battery storage pass, pauses and bans on them almost never do, and pauses on data centers do.</p>
{ag_checked(ctx)}
<ul class="answers">
  <li class="answer"><b>A moratorium on solar or battery storage</b><span>Disapproved every time since June 2022: {rec['disapproved']} of {all_n}, in {plural(rec['towns'], 'town')}.</span><a href="/attorney-general/rulings?bylaw=moratorium&amp;outcome=disapproved">See them</a></li>
  <li class="answer"><b>Zoning rules for solar or battery storage</b><span>Approved {n['ruled_ok']} times out of {n['ruled']}: {n['ruled_full']} in full and {n['ruled_part']} with some parts struck.</span><a href="/attorney-general/rulings?bylaw=zoning+regulation">See them</a></li>
  <li class="answer"><b>A moratorium or ban on data centers</b><span>Approved: moratoriums in Shutesbury, Templeton and Gill (where the battery-storage half of the same article was struck), and Shutesbury’s ban in every district. State law doesn’t protect data centers.</span><a href="/attorney-general/data-centers">Data-center ledger</a></li>
  <li class="answer"><b>New in 2026</b><span>The state’s highest court ruled in Sunpin (Jul 14, 2026) that a town may deny a special permit for a protected solar project only when necessary to protect public health, safety or welfare. Since Oct 1, 2026, every town must take consolidated permit applications for small clean-energy projects and decide them within 12 months, or the project is approved.</span><a href="/attorney-general/law">State law</a></li>
</ul>
<p class="small">{plural(len(dec), 'ruling')} in {plural(n['letters'], 'case')} to {plural(n['towns'], 'town')}, letters dated {fmt_date(dates[0]) if dates else ''} to {fmt_date(dates[-1]) if dates else ''}; plus {plural(n['rt'].get('court_ruling', 0), 'court ruling')}, {city_words_count(ag)} and {plural(n['rt'].get('pending_ag_review', 0), 'bylaw')} awaiting a decision.</p>
<h2 id="survives-title">How the Attorney General has ruled, by kind of bylaw</h2>
<div class="table-wrap"><table class="stack"><thead><tr><th scope="col">Kind of bylaw</th><th scope="col">Result</th><th scope="col">Count</th><th scope="col">Recent examples</th></tr></thead><tbody>{pattern_rows}</tbody></table></div>
<p class="small">{e(n['also'])} The three data-center letters are in the rulings list too: Shutesbury’s (case 12047, Jan 20, 2026) and Templeton’s (case 12294, decided between Sep 14 and Sep 22, 2026) as the towns posted them, and Gill’s (case 12422, Sep 24, 2026), which struck the battery-storage half of the same article.</p>
<h2 id="why-title">Why</h2>
<p>The Attorney General reviews every town bylaw (G.L. c. 40, § 32); one the office doesn’t act on in time counts as approved. Once a zoning bylaw is approved and posted, it takes effect as of the Town Meeting vote (G.L. c. 40A, § 5). City ordinances don’t go to the Attorney General. {LAW_SOLAR} Since Tracer Lane II, the Attorney General judges what a bylaw is for against how much it burdens solar, and many approvals warn that using a bylaw to deny a project <q>would run a serious risk of violating</q> § 3.</p>
<p>{LAW_BATTERY}</p>
<p>The Attorney General approved data-center moratoriums in Shutesbury, Templeton and Gill, because state law doesn’t protect data centers the way it protects solar; the letters are in <a href="/attorney-general/rulings">the rulings list</a>. Missing or out of date? <a href="/contact">Send a correction</a>.</p>
<details class="disclose"><summary>Words on this page</summary>
<p class="terms"><dfn>Tracer Lane II</dfn>: the 2022 ruling by the state’s highest court that a town can’t use zoning to ban solar. <dfn>G.L. c. 40A, § 3</dfn>: the state zoning law’s solar clause; a town can’t prohibit solar or restrict it unreasonably, except where necessary to protect public health, safety or welfare. <dfn>225 CMR 29.00</dfn>: the state’s rules, final in February 2026, for permitting small clean-energy projects with one consolidated local permit. <dfn>Land Court</dfn>: a state trial court for land disputes; its rulings carry less weight than the highest court’s.</p>
</details>
</div>
"""
    return page(ctx, f"Massachusetts Attorney General rulings on bylaws | {SITE_NAME}",
                f"Since Tracer Lane II the Attorney General has disapproved {rec['disapproved']} of {all_n} town moratoriums on solar or "
                f"battery storage and approved {n['ruled_ok']} of {n['ruled']} zoning bylaws.",
                body, "/attorney-general")


def build_ag_rulings(ctx):
    n = ag_numbers(ctx)
    ag = n["ag"]

    def opts(values):
        return "".join(f'<option value="{e(v)}">{e(first_up(v))}</option>' for v in values)

    outcomes = [o for o, _ in Counter(r.get("outcome") for r in ag).most_common()]
    bylaws = [b for b, _ in Counter(r.get("bylaw_type") for r in ag).most_common()]
    techs = [t for t, _ in Counter(r.get("technology") for r in ag).most_common()]
    # the Attorney General's own decisions (and the bylaws awaiting one) in the table; court rulings and city
    # ordinances, which the Attorney General does not review, in their own table under it
    decisions = [r for r in ag if r.get("record_type") in ("ag_decision", "pending_ag_review")]
    context = [r for r in ag if r.get("record_type") not in ("ag_decision", "pending_ag_review")]
    outcomes = [o for o, _ in Counter(r.get("outcome") for r in decisions).most_common()]
    bylaws = [b for b, _ in Counter(r.get("bylaw_type") for r in decisions).most_common() if b]
    techs = [t for t, _ in Counter(r.get("technology") for r in decisions).most_common() if t]
    years = sorted({(r.get("decision_date") or "")[:4] for r in decisions if r.get("decision_date")}, reverse=True)
    counties = sorted({r.get("county") for r in decisions if r.get("county")})
    # each row's line in rulings.csv (same order as ag_csv), so the download can follow the filters
    for i, r in enumerate(sorted(ag, key=lambda r: r.get("decision_date") or "", reverse=True)):
        r["_csv"] = i
    body = f"""
<div class="wrap">
{ag_nav("/attorney-general/rulings")}
<h1 id="ag-title">Every ruling</h1>
<p class="lead">Every decision the Massachusetts Attorney General has made on a town’s solar, battery storage or data-center bylaw since 2022, newest first. Tap one for the letter.</p>
<p class="checked">{plural(len(n["dec"]), "ruling")} in {plural(n["letters"], "case")} to {plural(n["towns"], "town")}{f', {fmt_date(n["dates"][0])} to {fmt_date(n["dates"][-1])}' if n["dates"] else ""}. A case can have more than one letter, and Gill’s one letter rules on two bylaws. {plural(sum(1 for r in ag if r.get("record_type") == "pending_ag_review"), "bylaw")} awaiting a decision is listed at the end.</p>
{ag_checked(ctx)}
<details class="filter-box"><summary>Filter the rulings</summary>
<div class="filterbar" data-filters="ag-ledger">
  <label>Outcome<select data-key="outcome"><option value="">All</option>{opts(outcomes)}</select></label>
  <label>Kind of bylaw<select data-key="bylaw"><option value="">All</option>{opts(bylaws)}</select></label>
  <label>Technology<select data-key="tech"><option value="">All</option>{opts(techs)}</select></label>
  <label>County<select data-key="county"><option value="">All</option>{opts(counties)}</select></label>
  <label>Year<select data-key="year"><option value="">All</option>{opts(years)}</select></label>
  <label>Words<input type="search" data-search></label>
</div>
</details>
<p class="results-head" data-count-for="ag-ledger" aria-live="polite"></p>
{ag_table(ctx, decisions, table_id='ag-ledger', filters=True, by_year=True)}
<p class="action-row"><a href="/attorney-general/rulings.csv" download data-csv-for="ag-ledger">Download everything as a CSV ({len(ag)} rows: {len(n["dec"])} rulings, {n["rt"].get("court_ruling", 0)} court rulings, {n["rt"].get("city_ordinance", 0)} city items, {n["rt"].get("pending_ag_review", 0)} awaiting a decision)</a></p>
<h2 id="ag-context-title">Court rulings and city ordinances</h2>
<p>For context: the courts’ rulings on these bylaws, and what cities (which adopt ordinances without Attorney General review) have done.</p>
{ag_table(ctx, context, table_id='ag-context', filters=True, group='ag-ledger')}
</div>
"""
    write("attorney-general/rulings.csv", ag_csv(ag))
    return page(ctx, f"Every Attorney General ruling on solar and battery bylaws | {SITE_NAME}",
                f"All {n['letters']} Massachusetts Attorney General decisions on town solar, battery storage and data-center bylaws since 2022, "
                "with a link to each letter, plus the court rulings around them.",
                body, "/attorney-general/rulings")


def build_ag_actions(ctx):
    n = ag_numbers(ctx)
    items = ctx.tracker.get("items", [])
    counties = sorted({i.get("county", "") for i in items if i.get("county")})
    county_opts = "".join(f'<option value="{e(c)}">{e(c)}</option>' for c in counties)
    verified = fmt_date(ctx.tracker.get("generated", date.today().isoformat()))
    body = f"""
<div class="wrap">
{ag_nav("/attorney-general/town-actions")}
<h1 id="ag-title">Town actions</h1>
<p class="lead">What towns and cities have done about battery storage and solar: moratoriums, special acts, zoning bylaws and permit rules. Tap one for its sources.</p>
{ag_checked(ctx)}
<details class="filter-box"><summary>Filter the actions</summary>
<div class="filterbar">
  <label>Status<select id="f-status"><option value="">All</option><option value="pending">Pending</option><option value="active">In effect or adopted</option><option value="cleared">Not in effect</option><option value="info">Permit rules</option></select></label>
  <label>Topic<select id="f-topic"><option value="">All</option><option value="battery">Battery storage</option><option value="solar">Solar</option></select></label>
  <label>County<select id="f-county"><option value="">All</option>{county_opts}</select></label>
  <label>Words<input id="f-search" type="search"></label>
</div>
</details>
<p class="results-head" id="f-count" aria-live="polite"></p>
{tracker_table(ctx, items, "tracker-table")}
<p class="action-row"><a href="/attorney-general/town-actions.csv" download>Download the table (CSV)</a></p>
</div>
"""
    write("attorney-general/town-actions.csv", actions_csv(items))
    return page(ctx, f"Town and city actions on battery storage and solar | {SITE_NAME}",
                f"{len(items)} Massachusetts town and city actions on battery storage and solar: moratoriums, special acts, "
                "zoning bylaws and permit rules, each with a link to its source.",
                body, "/attorney-general/town-actions")


def build_ag_law(ctx):
    n = ag_numbers(ctx)
    dec = n["dec"]

    def counts(rows):
        c = Counter(r["outcome"] for r in rows)
        return c.get("approved", 0), c.get("approved in part", 0), c.get("disapproved", 0), len(rows)

    def count_cells(a, p, d, k):
        cells = (("Approved", a), ("In part", p), ("Disapproved", d), ("Other", k - a - p - d), ("Total", k))
        return "".join(f"<td class='num' data-label='{label}'>{v}</td>" for label, v in cells)

    dec = [r for r in dec if r.get("technology") != "data center"]  # data-center moratoriums have their own page
    types = Counter(r.get("bylaw_type") for r in dec)
    type_rows = "".join(
        f"<tr><th scope='row'>{e(first_up(t))}</th>{count_cells(a, p, d, k)}</tr>"
        for t, _ in types.most_common()
        for a, p, d, k in [counts([r for r in dec if r.get("bylaw_type") == t])])
    year_rows = "".join(
        f"<tr><th scope='row'>{y}</th>{count_cells(a, p, d, k)}</tr>"
        for y in sorted({r["decision_date"][:4] for r in dec})
        for a, p, d, k in [counts([r for r in dec if r["decision_date"][:4] == y])])
    cnt_head = ('<thead><tr><th scope="col">{}</th><th scope="col" class="num">Approved</th><th scope="col" class="num">In part</th>'
                '<th scope="col" class="num">Disapproved</th><th scope="col" class="num">Other</th><th scope="col" class="num">Total</th></tr></thead>')
    body = f"""
<div class="wrap narrow">
{ag_nav("/attorney-general/law")}
<h1 id="ag-title">State law</h1>
<p class="lead">{LAW_SOLAR}</p>
{ag_checked(ctx)}
<p>{LAW_BATTERY}</p>
<h2 id="timeline-title">What the courts and the Legislature have said, in date order</h2>
<p class="section-lead">Since October 1, 2026, every Massachusetts city and town has had to accept consolidated permit applications for small clean-energy projects and decide them within 12 months.</p>
{framework_list(ctx.tracker.get('framework', []))}
<h2 id="bytype-title">Attorney General rulings on solar and battery-storage bylaws, by kind and by year</h2>
<p class="small">{plural(len(dec), 'ruling')}. Data-center moratoriums are counted on <a href="/attorney-general/data-centers">the data-center ledger</a>.</p>
<div class="cols">
  <div class="table-wrap" tabindex="0" role="region" aria-label="Outcomes by kind of bylaw"><table class="stack counts"><caption>By kind of bylaw</caption>{cnt_head.format('Kind of bylaw')}<tbody>{type_rows}</tbody></table></div>
  <div class="table-wrap" tabindex="0" role="region" aria-label="Outcomes by year"><table class="stack counts"><caption>By year</caption>{cnt_head.format('Year')}<tbody>{year_rows}</tbody></table></div>
</div>
</div>
"""
    return page(ctx, f"State law and court rulings on solar and battery storage | {SITE_NAME}",
                "Massachusetts law on solar and battery storage: G.L. c. 40A § 3, Tracer Lane II, the Land Court's battery "
                "rulings and the 2024 Climate Act permit.",
                body, "/attorney-general/law")


# ---------------------------------------------------------------- for teams (/teams) and prices (/pricing)
# /teams sells the team plan to companies with real items from today's data; /pricing states the two offers.
# The Stripe checkout (site/api/checkout.js, site/pricing.js) stays off until its keys are set; until then the
# plan button stays grey and the page offers a free trial through the contact form.

TEAM_PRICE_YEAR = 349  # a month, billed yearly; keep in step with site/api/checkout.js
TEAM_PRICE_MONTH = 399
TEAM_TOPICS = ("data_center", "battery_storage", "solar", "moratorium")


_EXCERPT_BREAK = re.compile(r"\s(?=(?:[IVXL]{1,5}|\d{1,2}|[A-Z])\.\s+[A-Z])|\s[-–]\s|\s?\b\d{1,3} of \d{1,3}\b\s")
_EXCERPT_KEY = re.compile(r"data cent|moratori|battery|energy storage|solar|tower|wireless|zoning|40B|comprehensive permit|wetland|bylaw|ordinance", re.I)


def clean_excerpt(text, limit=200):
    """The one agenda line that matched, cut at the agenda's own numbering so a card shows one item, not the page around it."""
    text = " ".join((text or "").split())
    parts = [p.strip(" .;,-") for p in _EXCERPT_BREAK.split(text) if len(p.strip()) > 12]
    pick = next((p for p in parts if _EXCERPT_KEY.search(p)), parts[0] if parts else text)
    pick = re.sub(r"^(?:[IVXL]{1,5}|\d{1,2}|[A-Z])\.\s+", "", pick)
    if len(pick) > limit:
        pick = pick[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    elif pick and pick[-1] not in ".?!…":
        pick += "."
    return pick


def team_examples(ctx, n=3):
    """Up to n agenda items ahead, on the siting topics, from different states, posted well before the meeting."""
    rows = [h for h in ctx.hits if h.get("source") == "agenda" and (h.get("meeting_date") or "") >= ctx.today
            and set(h.get("topics") or ()) & set(TEAM_TOPICS) and h.get("snippet") and h.get("source_url")
            and not re.search(r"\.pdf|attachment|\bpage \d", h["snippet"], re.I) and len(clean_excerpt(h["snippet"])) >= 40
            and not re.search(r"[a-z]-\s", clean_excerpt(h["snippet"]))
            and (h.get("days_before_meeting") or 0) >= 3]
    rows.sort(key=lambda h: (min(TEAM_TOPICS.index(t) for t in h["topics"] if t in TEAM_TOPICS), h["meeting_date"]))
    picked, states = [], set()
    for h in rows:
        if h["state"] in states:
            continue
        picked.append(h)
        states.add(h["state"])
        if len(picked) == n:
            break
    return picked


def alert_card_html(ctx, h, channel="slack"):
    """One agenda item drawn the way it lands: in a channel (slack) or an inbox (email). Real data, our layout."""
    topic = next((t for t in TEAM_TOPICS if t in (h.get("topics") or ())), (h.get("topics") or ["zoning_amendment"])[0])
    snippet = clean_excerpt(h.get("snippet"))
    days = int(h.get("days_before_meeting") or 0)
    state = STATE_NAMES.get(h["state"], h["state"])
    where = "#siting-alerts" if channel == "slack" else "your inbox"
    icon = ('<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="1" y="1" width="18" height="18" rx="5" fill="#0b5d63"/>'
            '<path d="M5.5 7h6M5.5 10h8M5.5 13h4" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/></svg>')
    return f"""<article class="alert-card" aria-label="Sample alert">
  <div class="alert-card-top">{icon}<span><b>{e(SITE_NAME)}</b> in {where} · 7:05 AM</span></div>
  <div class="alert-card-body">
    <p class="tags"><span class="tag status">Before the vote</span><span class="tag t-{e(topic)}">{e(TOPIC_LABELS.get(topic, topic))}</span></p>
    <h3><a href="{town_path(h["state"], h["town"])}">{e(h["town"])}, {e(state)}: {e(board_label(h))}</a></h3>
    <p class="alert-meta">Meeting {fmt_date(h["meeting_date"])} · first seen {plural(days, "day")} before</p>
    <blockquote class="excerpt"><p>{e(snippet)}</p></blockquote>
    <p class="alert-foot"><a href="{e(h["source_url"])}" rel="nofollow noopener">Open the agenda</a><a href="{town_path(h["state"], h["town"])}">All items in {e(h["town"])}</a></p>
  </div>
</article>"""


def team_example_html(h):  # older markup, kept for any caller
    return f'<li>{alert_card_html(None, h)}</li>'


def team_numbers(ctx):
    places = sum(m for _, m, _ in ctx.coverage())
    ahead = [h for h in ctx.hits if (h.get("meeting_date") or "") >= ctx.today]
    lead = [h["days_before_meeting"] for h in ahead if h.get("days_before_meeting") is not None and h.get("source") == "agenda"]
    return places, ahead, (int(round(median(lead))) if lead else 0)


def stats_html(ctx):
    places, ahead, lead_days = team_numbers(ctx)
    cells = [(f"{places:,}", "towns, cities and counties read every morning"),
             (f"{len(ahead):,}", "items on agendas for meetings still ahead"),
             (plural(lead_days, "day"), "typical warning before the meeting"),
             (str(len(ctx.states)), "states: " + ", ".join(states_in_order(ctx)))]
    return '<ul class="stats">' + "".join(f'<li><span class="stat-n">{n}</span><span class="stat-l">{e(l)}</span></li>' for n, l in cells) + "</ul>"


def coverage_table(ctx):
    places, ahead, _ = team_numbers(ctx)
    by_state = Counter(h["state"] for h in ahead)
    rows = "".join(f'<tr><td><a href="/{st.lower()}">{e(STATE_NAMES.get(st, st))}</a></td><td class="num">{m:,}</td>'
                   f'<td class="num">{n:,}</td><td class="num">{by_state.get(st, 0):,}</td></tr>'
                   for st, m, n in sorted(ctx.coverage(), key=lambda r: STATE_ORDER.index(r[0]) if r[0] in STATE_ORDER else 99))
    return ('<div class="table-wrap"><table><thead><tr><th scope="col">State</th><th scope="col" class="num">Read daily</th>'
            '<th scope="col" class="num">Places listed</th><th scope="col" class="num">Items ahead</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


TEAM_FAQ = [
    ("Where do the items come from?",
     "From the agendas, warrants and packets that towns, cities and counties post on their own websites. We read them every morning and keep a link to each one, so every alert can be checked against the source."),
    ("How early do items show up?",
     "As soon as the town posts the agenda. Most boards post a few days to a few weeks ahead; each alert says how many days before the meeting we first saw it."),
    ("Who writes the plain-English line?",
     "A program writes it from the agenda text. The agenda's own words and the link sit right under it, so you never have to trust the summary alone."),
    ("What if a town we need isn't covered?",
     "Tell us which places matter to you. Coverage page lists every board we read and the ones we can't read yet, and trial customers get new places added first."),
    ("Can we get the data in our own system?",
     "Yes. Every plan can send items to a webhook, and the data feed delivers every item as a daily file or through an API."),
    ("How does the trial work?",
     "Two weeks, free, with no card. We set up your towns and topics with you and connect your Slack, Teams or email."),
]


def faq_html(items):
    return '<div class="faq">' + "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in items) + "</div>"


def cta_band(title, text, primary=("/contact#contact-form", "Start a free trial"), secondary=("/pricing", "See prices")):
    return f"""<section class="cta-band" aria-label="{e(title)}"><h2>{e(title)}</h2><p>{e(text)}</p>
<p class="actions"><a class="btn" href="{primary[0]}">{e(primary[1])}</a> <a class="btn quiet" href="{secondary[0]}">{e(secondary[1])}</a></p></section>"""


def build_teams(ctx):
    places, ahead, lead_days = team_numbers(ctx)
    states = join_and(STATE_NAMES.get(x, x) for x in states_in_order(ctx))
    picks = team_examples(ctx)
    cards = "".join(f"<li>{alert_card_html(ctx, h, channel='slack' if i % 2 == 0 else 'email')}</li>" for i, h in enumerate(picks))
    steps = [("Read", "Every morning we read the agendas, warrants and packets each town, city and county posts."),
             ("Match", "Items are matched to your towns and topics: moratoriums, data centers, battery storage, solar, zoning."),
             ("Alert", "Your team gets each item in Slack, Teams, email or by webhook, as it lands or as one morning digest."),
             ("Act", "Every alert carries the meeting date, the board, the agenda's words, a calendar file and the source link.")]
    who = [("Energy and data-center developers", "Hear about a moratorium or a bylaw change in a town on your map before it passes, not after."),
           ("Site selectors and land brokers", "Screen towns by what their boards are taking up right now, with a dated source for each item."),
           ("Land-use lawyers and consultants", "Track hearings for clients across dozens of boards, with the first-seen date on every item.")]
    body = f"""
<section class="hero" aria-labelledby="teams-title">
<div>
  <p class="eyebrow">For developers, site selectors and land-use counsel</p>
  <h1 id="teams-title">Know what a town will vote on before the meeting</h1>
  <p class="lead">{e(SITE_NAME)} reads the agendas of {places:,} towns, cities and counties in {e(states)} every morning. When a moratorium, zoning change or project hearing touches your work, your team hears about it in Slack, Teams or email, usually days before the vote.</p>
  <p class="actions" id="trial"><a class="btn big" href="/contact#contact-form">Start a free trial</a> <a class="btn quiet big" href="#examples">See real alerts</a></p>
  <p class="reassure">Two weeks free, no card. We set up your towns and topics with you.</p>
</div>
<div class="alert-stack">{alert_card_html(ctx, picks[0]) if picks else ""}</div>
</section>

<section class="section" aria-labelledby="cov-title">
  <div class="section-head"><h2 id="cov-title">Coverage, counted this morning</h2>
  <p>Numbers come from today's reading. Coverage is uneven: some places post agendas we can't read yet, and we list them.</p></div>
  {stats_html(ctx)}
  {coverage_table(ctx)}
  <p class="small"><a class="arrow-link" href="/how-it-works#coverage">Every board we read, and the gaps</a></p>
</section>

<section class="section" id="examples" aria-labelledby="ex-title">
  <div class="section-head"><h2 id="ex-title">What lands in your channel</h2>
  <p>Real items from agendas posted for meetings still ahead, shown the way your team would get them.</p></div>
  <ul class="cards three">{cards}</ul>
</section>

<section class="section" aria-labelledby="how-title">
  <div class="section-head"><h2 id="how-title">How it works</h2></div>
  <ol class="cards four">{"".join(f'<li class="card"><span class="step-n">{i}</span><h3>{e(t)}</h3><p>{e(d)}</p></li>' for i, (t, d) in enumerate(steps, 1))}</ol>
</section>

<section class="section" aria-labelledby="who-title">
  <div class="section-head"><h2 id="who-title">Who uses it</h2></div>
  <ul class="cards three">{"".join(f'<li class="card"><h3>{e(t)}</h3><p>{e(d)}</p></li>' for t, d in who)}</ul>
</section>

<section class="section" aria-labelledby="price-title">
  <div class="split">
    <div><h2 id="price-title" class="flush">One price for your whole company</h2>
    <p class="lead lead-sm">${TEAM_PRICE_YEAR} a month, billed yearly, with as many people as you like. Month to month it is ${TEAM_PRICE_MONTH}.</p>
    <p class="actions"><a class="btn" href="/pricing">Compare plans</a></p></div>
    <ul class="checks">
      <li>All towns, cities and counties we read, in every state we cover</li>
      <li>Alerts as they land or as one morning digest, in Slack, Teams, email or webhook</li>
      <li>A Monday look-ahead of the next two weeks</li>
      <li>Spreadsheet export of every item</li>
    </ul>
  </div>
</section>

<section class="section" aria-labelledby="faq-title">
  <div class="section-head"><h2 id="faq-title">Questions</h2></div>
  {faq_html(TEAM_FAQ)}
  {cta_band("See your towns in your channel this week", "Tell us the places and topics you watch. We set up a two-week trial and send the first alerts the next morning.")}
</section>
<p class="disclaimer">{e(SITE_NAME)} is an information service, not legal advice. Agenda text is quoted from public records; check the agenda before you act.</p>
"""
    return page(ctx, f"For teams | {SITE_NAME}",
                f"Town agenda items on moratoriums, data centers, battery storage, solar and zoning in {states}, "
                "sent to your team's Slack, Teams or email before the meeting.",
                body, "/teams")


def build_pricing(ctx):
    plans = [
        dict(name="Free", for_="For anyone following one town", price="$0", unit="", note="One town and the towns next to it, by email.",
             feats=["Every board and topic for one town and its neighbors", "Daily email alerts and a private page", "Calendar feed",
                    "Slack, Teams and more towns come with the Team plan"],
             cta=('<a class="btn quiet" href="/watch">Get free alerts</a>')),
        dict(name="Team", for_="For companies watching many towns", price=f"${TEAM_PRICE_YEAR}", unit="/month",
             note=f"Billed yearly. ${TEAM_PRICE_MONTH} a month, month to month.", featured=True,
             feats=["Every town, city and county we read, in every state", "All topics, with alerts as they land or a morning digest",
                    "Slack, Microsoft Teams, email and webhook", "Monday look-ahead of the next two weeks", "Spreadsheet export", "As many people as you like"],
             cta=('<a class="btn" href="/contact#contact-form">Start a free trial</a>'
                  '<button class="btn quiet ghost" type="button" data-plan="siting_desk" disabled>Pay by card soon</button>')),
        dict(name="Data feed", for_="For platforms and research teams", price="Custom", unit="", note="Priced by volume and states.",
             feats=["Every item as a daily file or through an API", "First-seen time, board, meeting date and source link", "History back to the first day we read each place", "Support for your schema"],
             cta='<a class="btn quiet" href="/contact#contact-form">Talk to us</a>', id_="feed"),
    ]
    cards = ""
    for pl in plans:
        badge = '<span class="plan-badge">Most teams choose this</span>' if pl.get("featured") else ""
        cards += f"""<li class="plan{' featured' if pl.get('featured') else ''}"{f' id="{pl["id_"]}"' if pl.get('id_') else ''}>{badge}
  <h2>{e(pl["name"])}</h2><p class="plan-for">{e(pl["for_"])}</p>
  <p class="plan-price">{e(pl["price"])}<small>{e(pl["unit"])}</small></p><p class="plan-note">{e(pl["note"])}</p>
  <ul class="checks">{"".join(f"<li>{e(f)}</li>" for f in pl["feats"])}</ul>
  <p class="actions">{pl["cta"]}</p></li>"""
    faq = [("What does the free plan leave out?", "Slack, Microsoft Teams and webhooks, the Monday look-ahead, spreadsheet export, "
            "and towns beyond one area. Those come with the Team plan."),
           ("Is there a free trial?", "Yes. Two weeks of the Team plan, free, with no card. We set up your towns and topics with you."),
           ("Can we pay by card?", "Card payment opens soon. Until then we send an invoice once your trial ends."),
           ("Is there an offer for early customers?", "The first five companies get their first year of the Team plan at half price."),
           ("Can we cancel?", "Yes. Month-to-month plans stop at the end of the month; yearly plans run to the end of the year you paid for.")]
    body = f"""
<section class="page-head narrow-head" aria-labelledby="pricing-title">
  <p class="eyebrow">Prices</p>
  <h1 id="pricing-title">Free for one town. One flat price for teams.</h1>
  <p class="lead">Anyone can follow one town by email for free. Companies that watch many towns, or want alerts in Slack or Teams, pay one price for the whole team.</p>
</section>
<p class="notice" id="checkout-note" role="status" hidden></p>
<ul class="plans">{cards}</ul>
<p class="small" id="plan-help">The first five companies get their first year of the Team plan at half price.</p>
<section class="section" aria-labelledby="pq-title"><div class="section-head"><h2 id="pq-title">Questions</h2></div>{faq_html(faq)}
{cta_band("Try it on your own towns", "Two weeks free. We send the first alerts the morning after we set you up.", secondary=("/teams", "How teams use it"))}</section>
"""
    return page(ctx, f"Prices | {SITE_NAME}",
                f"Free for one town by email. The Team plan is ${TEAM_PRICE_YEAR} a month, billed yearly, for a whole company. "
                "The data feed is priced by quote.",
                body, "/pricing", scripts=("/pricing.js",))


# ---------------------------------------------------------------- old URLs

REDIRECTS = {
    # file: (target path, default fragment, {old fragment: new fragment}, title)
    "proof.html": ("/how-it-works", "#coverage", {
        "#our-timing": "#timing", "#lead-title": "#timing", "#ag-title": "#attorney-general", "#gaps-title": "#gaps",
        "#boards-title": "#coverage", "#towns-title": "/towns", "#method-title": "#crawler"}, "Coverage and method"),
}


def redirect_page(target, default, mapping, title):
    to = target + default
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} moved | {e(SITE_NAME)}</title>
<meta name="robots" content="noindex">
<link rel="canonical" href="{BASE_URL}{target}">
<script src="/redirect.js" data-to="{e(target)}" data-default="{e(default)}" data-map="{e(json.dumps(mapping))}"></script>
<meta http-equiv="refresh" content="0; url={e(to)}">
<link rel="stylesheet" href="/styles.css">
</head>
<body>
<main id="main"><div class="wrap narrow"><p class="lead">This page moved to <a href="{e(to)}">How {SITE_NAME} works</a>.</p></div></main>
</body>
</html>
"""


# ---------------------------------------------------------------- sitemap, robots, town index

def build_sitemap(paths):
    today = today_et()
    urls = "".join(f"<url><loc>{BASE_URL}{'' if p == '/' else p}</loc><lastmod>{today}</lastmod></url>\n" for p in paths)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'


def build_robots():
    return f"User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /w/\nDisallow: /w?\n\nSitemap: {BASE_URL}/sitemap.xml\n"


def search_titles(ctx):
    """{agenda URL: {"title": its main item's headline, "more": other items written up on it, "page": the meeting's
    page here, "" when the meeting has passed}}: Search titles an agenda by what is on it, not by its file name, and
    sends the reader to the meeting's page (search/build-index.mjs reads this; a vote or hearing first)."""
    best = {}
    lines = defaultdict(set)
    order = {"vote": 0, "hearing": 1, "continued": 2, "adopted": 3}
    for h in ctx.hits:
        b = BRIEFS.get(h["id"])
        if not b or not b.get("line") or b.get("duplicate_of") or OFF_ITEM.search(b["line"]):
            continue
        rank = (order.get(b.get("action"), 9), item_text(h).get("rank", 60))  # a vote or hearing, then the bigger item
        url = h.get("source_url") or ""
        if not url:
            continue
        lines[url].add(headline(b["line"]))
        if url not in best or rank < best[url][0]:
            best[url] = (rank, headline(b["line"]))
    pages = {}
    for m in group_meetings(ctx, upcoming_hits(ctx)):
        for d in m["docs"]:
            pages.setdefault(d["url"], f"/m/{m['id'][2:]}")
    out = {u: {"title": t, "more": len(lines[u]) - 1, "page": pages.get(u, "")} for u, (_, t) in best.items()}
    for u, pg in pages.items():
        out.setdefault(u, {"title": "", "more": 0, "page": pg})
    return out


def search_pages(ctx):
    """{"MA|Lancaster|planning_board|2026-10-26": {"page": the meeting's page, "title": its main item's headline}}:
    a board's day posted as several documents (an agenda, two hearing notices) is one meeting on /search, under
    the headline we wrote, whichever document the words were found in (search/build-index.mjs reads this)."""
    out = {}
    for m in group_meetings(ctx, upcoming_hits(ctx)):
        if not m.get("date") or not m.get("board_key"):
            continue
        lines = real_lines(m)
        title = headline(plain_say(lines[0][0])) if lines else ""
        out.setdefault(f"{m['state']}|{m['town']}|{m['board_key']}|{m['date']}", {"page": f"/m/{m['id'][2:]}", "title": title})
    return out


def town_index_json(ctx):
    return json.dumps({
        "generated": ctx.hits_doc.get("generated"),
        "towns": [{"id": t["id"], "state": t["state"], "town": t["town"], "county": t.get("county"),
                   "slug": t["slug"], "monitored": t["monitored"],
                   **({} if t["monitored"] else {"why": ("zoning changes reach us through the county" if t.get("coverage") == "via_county"
                                                            else REASON_TAG.get(t.get("reason_code") or "", "not worked out yet"))})}
                  for t in ctx.towns],
    }, separators=(",", ":"))


def hit_headline(h, t=None):
    """The agenda's own line for one hit (as the rows show it), else the old reading's headline."""
    t = t or item_text(h)
    b = BRIEFS.get(h["id"]) or {}
    a = ANALYSIS.get(h["id"]) or {}
    line = best_own_line(candidate_passages(b.get("quote"), a.get("item"), [t.get("quote")] if t.get("quote") else [], h.get("snippet")))
    return line or headline(t["say"])


def lines_json(ctx):
    """site/data/lines.json for the alert pages. lines: {id: [sentence, quote, note, kind, item key, board, rank,
    article or item number, subject, stage, facts]}; by_url: {agenda url: [hit ids]} (search rows); at: {agenda url: [time, place]}; new: ids first posted in the last 48 hours;
    recent: the items of the last 30 days and ahead by town (for the alert preview)."""
    since = (datetime.strptime(ctx.today, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
    recent = defaultdict(list)
    for h in sorted(ctx.hits, key=lambda h: h.get("meeting_date") or ""):
        d = (h.get("meeting_date") or "")[:10]
        if d >= since:
            recent[f"{h['state']}:{h['town']}"].append([d, board_label(h), h.get("topics", []), h["id"]])
    lines = {}
    for h in ctx.hits:
        t = item_text(h)
        lines[h["id"]] = [hit_headline(h, t), t.get("quote") or "", t["note"], t["kind"],
                          t.get("key") or (find_name(" ".join((h.get("snippet") or "").split()))[0] or find_address(h.get("snippet") or "")).lower(),
                          who_label(h), t.get("rank", 60), t.get("no", ""), t.get("subj", ""), t.get("stage", ""), list(t.get("facts") or []),
                          list(h.get("topics") or [])]
    by_url = defaultdict(list)
    for h in ctx.hits:
        by_url[h["source_url"]].append(h["id"])
    # at: {agenda url: [time, place, cancelled]} from the grouped meetings, so the alert pages and the calendar
    # feed say the same room, the same hour and the same cancellation as the site.
    at = {}
    for m in group_meetings(ctx, ctx.hits):
        place = "" if (m["board_key"] == "town_meeting" and m.get("place") == "online") else (m.get("place") or "")
        when = [m.get("time") or "", place, bool(m.get("cancelled"))]
        if any(when):
            for d in m["docs"]:
                at[d["url"]] = when
    return json.dumps({
        "generated": ctx.hits_doc.get("generated"),
        "today": ctx.today,
        "since": since,
        "lines": lines,
        "at": at,
        "new": [h["id"] for h in ctx.hits if ctx.is_new(h)],
        "first_sweep": ctx.first_sweep,
        "briefs": {h["id"]: public_brief(BRIEFS[h["id"]]) for h in ctx.hits if h["id"] in BRIEFS},
        "by_url": by_url,
        "speak": SPEAK_TEXT,
        "brief_labels": BRIEF_LABELS,
        "brief_speak": {"true": BRIEF_SPEAK[True], "false": BRIEF_SPEAK[False]},
        "recent": recent,
    }, separators=(",", ":"), ensure_ascii=False)


BOARD_GLOSS = {
    "Zoning Board of Appeals": "the board that grants exceptions to the zoning rules",
    "Conservation Commission": "the board that protects wetlands",
    "Planning Board": "the board that reviews projects and proposes zoning",
    "Board of Selectmen": "the town’s executive board",
    "Select Board": "the town’s executive board",
    "Board of Health": "the board that sets health rules",
}


def hearing_value(m, text, entry):
    """The "Public hearing" row of a meeting page: yes and anyone can speak (with the agenda's own rule when the
    write-up found one), or no."""
    b = entry.get("brief") or {}
    stage = str(entry.get("stage") or "")
    if m.get("cancelled"):
        return "The meeting is canceled"
    if m.get("board_key") == "town_meeting":
        rep = f"{m['state']}:{m['town']}" in REP_TM
        return "No, a Representative Town Meeting vote by its elected members" if rep else "No, a Town Meeting vote by registered voters"
    hearing_word = bool(re.search(r"\bhearing\b", f"{text} {b.get('quote') or ''} {' '.join(entry.get('quotes') or [])}", re.I))
    if m.get("virtual"):
        day = short_day(m["from_date"])
        return f"Public hearing continued from {day}" if hearing_word else f"Continued from {day}"
    mt = STAGE_DATE.match(stage)
    if mt:
        day = f"{mt.group(3)} {int(mt.group(4))}"
        if mt.group(1) == "Postponed":
            return f"Public hearing continued to {day}" if hearing_word else f"Continued to {day}"
        return f"Continuance asked, to {day}"
    if stage.startswith("Postponed"):
        return "Continued, no date given"
    if stage.startswith("Asks to postpone"):
        return "Continuance asked"
    if stage.startswith("Withdrawn"):
        return "No, the item is withdrawn"
    p = item_parts(text, entry, m.get("date") or "")
    hearing = stage.startswith("Hearing") or bool(p and p["kind"] in ("hearing", "continues"))
    if hearing and b.get("can_speak") is not False:
        rule = (b.get("how_to_speak") or "").strip() if b.get("can_speak") is True else ""
        if rule and len(rule) <= 200:
            return f"Yes, anyone can speak. {rule}"
        office = md_signup_office(m["state"], m["town"], m.get("board") or "")
        if office:
            return f"Yes, sign up with {office} to speak"
        return "Yes, anyone can speak"
    if b.get("can_speak") is True:
        return "No, but the agenda lists a public comment period"
    return "No"


def build_meeting_page(ctx, m):
    """/m/<id>: the item headline, a summary list (when, where, board, public hearing, agenda, calendar), the
    agenda's words for the item, and the other items on the agenda. Nothing else."""
    text, entry = main_line(ctx, m)
    head, own = row_headline(ctx, m, text, entry)
    d = m["docs"][0] if m["docs"] else None
    dep = m["source"] == "massdep_wetlands"
    what = "filing" if dep else ("warrant" if m["board_key"] == "town_meeting" else "agenda")
    if m.get("date"):
        when = day_label(m["date"], ctx) + (f", {m['time']}" if m.get("time") else ("" if dep else ", time not yet posted"))
    else:
        when = "Date not on the warrant" if what == "warrant" else "Date not posted"
    if m.get("cancelled"):
        when += ". Canceled"
    place = place_text(m["place"]) if m["place"] and not dep else ""
    board = meeting_board(m) if county_meeting(m) else f"{shown_town(m)} {meeting_board(m)}"
    where = place or ("Filed with the state" if dep else ("Not posted yet" if m.get("virtual") else "Not on the agenda"))
    rows = [("When", e(when)), ("Where", e(where)), ("Board", e(board))]
    if not dep:
        rows.append(("Public hearing", e(hearing_value(m, text, entry))))
    if d:
        pg = item_page(ctx, m, entry)
        label = what[:1].upper() + what[1:] + (f", page {pg}" if pg else "") + (" (PDF)" if d["pdf"] else "")
        rows.append((what[:1].upper() + what[1:], f'<a href="{e(page_href(d["url"], pg))}" rel="nofollow noopener" target="_blank">{e(label)}</a>'))
    seen, ahead = proof_facts(ctx, m)
    if seen:
        said = f"{'Filed' if dep else 'First seen online'} {fmt_date(seen.isoformat())}"
        said += (f", {days_ahead_text(ahead)}" if days_ahead_text(ahead) else "") + ". We check every day."
        rows.append(("Public since", e(said)))
    if m.get("date"):
        rows.append(("Add to calendar", f'<a href="/m/{m["id"][2:]}.ics" download="{e(m["id"][2:])}.ics">Calendar file</a>'))
    summary = ('<dl class="summary-list">'
               + "".join(f'<div class="summary-row"><dt>{k}</dt><dd>{v}</dd></div>' for k, v in rows) + "</dl>")
    excerpt = item_excerpt(ctx, m, text, entry)
    quote_html = f'<h2>From the {e(what)}, word for word</h2><blockquote class="excerpt"><p>{e(excerpt)}</p></blockquote>' if excerpt else ""
    others = []
    for t2, en2 in m["lines"].items():
        if t2 == text or OFF_ITEM.search(t2):
            continue
        h2, own2 = row_headline(ctx, m, t2, en2)
        label2 = row_label(ctx, m, t2, en2)
        note = f" ({label2[:1].lower() + label2[1:]})" if label2.startswith(("Continued to", "Continuance asked", "Withdrawn", "Continued,")) else ""
        if h2 and h2 != head and h2 not in [x for x, _, _ in others]:
            others.append((h2, own2, note))
    also = (f'<h2>Also on this {e(what)}</h2><ul class="list">'
            + "".join(f'<li{" data-slop-ignore" if o else ""}>{e(x)}{e(n)}</li>' for x, o, n in others) + "</ul>" if others else "")
    back = f'<a class="back-link" href="{town_path(m["state"], m["town"])}">{e(shown_town(m))}</a>'
    topics = [t for t in ordered_topics(entry.get("topics") or []) if t in TOPIC_LABELS] if entry else []
    status = ('<span class="tag status">Before the vote</span>' if (m.get("date") or "") >= ctx.today and not m.get("cancelled") else "")
    tags = (f'<p class="tags item-tags">{status}' + "".join(f'<span class="tag t-{e(t)}">{e(TOPIC_LABELS[t])}</span>' for t in topics) + "</p>"
            if (status or topics) else "")
    if quote_html:
        quote_html += ('<p class="ai-note">The headline above is written by a program from the agenda text. '
                       'The quote is the agenda’s own words. Check the agenda before you act.</p>')
    follow = (f'<div class="card"><h2 class="flush">Get items like this for {e(shown_town(m))}</h2>'
              f'<p>Free alerts for one town and its neighbors, or every town you watch with a team plan.</p>'
              f'<p class="actions"><a class="btn" href="{alerts_url(m["state"] + ":" + m["town"])}">Get free alerts</a> '
              f'<a class="btn quiet" href="/teams">For teams</a></p></div>')
    body = f"""
<div class="wrap">
{back}
{tags}
<h1{" data-slop-ignore" if own else ""}>{e(head)}</h1>
{summary}
{quote_html}
{also}
{follow}
</div>
"""
    desc = f"{board}, {when}. {head}"
    if len(desc) > 200:
        desc = desc[:196].rsplit(" ", 1)[0] + "…"
    return page(ctx, f"{head} | {SITE_NAME}", desc, body, f"/m/{m['id'][2:]}", noindex=True, og_title=head)


LONG_SENTENCE_WORDS = 25
_long_sentences = []


def check_sentences(rel, html):
    """Count the sentences we wrote that run past 25 words (GOV.UK's limit), leaving out quoted agenda text,
    the item rows under Details and the footer. Printed at the end of the build so the wording gets fixed at
    the generator, not by hand."""
    if not rel.endswith(".html"):
        return
    body = re.sub(r"<(blockquote|details|footer|q|script|style|nav|aside|dl|form|table)\b.*?</\1>", " ", html, flags=re.S)
    for para in re.findall(r"<p\b[^>]*>(.*?)</p>", body, flags=re.S):
        text = html_unescape(re.sub(r"<[^>]+>", " ", para))
        for sent in re.split(r"(?<=[.!?])\s+", text):
            words = sent.split()
            if len(words) > LONG_SENTENCE_WORDS and not re.search(r"\b(?:LLC|Inc|Article)\b|\d{3,}", sent):
                _long_sentences.append((rel, len(words), " ".join(words[:12])))


def write(rel, text):
    path = SITE / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    check_sentences(rel, text)


def build_sites(ctx):
    """/sites: the address watch. Type addresses or upload project sites (KML, KMZ or CSV), set a distance, and get the
    agenda items whose own street address is that close. Items whose agenda names no address count for the whole town.
    Saves a watchlist with sites and no email or chat: sending for site watches stays off until it is switched on."""
    topic_count = Counter(t for h in ctx.hits for t in h.get("topics", []))
    topics = [k for k in TOPIC_LABELS if topic_count.get(k) or k not in GATED_TOPICS | {"wetlands_filing"}]
    topics += sorted(k for k in topic_count if k not in TOPIC_LABELS)
    topic_boxes = "".join(
        f'<li><label class="check"><input type="checkbox" name="topics" value="{e(k)}" checked>'
        f'<span>{e(TOPIC_LABELS.get(k, k))}</span></label></li>'
        for k in topics)
    miles = "".join(f'<option value="{m}"{" selected" if m == "2" else ""}>{m} mile{"" if m in ("0.5", "1") else "s"}</option>'
                    for m in ("0.5", "1", "2", "5", "10"))
    body = f"""
<div class="wrap watch sites">
<p class="notice err" id="sites-error" role="alert" hidden></p>
<h1>Watch an address or a project site</h1>
<p>Get the agenda items near your home or your project sites, not everything in town. We place each item by the street
address its agenda names. When an agenda names no address, the item counts for the whole town, and we say so.</p>
<noscript><p class="notice">This page needs JavaScript. You can still <a href="/towns">follow whole towns</a>.</p></noscript>
<form id="sites-form" class="watch-form" novalidate>
  <fieldset class="group-box">
    <legend>Your sites</legend>
    <label class="field" for="sites-text">Addresses, one per line</label>
    <p class="form-note" id="sites-help">Add a name before a colon if you like, for example <code>Home: 12 Main Street, Carver, MA</code>. A latitude and longitude works too.</p>
    <textarea id="sites-text" rows="5" aria-describedby="sites-help" spellcheck="false" autocomplete="off"></textarea>
    <label class="field">Or upload a file <small>(KML, KMZ or CSV, up to 50 sites)</small>
      <input type="file" id="sites-file" accept=".kml,.kmz,.csv,.txt,application/vnd.google-earth.kml+xml,application/vnd.google-earth.kmz,text/csv">
    </label>
    <label class="field">Distance
      <select id="sites-miles">{miles}</select>
    </label>
    <div class="actions"><button type="button" class="btn" id="sites-find">Find these places</button></div>
    <p class="form-status" id="find-status" role="status" aria-live="polite"></p>
    <ol class="site-list" id="site-list"></ol>
  </fieldset>
  <fieldset class="near" id="sites-topics">
    <legend class="big-legend">Topics</legend>
    <ul class="check-cols topic-list">{topic_boxes}</ul>
  </fieldset>
  <section id="sites-preview" aria-live="polite" hidden>
    <h2>What these sites would have shown</h2>
    <p id="preview-count"></p>
    <ul class="plain preview-items" id="preview-items"></ul>
  </section>
  <label class="field">Name for this watch <small>(optional)</small><input id="sites-name" maxlength="80" autocomplete="off" placeholder="Our project sites"></label>
  <div class="hp" aria-hidden="true"><label>Website<input name="website" tabindex="-1" autocomplete="off" aria-hidden="true"></label></div>
  <p class="form-note">You get a private page that updates every morning and a feed for your calendar. Your addresses stay with your private link; a shared link shows how many sites you watch, not where they are.</p>
  <div class="submit-row">
    <button class="btn" type="submit" id="sites-save" disabled>Make my page and calendar feed</button>
    <p class="form-status" id="save-status" role="status" aria-live="polite"></p>
  </div>
</form>
</div>
"""
    return page(ctx, f"Watch an address or a project site | {SITE_NAME}",
                "Agenda items on solar, battery storage, data centers and zoning near your home or your project sites, "
                "placed by the street address on the agenda.",
                body, "/sites", scripts=("/sites.js",))


def main():
    CLERKS.update(load_clerks())
    ctx = Ctx()
    pages = {
        "index.html": (build_index(ctx), "/"),
        "404.html": (build_404(ctx), None),
        "upcoming.html": (build_upcoming(ctx), "/upcoming"),
        "trending.html": (build_trending(ctx), "/trending"),
        "how-it-works.html": (build_how(ctx), "/how-it-works"),
        "about.html": (build_about(ctx), "/about"),
        "privacy.html": (build_privacy(ctx), "/privacy"),
        "contact.html": (build_contact(ctx), "/contact"),
        "search.html": (build_search(ctx), "/search"),
        "watch.html": (build_watch(ctx), "/watch"),
        "alerts-for-groups.html": (build_watch(ctx, groups=True), "/alerts-for-groups"),
        "sites.html": (build_sites(ctx), "/sites"),
        "w.html": (build_viewer(ctx), None),
        "towns.html": (build_towns_index(ctx), "/towns"),
        "topics.html": (build_topics_index(ctx), "/topics"),
        "attorney-general.html": (build_ag(ctx), "/attorney-general"),
        "attorney-general/rulings.html": (build_ag_rulings(ctx), "/attorney-general/rulings"),
        "attorney-general/town-actions.html": (build_ag_actions(ctx), "/attorney-general/town-actions"),
        "attorney-general/law.html": (build_ag_law(ctx), "/attorney-general/law"),
        "bot.html": (build_bot(ctx), "/bot"),
        "teams.html": (build_teams(ctx), "/teams"),
        "pricing.html": (build_pricing(ctx), "/pricing"),
    }
    ledger = build_data_center_ledger(ctx)
    if ledger:
        pages["attorney-general/data-centers.html"] = (ledger, "/attorney-general/data-centers")
    for rel, (target, default, mapping, title) in REDIRECTS.items():
        pages[rel] = (redirect_page(target, default, mapping, title), None)
    for tp in TOPIC_PAGES:
        pages[f"topics/{tp['slug']}.html"] = (build_topic_page(ctx, tp), f"/topics/{tp['slug']}")

    # Town pages: clear old ones first so renamed or removed towns (or unpublished states) don't linger.
    for d in SITE.iterdir():
        if d.is_dir() and re.fullmatch(r"[a-z]{2}", d.name) and d.name.upper() in STATE_NAMES:
            for f in d.glob("*.html"):
                f.unlink()
            if not any(d.iterdir()):
                d.rmdir()
    meeting_dir = SITE / "m"
    if meeting_dir.is_dir():
        for f in list(meeting_dir.glob("*.html")) + list(meeting_dir.glob("*.ics")):
            f.unlink()
    for st in ctx.states:  # /ma, /ny ...: the state's next seven days and later
        pages[f"{st.lower()}.html"] = (build_state_page(ctx, st), f"/{st.lower()}")
    # a page per meeting ahead, and per later day an agenda moves an item to (virtual_all)
    for m in upcoming_all(ctx) + virtual_all(ctx):
        pages[f"m/{m['id'][2:]}.html"] = (build_meeting_page(ctx, m), None)
        pages[f"m/{m['id'][2:]}.ics"] = (meeting_ics(ctx, m), None)  # "Add to calendar" on the meeting's page
    thin = 0
    for t in ctx.towns:
        html, is_thin = build_town_page(ctx, t)
        thin += is_thin
        pages[f"{t['state'].lower()}/{t['slug']}.html"] = (html, None if is_thin else town_path(t["state"], t["town"]))

    for rel, (html, _) in pages.items():
        write(rel, html)
    for old in (SITE / "maps").glob("*.svg") if (SITE / "maps").is_dir() else []:
        old.unlink()  # the dot maps are gone from the pages
    write("sitemap.xml", build_sitemap([p for _, p in pages.values() if p]))
    write("robots.txt", build_robots())
    write("data/towns.json", town_index_json(ctx))
    # the alert API reads this beside hits_current.json, so emails and webhooks link to the item's page too
    write("data/hit_pages.json", json.dumps({"pages": ctx.hit_pages}, separators=(",", ":")) + "\n")
    # Map points for items that name a street address (tools/geocode_items.py), for the address watch.
    ids = {h["id"] for h in ctx.hits}
    points = load("item_points.json", {}).get("points", {})
    write("data/item_points.json", json.dumps({"points": {k: v for k, v in points.items() if k in ids}},
                                              separators=(",", ":")) + "\n")
    search_dir = DATA / "search" if SITE == ROOT / "site" else SITE / "data" / "search"  # a preview build leaves data/ alone
    search_dir.mkdir(parents=True, exist_ok=True)
    (search_dir / "titles.json").write_text(json.dumps(search_titles(ctx), ensure_ascii=False, sort_keys=True, indent=0) + "\n")
    (search_dir / "pages.json").write_text(json.dumps(search_pages(ctx), ensure_ascii=False, sort_keys=True, indent=0) + "\n")
    write("data/lines.json", lines_json(ctx))
    write("data/trending.json", trending_json(*trending_stories(ctx), ctx=ctx))
    stale = SITE / "manifest.txt"
    if stale.exists():
        stale.unlink()

    print(f"built {len(pages)} pages ({len(ctx.towns)} town pages, {thin} thin/noindex), "
          f"{len(ctx.tracker.get('items', []))} tracker rows, {len(ctx.hits)} agenda hits, "
          f"{len(ctx.ag)} AG rows, {len(ctx.points)} map points, town health {'present' if ctx.health is not None else 'absent'}, "
          f"{len(BRIEFS)} written briefs shown ({ctx.briefs_dropped} not verified)")
    if _long_sentences:
        by_page = Counter(rel for rel, _, _ in _long_sentences)
        print(f"{len(_long_sentences)} sentences over {LONG_SENTENCE_WORDS} words on {len(by_page)} pages; the longest:")
        for rel, n, start in sorted(_long_sentences, key=lambda x: -x[1])[:8]:
            print(f"  {rel}: {n} words: {start}…")


if __name__ == "__main__":
    main()

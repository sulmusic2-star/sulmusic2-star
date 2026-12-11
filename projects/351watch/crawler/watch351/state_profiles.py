"""Board names for every state the expansion reads after batch 1 (2026-12).

Batch 1 (OH, MI, PA, GA, NC, IN) and the live states (MI, VA, MD, OH, NY) keep their hand-written entries in
discover_sites.py. Every other state gets an entry built here from a short profile: the county governing body,
the county (or city) planning body and the appeals body as each state's law names them. discover_sites merges
these with setdefault, so a hand-written entry always wins and the live states' behaviour does not change.

Sources for the names: each state's county and zoning enabling law as summarized in research_notes/Expansion
(where_it_pays_2026.md) and the National Association of Counties' county-structure tables. Where a state's
counties have no land-use role (Connecticut, Rhode Island, Massachusetts, Vermont, New Hampshire, Maine) the
profile says so and the expansion reads cities and towns there instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Generic names, used in every generated state on top of its own.
GOV = (r"board\s+of\s+(?:county\s+)?commissioners|county\s+commissioners|county\s+commission|\bBOCC?\b|"
       r"county\s+council|board\s+of\s+supervisors|\bBOS\b|city\s+council|town\s+council|village\s+board|"
       r"board\s+of\s+(?:village\s+)?trustees|city\s+commission|\bboard\s+(?:regular\s+|special\s+)?meeting|"
       r"\bboard\s+agenda")
PLAN = (r"planning\s+commission|planning\s+board|planning\s+(?:&|and)\s+zoning|\bP\s?&\s?Z\b|zoning\s+commission|"
        r"plan\s+commission|\bPC\b|planning\b")
APPEALS = (r"board\s+of\s+(?:zoning\s+)?adjustments?|board\s+of\s+zoning\s+appeals|zoning\s+board\s+of\s+appeals|"
           r"\bZBA\b|\bBZA\b|\bBOA\b|board\s+of\s+appeals|zoning\s+appeals")

GOV_STRICT = (r"board\s+of\s+(?:county\s+)?commissioners|county\s+commissioners|county\s+commission|county\s+council|"
              r"board\s+of\s+supervisors|city\s+council|town\s+council|village\s+board|city\s+commission")
PLAN_STRICT = r"planning\s+commission|planning\s+board|planning\s+(?:&|and)\s+zoning|zoning\s+commission|plan\s+commission"
APPEALS_STRICT = (r"board\s+of\s+(?:zoning\s+)?adjustments?|board\s+of\s+zoning\s+appeals|zoning\s+board\s+of\s+appeals|"
                  r"\bZBA\b|\bBZA\b")

GOV_EXCLUDE = (r"board\s+of\s+(?:elections?|health|equalization|review|assessment|education)|school\s+board|"
               r"library\s+board|retirement\s+board|salary\s+board|jail|detention|housing\s+authority|authority|"
               r"parks?\s+(?:and|&)\s+rec|conservation\s+district|soil\s+(?:and|&)\s+water|drainage|cemetery|"
               r"airport|hospital|tourism")
PLAN_EXCLUDE = (r"regional\s+transportation|\bMPO\b|metropolitan\s+planning\s+organi[sz]ation|transportation\s+planning|"
                r"emergency\s+planning|\bLEPC\b|workforce|zoning\s+hearing|board\s+of\s+(?:zoning\s+)?adjustment|"
                r"zoning\s+appeals")
APPEALS_EXCLUDE = (r"building|construction|code\s+appeals|assessment|tax\s+appeals|property\s+valuation|\bUCC\b|"
                   r"fire\s+code|electrical|plumbing")


@dataclass
class Profile:
    """One state's bodies. Each list holds extra regex alternatives; labels name the default hub boards."""
    gov: list[str] = field(default_factory=list)
    plan: list[str] = field(default_factory=list)
    appeals: list[str] = field(default_factory=list)
    county_labels: tuple[str, str, str] = ("Board of Commissioners", "Planning Commission", "Board of Adjustment")
    city_labels: tuple[str, str, str] = ("City Council", "Planning Commission", "Board of Adjustment")
    counties: bool = True          # False: counties have no land-use role, read cities and towns instead
    committees: bool = False       # True: the county board's planning and zoning work is done by a committee
    city_min: int = 50_000         # cities and towns at or above this population are read too
    slug: dict[str, str] = field(default_factory=dict)
    note: str = ""


P = Profile
PROFILES: dict[str, Profile] = {
    "AL": P(county_labels=("County Commission", "Planning Commission", "Board of Zoning Adjustment"),
            appeals=[r"board\s+of\s+zoning\s+adjustment"]),
    "AK": P(gov=[r"borough\s+assembly", r"\bassembly\b"],
            county_labels=("Borough Assembly", "Planning Commission", "Board of Adjustment"),
            note="boroughs and consolidated municipalities only; census areas have no government"),
    "AZ": P(county_labels=("Board of Supervisors", "Planning and Zoning Commission", "Board of Adjustment")),
    "AR": P(gov=[r"quorum\s+court", r"county\s+judge"], appeals=[r"board\s+of\s+zoning\s+adjustment"],
            county_labels=("Quorum Court", "Planning Board", "Board of Zoning Adjustment")),
    "CA": P(appeals=[r"zoning\s+administrator", r"board\s+of\s+zoning\s+adjustments?", r"hearing\s+officer"],
            county_labels=("Board of Supervisors", "Planning Commission", "Zoning Administrator")),
    "CO": P(county_labels=("Board of County Commissioners", "Planning Commission", "Board of Adjustment")),
    "CT": P(counties=False, city_min=10_000, city_labels=("Town Council", "Planning and Zoning Commission",
                                                             "Zoning Board of Appeals"),
            note="no county government since 1960"),
    "DE": P(gov=[r"levy\s+court"], plan=[r"regional\s+planning\s+commission"],
            county_labels=("County Council", "Planning Commission", "Board of Adjustment"), city_min=20_000),
    "DC": P(counties=False, city_min=0, gov=[r"council\s+of\s+the\s+district"],
            plan=[r"zoning\s+commission"], city_labels=("Council", "Zoning Commission", "Board of Zoning Adjustment")),
    "FL": P(plan=[r"local\s+planning\s+agency", r"\bLPA\b", r"development\s+review"],
            appeals=[r"hearing\s+examiner", r"special\s+magistrate"],
            county_labels=("Board of County Commissioners", "Local Planning Agency", "Board of Adjustment")),
    "HI": P(appeals=[r"board\s+of\s+variances", r"zoning\s+board\s+of\s+appeals"],
            county_labels=("County Council", "Planning Commission", "Board of Variances and Appeals"),
            note="Kalawao County has no government"),
    "ID": P(county_labels=("Board of County Commissioners", "Planning and Zoning Commission", "Board of Adjustment"),
            appeals=[r"hearing\s+examiner"]),
    "IL": P(gov=[r"county\s+board"], plan=[r"regional\s+planning\s+commission", r"land\s+use\s+committee",
                                           r"zoning\s+committee"], committees=True,
            county_labels=("County Board", "Regional Planning Commission", "Zoning Board of Appeals")),
    "IA": P(county_labels=("Board of Supervisors", "Planning and Zoning Commission", "Board of Adjustment")),
    "KS": P(county_labels=("Board of County Commissioners", "Planning Commission", "Board of Zoning Appeals")),
    "KY": P(gov=[r"fiscal\s+court", r"urban\s+county\s+council", r"metro\s+council"],
            county_labels=("Fiscal Court", "Planning Commission", "Board of Adjustment")),
    "LA": P(gov=[r"police\s+jury", r"parish\s+council", r"parish\s+commission", r"metropolitan\s+council"],
            county_labels=("Parish Council", "Planning Commission", "Board of Zoning Adjustments")),
    "ME": P(counties=False, city_min=5_000, gov=[r"select\s*board", r"board\s+of\s+selectmen"],
            city_labels=("Select Board / Council", "Planning Board", "Board of Appeals"),
            note="counties have no land-use role; towns decide"),
    "MA": P(counties=False, city_min=0, note="read already: every city and town in the live 351 list"),
    "MN": P(gov=[r"county\s+board"], committees=True,
            county_labels=("County Board of Commissioners", "Planning Commission", "Board of Adjustment")),
    "MS": P(county_labels=("Board of Supervisors", "Planning Commission", "Board of Adjustment")),
    "MO": P(county_labels=("County Commission", "Planning and Zoning Commission", "Board of Zoning Adjustment"),
            appeals=[r"board\s+of\s+zoning\s+adjustment"]),
    "MT": P(county_labels=("Board of County Commissioners", "Planning Board", "Board of Adjustment")),
    "NE": P(gov=[r"county\s+board"],
            county_labels=("County Board", "Planning Commission", "Board of Adjustment")),
    "NV": P(plan=[r"regional\s+planning", r"town\s+advisory\s+board", r"\bTAB\b"],
            county_labels=("Board of County Commissioners", "Planning Commission", "Board of Adjustment")),
    "NH": P(counties=False, city_min=5_000, gov=[r"select\s*board", r"board\s+of\s+selectmen"],
            city_labels=("Select Board / Council", "Planning Board", "Zoning Board of Adjustment"),
            appeals=[r"zoning\s+board\s+of\s+adjustment"], note="counties have no land-use role; towns decide"),
    "NJ": P(gov=[r"township\s+committee", r"township\s+council", r"borough\s+council"],
            appeals=[r"zoning\s+board\s+of\s+adjustment"], city_min=15_000,
            county_labels=("Board of County Commissioners", "County Planning Board", "Zoning Board of Adjustment"),
            city_labels=("Council", "Planning Board", "Zoning Board of Adjustment"),
            note="the county planning board reviews site plans on county roads; towns decide zoning"),
    "NM": P(plan=[r"county\s+development\s+review", r"\bCDRC\b"],
            county_labels=("Board of County Commissioners", "Planning and Zoning Commission", "Board of Adjustment")),
    "ND": P(county_labels=("Board of County Commissioners", "Planning and Zoning Commission", "Board of Adjustment")),
    "OK": P(county_labels=("Board of County Commissioners", "Planning Commission", "Board of Adjustment")),
    "OR": P(gov=[r"county\s+court"], appeals=[r"hearings?\s+officer", r"hearings?\s+examiner"],
            county_labels=("Board of Commissioners", "Planning Commission", "Hearings Officer")),
    "RI": P(counties=False, city_min=0, note="read already: every city and town in the live list"),
    "SC": P(county_labels=("County Council", "Planning Commission", "Board of Zoning Appeals")),
    "SD": P(county_labels=("Board of County Commissioners", "Planning and Zoning Commission", "Board of Adjustment")),
    "TN": P(plan=[r"regional\s+planning\s+commission"],
            county_labels=("County Commission", "Regional Planning Commission", "Board of Zoning Appeals")),
    "TX": P(gov=[r"commissioners'?\s+court"],
            county_labels=("Commissioners Court", "Planning and Zoning Commission", "Zoning Board of Adjustment"),
            city_labels=("City Council", "Planning and Zoning Commission", "Zoning Board of Adjustment"),
            appeals=[r"zoning\s+board\s+of\s+adjustment"],
            note="counties approve subdivisions, not zoning; cities zone"),
    "UT": P(appeals=[r"appeal\s+authority", r"hearing\s+officer"],
            county_labels=("County Commission", "Planning Commission", "Appeal Authority")),
    "VT": P(counties=False, city_min=5_000, gov=[r"select\s*board", r"board\s+of\s+selectmen"],
            appeals=[r"development\s+review\s+board", r"\bDRB\b"],
            city_labels=("Select Board / Council", "Planning Commission", "Development Review Board"),
            note="county government is minimal; towns decide"),
    "WA": P(appeals=[r"hearing\s+examiner"],
            county_labels=("Board of County Commissioners", "Planning Commission", "Hearing Examiner")),
    "WV": P(county_labels=("County Commission", "Planning Commission", "Board of Zoning Appeals")),
    "WI": P(gov=[r"county\s+board"], plan=[r"planning\s+(?:&|and)\s+(?:zoning|development)\s+committee",
                                           r"land\s+(?:use|conservation)\s+(?:and\s+zoning\s+)?committee",
                                           r"zoning\s+committee"], committees=True,
            county_labels=("County Board of Supervisors", "Planning and Zoning Committee", "Board of Adjustment")),
    "WY": P(county_labels=("Board of County Commissioners", "Planning and Zoning Commission", "Board of Adjustment")),
}
# Hand-written in discover_sites.py; profiles here feed the target lists, labels and (for the batch 1 states,
# which are not live) the board-name classifier in boards.py.
PROFILES.update({
    "PA": P(gov=[r"borough\s+council", r"township\s+supervisors"], appeals=[r"zoning\s+hearing\s+board", r"\bZHB\b"],
            plan=[r"planning\s+agency"]),
    "GA": P(gov=[r"sole\s+commissioner"]),
    "NC": P(),
    "IN": P(plan=[r"area\s+plan\s+commission", r"\bAPC\b"]),
})
for _st in ("OH", "MI", "VA", "MD", "NY"):
    PROFILES.setdefault(_st, P())
PROFILES["NY"].city_min = 25_000
PROFILES["NY"].county_labels = ("County Legislature", "County Planning Board", "Board of Appeals")
PROFILES["VA"].city_min = 0      # independent cities are already counties' peers in the live list

ALL_STATES = sorted(PROFILES)


def _alts(extra: list[str], base: str) -> str:
    return "|".join(extra + [base]) if extra else base


def _slugify(rx: str) -> str:
    return rx.replace(r"\s+", r"[-_ ]?").replace(r"\s*", r"[-_ ]?").replace(r"'?", "")


def board_rx(st: str) -> dict[str, tuple[str, str]]:
    p = PROFILES[st]
    plan_ex = PLAN_EXCLUDE + ("" if p.committees else r"|committee")
    gov_ex = GOV_EXCLUDE + r"|committee"
    return {"select_board": (_alts(p.gov, GOV), gov_ex),
            "planning_board": (_alts(p.plan, PLAN), plan_ex),
            "zoning_board_of_appeals": (_alts(p.appeals, APPEALS), APPEALS_EXCLUDE)}


def board_name(st: str) -> dict[str, str]:
    p = PROFILES[st]
    return {"select_board": _alts([g for g in p.gov if r"\bassembly\b" not in g], GOV_STRICT),
            "planning_board": _alts([x for x in p.plan if "committee" not in x or p.committees], PLAN_STRICT),
            "zoning_board_of_appeals": _alts(p.appeals, APPEALS_STRICT)}


def slug_hints(st: str) -> dict[str, str]:
    p = PROFILES[st]
    out = {}
    for key, extra in (("select_board", p.gov), ("planning_board", p.plan), ("zoning_board_of_appeals", p.appeals)):
        words = [_slugify(x) for x in extra if not x.startswith(r"\b")]
        if words:
            out[key] = "|".join(words)
    out.update(p.slug)
    return out


def labels(st: str) -> dict[str, dict[str, str]]:
    p = PROFILES[st]
    keys = ("select_board", "planning_board", "zoning_board_of_appeals")
    out = {"city": dict(zip(keys, p.city_labels)),
           "town": dict(zip(keys, (p.city_labels[0].replace("City", "Town"),) + p.city_labels[1:]))}
    if p.counties:
        out["county"] = dict(zip(keys, p.county_labels))
        out["borough"] = dict(zip(keys, p.county_labels)) if st == "AK" else out["town"]
    return out


def classify_patterns(st: str) -> dict[str, tuple[str, str]]:
    """Patterns for boards.classify_board (a platform's category or body name, e.g. a Legistar body)."""
    names = board_name(st)
    return {"select_board": (names["select_board"], GOV_EXCLUDE + r"|committee|sub-?committee"),
            "planning_board": (names["planning_board"], PLAN_EXCLUDE + r"|sub-?committee|advisory|historic"
                               + ("" if PROFILES[st].committees else r"|committee")),
            "zoning_board_of_appeals": (names["zoning_board_of_appeals"], APPEALS_EXCLUDE + r"|sub-?committee")}


# States whose classifier patterns come from here: every state but the live ones with hand-written patterns
# (MI, VA, MD, OH, NY) and Massachusetts and Rhode Island, whose callers pass no state.
CLASSIFIED = [s for s in ALL_STATES if s not in ("MI", "VA", "MD", "OH", "NY", "MA", "RI")]

GENERATED = [s for s in ALL_STATES if s not in ("OH", "MI", "PA", "GA", "NC", "IN", "VA", "MD", "NY", "MA", "RI")]

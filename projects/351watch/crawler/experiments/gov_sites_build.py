"""Build gov_sites.json: each place's official .gov domain(s), from CISA's public .gov domain list.

    curl -o current-full.csv https://raw.githubusercontent.com/cisagov/dotgov-data/main/current-full.csv
    python3 experiments/gov_sites_build.py current-full.csv DIR_WITH_TOWNS_FILES > experiments/gov_sites.json

Matches on state plus the place's core name (City/Town/Township/County words dropped), and keeps only domains
whose organization is the same kind of government (a county for a county, never a county for a town).
Output: {"ST|town": ["domain.gov", ...]}. Used by light_refresh.py --sites.
"""
import csv
import glob
import json
import re
import sys
from collections import defaultdict

STOP = {"city", "of", "town", "township", "county", "village", "borough", "the", "charter", "board",
        "commissioners", "commissioner", "government", "municipality", "plantation", "parish", "fiscal",
        "court", "and"}
KIND = {"county": ["county", "parish", "borough"], "city": ["city"], "town": ["town", "city", "village", "plantation"],
        "township": ["township"], "village": ["village"], "borough": ["borough"]}


def norm(s: str) -> str:
    s = s.lower().replace("&", " and ").replace("saint ", "st ").replace("st. ", "st ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def core(s: str) -> str:
    return " ".join(w for w in norm(s).split() if w not in STOP)


def main(csv_path: str, towns_dir: str) -> dict:
    idx = defaultdict(list)
    for d in csv.DictReader(open(csv_path)):
        if d["Domain type"] not in ("City", "County", "Independent Intra-State"):
            continue
        for nm in (d["Organization name"], d["Suborganization name"]):
            if nm:
                idx[(d["State"], core(nm))].append(d)
    out = {}
    for f in glob.glob(f"{towns_dir}/towns_*.json"):
        doc = json.load(open(f))
        for r in doc["towns"] if isinstance(doc, dict) else doc:
            kw = KIND.get(r.get("kind"), [r.get("kind") or ""])
            good = [d for d in idx.get((r["state"], core(r["town"])), [])
                    if any(k in norm(d["Organization name"] + " " + d["Suborganization name"]) for k in kw)]
            if r.get("kind") == "county":
                good = [d for d in good if d["Domain type"] == "County" or "county" in norm(d["Organization name"])]
            else:
                good = [d for d in good if d["Domain type"] != "County"]
            if good:
                out[f"{r['state']}|{r['town']}"] = sorted({d["Domain name"].lower() for d in good})
    return out


if __name__ == "__main__":
    json.dump(main(sys.argv[1], sys.argv[2]), sys.stdout, indent=0, sort_keys=True)

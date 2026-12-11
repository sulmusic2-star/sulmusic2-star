"""Recheck places whose agendas are on Granicus Legistar, through the official Legistar Web API with a key.

Since Dec 7, 2026 the Web API answers HTTP 403 without a key, and those places were marked not readable
(vendors.legistar.status "vendor_blocked"). When the owner adds the LEGISTAR_TOKEN secret, this asks the API,
with the token, for each such place's meetings and reports, place by place, whether it answers and which of the
place's tracked boards have a published agenda in the window. With --apply it turns back on the places whose
listed boards all answer. Without LEGISTAR_TOKEN it does nothing. Only webapi.legistar.com is called; the
token is never printed or written.

    LEGISTAR_TOKEN=... python3 experiments/legistar_recheck.py ../data/towns_md.json ... --report out.json [--apply]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from watch351.adapters.legistar import LegistarAdapter  # noqa: E402
from watch351.fetch import FetchError, PoliteFetcher  # noqa: E402
from watch351.models import Window  # noqa: E402


def blocked_rows(towns: list[dict]) -> list[dict]:
    out = []
    for r in towns:
        v = (r.get("vendors") or {}).get("legistar") or {}
        clients = {l.get("client") for l in r.get("listings", []) if l.get("client")}
        if v.get("status") == "vendor_blocked" and clients:
            out.append(r)
    return out


def check_row(ad: LegistarAdapter, row: dict, today: date) -> dict:
    win = Window(today - timedelta(days=120), today + timedelta(days=120))
    res = {"town": row["town"], "state": row.get("state"), "boards": {}}
    for l in row.get("listings", []):
        if not l.get("client"):
            continue
        try:
            evs = ad.events({"client": l["client"], "town": row["town"]}, win)
        except (FetchError, RuntimeError, ValueError) as e:
            res["boards"][l["board"]] = {"ok": False, "error": str(e)[:120]}
            continue
        mine = [e for e in evs if (e.get("EventBodyName") or "").strip() == l["board"]]
        with_agenda = [e for e in mine if e.get("EventAgendaFile")]
        res["boards"][l["board"]] = {"ok": True, "meetings": len(mine), "with_agenda": len(with_agenda),
                                     "latest": max((e["EventDate"][:10] for e in with_agenda), default=None)}
    b = res["boards"].values()
    res["answers"] = bool(b) and all(x["ok"] for x in b)
    res["readable"] = res["answers"] and any(x.get("with_agenda") for x in b)
    return res


def apply(row: dict, res: dict, today: date) -> None:
    row.update(automated=True, status="automated", reason_code=None, reason=None)
    row["vendors"]["legistar"]["status"] = "supported"
    row["vendors"]["legistar"].pop("detail", None)
    row.setdefault("notes", []).append(f"{today.isoformat()}: Legistar Web API answers with the account's key; "
                                       "turned back on.")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("towns", nargs="+", type=Path)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args(argv)
    if not LegistarAdapter.token():
        print("LEGISTAR_TOKEN is not set: nothing checked")
        return 0
    ad, today, report = LegistarAdapter(PoliteFetcher()), date.today(), []
    for path in a.towns:
        doc = json.loads(path.read_text())
        changed = False
        for row in blocked_rows(doc.get("towns", [])):
            res = check_row(ad, row, today)
            res["file"] = path.name
            report.append(res)
            print(f"{row['town']}: {'readable' if res['readable'] else 'answers, no agendas' if res['answers'] else 'refused'}")
            if a.apply and res["readable"]:
                apply(row, res, today)
                changed = True
        if changed:
            doc["automated"] = sum(1 for r in doc["towns"] if r.get("automated"))
            path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    a.report.write_text(json.dumps({"checked": today.isoformat(), "places": report}, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

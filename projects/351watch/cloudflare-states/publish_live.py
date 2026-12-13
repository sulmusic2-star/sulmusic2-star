#!/usr/bin/env python3
"""Publish the AgendaPing site built from the day's crawl to R2, for the site Worker to serve (cloudflare/live.mjs).

    python3 publish_live.py <projects/351watch of the site branch, after build.py>

Takes the same files as cloudflare/build.sh puts in the Worker's static assets (site/ without the API and build
files, plus data/hits_current.json and data/neighbors.json), but not the search index, which needs Node. Each file
goes to R2 under site-live/files/<sha256> (only files the last manifest doesn't already have), then the new manifest
goes to site-live/manifest.json, last, so the site switches to the new day's pages in one step.

Refuses to publish a build that looks broken: a required page missing, or far fewer files than the last one.
"""
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

GATEWAY = "https://results.state-reader.internal/live"
CA = "/tmp/ca.pem"
REQUIRED = ["/index.html", "/watch.html", "/w.html", "/404.html", "/data/towns.json", "/data/hits_current.json",
            "/data/neighbors.json"]
# cloudflare/build.sh: tar --exclude of these, relative to site/
EXCLUDE_TOP = {"api", "node_modules", "public", ".vercel", "package.json", "package-lock.json", "vercel.json",
               "fetch-static.sh", "vercel-build.sh", "manifest.txt", "dev-server.mjs"}


def files(root: Path) -> dict:
    site = root / "site"
    out = {}
    for p in sorted(site.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(site)
        top = rel.parts[0]
        if top in EXCLUDE_TOP or (len(rel.parts) == 1 and rel.suffix == ".md"):
            continue
        if rel.as_posix() == "data/hits_current.json":
            continue
        out["/" + rel.as_posix()] = p
    out["/data/hits_current.json"] = root / "data" / "hits_current.json"
    out["/data/neighbors.json"] = root / "data" / "neighbors.json"
    return out


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def put(session, name, data):
    for attempt in range(4):
        try:
            r = session.put(f"{GATEWAY}/{name}", data=data, timeout=120, verify=CA)
            if r.status_code == 201:
                return
            err = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            err = str(e)
        time.sleep(2 ** attempt)
    raise RuntimeError(f"upload failed for {name}: {err}")


def main(root: Path, source: str) -> int:
    found = files(root)
    missing = [p for p in REQUIRED if p not in found or not found[p].is_file() or found[p].stat().st_size == 0]
    if missing:
        print(f"publish: not publishing, missing {missing}")
        return 1
    session = requests.Session()
    prev = {}
    try:
        r = session.get(f"{GATEWAY}/manifest.json", timeout=60, verify=CA)
        if r.status_code == 200:
            prev = r.json().get("files", {})
    except (requests.RequestException, ValueError):
        prev = {}
    if prev and len(found) < 0.8 * len(prev):
        print(f"publish: not publishing, {len(found)} files against {len(prev)} last time")
        return 1
    hashes = {path: sha(p) for path, p in found.items()}
    have = set(prev.values())
    todo = {}
    for path, h in hashes.items():
        if h not in have:
            todo.setdefault(h, found[path])
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda kv: put(session, f"files/{kv[0]}", kv[1].read_bytes()), todo.items()))
    manifest = {"built": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "source": source,
                "files": hashes}
    put(session, "manifest.json", json.dumps(manifest, separators=(",", ":")).encode())
    print(f"publish: {len(hashes)} files, {len(todo)} uploaded, manifest written")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), os.environ.get("PUBLISH_SOURCE", "")))

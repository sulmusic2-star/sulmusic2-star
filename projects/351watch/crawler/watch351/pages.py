"""Which page of an agenda PDF an item sits on, so an alert can link straight to it (agenda.pdf#page=4).

The crawl keeps a document's text with its whitespace collapsed, so page breaks are gone by the time a hit
is stored. pdftotext (and tesseract) end every page with a form feed, so the page is found from the raw
extracted text: each page is cleaned the way the keyword matcher cleans the whole document, and the page
that holds the hit's snippet is the answer. A snippet that runs across a page break counts as the page
that holds its middle (the item itself, not the line before it).

Kept in its own module (and its own data file, data/hit_pages.json, written by tools/hit_pages.py) so the
hits contract and the daily engine's modules stay as they are.
"""
from __future__ import annotations

import re

from .keywords import clean_text

_ELLIPSIS = "…"
PROBE = 60   # characters of the snippet's start used to find it; long enough to be unique on a page
MIN_PROBE = 24


def _norm(s: str) -> str:
    return clean_text(s).lower()


def page_of(raw_text: str, snippet: str) -> int | None:
    """1-based page number of `snippet` in `raw_text` (pages split on form feeds), or None when the text
    has no page breaks, the snippet is not found, or it is found on more than one page (no guessing)."""
    if not raw_text or not snippet or "\f" not in raw_text:
        return None
    pages = [_norm(p) for p in raw_text.split("\f")]
    if len(pages) < 2:
        return None
    snip = _norm(snippet).rstrip(_ELLIPSIS).strip()
    if len(snip) < MIN_PROBE:
        probes = [snip] if snip else []
    else:
        # the start first; then a stretch from the middle, for a snippet whose start straddles a page break
        mid = len(snip) // 2
        probes = [snip[:PROBE], snip[mid:mid + PROBE]]
    for probe in probes:
        if not probe:
            continue
        found = [i + 1 for i, p in enumerate(pages) if probe in p]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None  # the same words on two pages (a repeated header, a continued item): say nothing
    # across a page break: the joined text has it, so the page where it starts is the answer
    joined, starts, pos = [], [], 0
    for p in pages:
        starts.append(pos)
        joined.append(p)
        pos += len(p) + 1
    text = " ".join(joined)
    probe = snip[:PROBE] if snip else ""
    if probe and text.count(probe) == 1:
        at = text.index(probe)
        page = 0
        for i, s in enumerate(starts):
            if s <= at:
                page = i + 1
        return page or None
    return None


def page_url(url: str, page: int | None) -> str:
    """The agenda link that opens at the item's page. Browsers' PDF viewers honour #page=N; a URL that
    already has a fragment, or a document that is not a PDF, is left as it is."""
    if not url or not page or "#" in url:
        return url
    return f"{url}#page={int(page)}"


_PDF = re.compile(r"\.pdf(?:$|[?#])", re.I)


def looks_pdf(url: str, text_source: str | None = None) -> bool:
    return (text_source in ("pdf", "ocr")) or bool(_PDF.search(url or ""))

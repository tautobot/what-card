#!/usr/bin/env python3
"""Build the bundled football-player-name dataset for the autocomplete.

This is a BUILD-TIME / offline tool — it is never called at request time. It produces
``whatcard/players/players.txt`` (one player name per line, sorted, deduped, UTF-8),
which the app loads and caches for the typeahead.

Two sources, matching the README "Data sources" section:

  transfermarkt  (default, PRIMARY, ~90k names)
    A single static CSV from the public ``salimt/football-datasets`` mirror. The
    ``player_name`` column carries a trailing " (id)" suffix which is stripped.
    Fast (single fetch, seconds), reliable, no auth. This is what ships bundled.

  wikidata       (SCALE PATH, ~390k names)
    Wikidata SPARQL, occupation = association football player (Q937857), paginated
    with LIMIT/OFFSET. Slow (several minutes), occasionally flaky (60s query cap,
    the odd 502) — so it runs offline with retry/backoff to *grow* the bundled file.
    Rows whose label is a bare Q-ID (no English label) are dropped.

Usage:
    poetry run python scripts/build_player_dataset.py                      # transfermarkt
    poetry run python scripts/build_player_dataset.py --source wikidata    # ~390k
    poetry run python scripts/build_player_dataset.py --source both        # merge+dedupe
    poetry run python scripts/build_player_dataset.py --out /some/path.txt

Merging: pass ``--merge`` to union with whatever is already in the output file
(useful to layer wikidata on top of the shipped transfermarkt base).
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

TRANSFERMARKT_CSV = (
    "https://raw.githubusercontent.com/salimt/football-datasets/main/"
    "datalake/transfermarkt/player_profiles/player_profiles.csv"
)
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"

# Sharded query: fetch football players born in a given YEAR. Year of birth (P569) is a
# cheap, indexed, well-distributed shard key — each shard is a small, SHALLOW query
# (no deep OFFSET), which is what makes the endpoint reliable. The union across ~130
# birth years covers essentially all players with a recorded DOB. This sidesteps the
# deep-LIMIT/OFFSET 504 storms that make the naive paginated query unusable past ~90k.
WIKIDATA_YEAR_QUERY = (
    "SELECT DISTINCT ?pLabel WHERE {{ "
    "?p wdt:P106 wd:Q937857 . "
    '?p wdt:P569 ?dob . FILTER(YEAR(?dob) = {year}) '
    'SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }} }}'
)

WIKIDATA_QUERY = (
    "SELECT ?pLabel WHERE {{ ?p wdt:P106 wd:Q937857 . "
    'SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }} }} '
    "LIMIT {limit} OFFSET {offset}"
)
USER_AGENT = "what-card/0.1 (player-dataset-builder; https://github.com/)"

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "whatcard" / "players" / "players.txt"

_ID_SUFFIX = re.compile(r"\s*\(\d+\)\s*$")     # transfermarkt " (12345)" suffix
_BARE_QID = re.compile(r"^Q\d+$")              # wikidata rows with no English label
_LEADING_JUNK = re.compile(r"^[\*\s\-_.]+")    # stray "* " / punctuation prefixes
_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)  # at least one (unicode) letter


def _clean(name: str) -> str:
    name = _ID_SUFFIX.sub("", (name or "").strip())
    name = _LEADING_JUNK.sub("", name).strip()
    # Reject rows that carry no actual letter (pure punctuation / numeric artifacts).
    if not _HAS_LETTER.search(name):
        return ""
    return name


def fetch_transfermarkt() -> set[str]:
    print(f"[transfermarkt] fetching {TRANSFERMARKT_CSV}", file=sys.stderr)
    req = urllib.request.Request(TRANSFERMARKT_CSV, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    names: set[str] = set()
    for row in reader:
        name = _clean(row.get("player_name", ""))
        if name and not _BARE_QID.match(name):
            names.add(name)
    print(f"[transfermarkt] {len(names)} distinct names", file=sys.stderr)
    return names


def fetch_wikidata(page_size: int = 5000, max_pages: int = 100) -> set[str]:
    """Paginate Wikidata for football-player labels.

    Smaller pages (5k) keep each JSON payload small enough to arrive intact — the public
    endpoint occasionally returns a truncated body on large (10k+) pages. A page that
    errors after all retries is SKIPPED (we advance the offset and continue) rather than
    aborting the whole run, so one bad page doesn't cost us the other ~380k names. We
    only stop on a page that genuinely returns fewer rows than requested (the true end).
    """
    names: set[str] = set()
    offset = 0
    for page in range(max_pages):
        query = WIKIDATA_QUERY.format(limit=page_size, offset=offset)
        url = f"{WIKIDATA_SPARQL}?{urllib.parse.urlencode({'format': 'json', 'query': query})}"
        page_names, raw_count, ok = _wikidata_page(url, page)
        if not ok:
            # Errored page (502/timeout/truncated JSON) — skip it, keep going.
            print(f"[wikidata] page {page} offset={offset} skipped (fetch failed)", file=sys.stderr)
            offset += page_size
            time.sleep(1.0)
            continue
        before = len(names)
        names.update(page_names)
        print(
            f"[wikidata] page {page} offset={offset} rows={raw_count} +{len(names) - before} "
            f"(total {len(names)})",
            file=sys.stderr,
        )
        # End-of-data is decided on the RAW binding count, not the deduped set: the
        # label service can return duplicate/blank labels within a page, so the deduped
        # size can dip below page_size while there's still more data to page through.
        if raw_count < page_size:
            break  # genuine last page (server returned fewer rows than requested)
        offset += page_size
        time.sleep(1.0)  # be polite to the public endpoint
    return names


def fetch_wikidata_sharded(
    year_from: int = 1900, year_to: int = 2012
) -> set[str]:
    """Fetch football-player labels via per-birth-year shards (reliable at scale).

    Each shard is one shallow query (players born in year Y) — small result, no deep
    OFFSET — so the endpoint answers quickly and rarely 504s. A shard that fails after
    all retries is skipped (we lose only that year, not the whole run). This is the
    strategy that actually reaches the full ~hundreds-of-thousands, unlike naive
    LIMIT/OFFSET which 504-storms past deep offsets.
    """
    names: set[str] = set()
    years = list(range(year_from, year_to + 1))
    for i, year in enumerate(years):
        query = WIKIDATA_YEAR_QUERY.format(year=year)
        url = f"{WIKIDATA_SPARQL}?{urllib.parse.urlencode({'format': 'json', 'query': query})}"
        page_names, raw_count, ok = _wikidata_page(url, page=year)
        if not ok:
            print(f"[wikidata] year {year} skipped (fetch failed)", file=sys.stderr)
            continue
        before = len(names)
        names.update(page_names)
        if i % 10 == 0 or raw_count > 3000:
            print(
                f"[wikidata] year {year} rows={raw_count} +{len(names) - before} "
                f"(total {len(names)})",
                file=sys.stderr,
            )
        time.sleep(0.3)  # be polite
    print(f"[wikidata] sharded fetch complete: {len(names)} distinct names", file=sys.stderr)
    return names


def _wikidata_page(url: str, page: int, attempts: int = 4) -> tuple[set[str], int, bool]:
    """Fetch one page. Returns ``(names, raw_count, ok)`` — ``raw_count`` is the number
    of result bindings the server returned (used to detect the true last page), and
    ``ok`` is False if every attempt failed (so the caller can skip vs. end)."""
    import json

    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            bindings = data.get("results", {}).get("bindings", [])
            out: set[str] = set()
            for b in bindings:
                raw = (b.get("pLabel", {}) or {}).get("value", "").strip()
                if _BARE_QID.match(raw):
                    continue
                label = _clean(raw)
                if label:
                    out.add(label)
            return out, len(bindings), True
        except Exception as exc:  # 502 / timeout / truncated — back off and retry
            wait = 2 ** attempt
            print(
                f"[wikidata] page {page} attempt {attempt} failed ({exc}); "
                f"retry in {wait}s",
                file=sys.stderr,
            )
            time.sleep(wait)
    print(f"[wikidata] page {page} gave up after {attempts} attempts", file=sys.stderr)
    return set(), 0, False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--source", choices=("transfermarkt", "wikidata", "both"), default="transfermarkt"
    )
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument(
        "--merge", action="store_true", help="union with existing names in --out"
    )
    ap.add_argument("--wikidata-pages", type=int, default=120)
    ap.add_argument(
        "--wikidata-strategy",
        choices=("sharded", "paged"),
        default="sharded",
        help="sharded (per-birth-year, reliable at scale) or paged (naive LIMIT/OFFSET, "
        "504-storms past deep offsets)",
    )
    args = ap.parse_args()

    names: set[str] = set()
    if args.merge and args.out.exists():
        existing = {ln.strip() for ln in args.out.read_text("utf-8").splitlines() if ln.strip()}
        names.update(existing)
        print(f"[merge] starting from {len(existing)} existing names", file=sys.stderr)

    if args.source in ("transfermarkt", "both"):
        names.update(fetch_transfermarkt())
    if args.source in ("wikidata", "both"):
        if args.wikidata_strategy == "sharded":
            names.update(fetch_wikidata_sharded())
        else:
            names.update(fetch_wikidata(max_pages=args.wikidata_pages))

    if not names:
        print("ERROR: no names collected — refusing to write an empty dataset", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(names, key=str.casefold)
    args.out.write_text("\n".join(ordered) + "\n", encoding="utf-8")
    print(f"[done] wrote {len(ordered)} names -> {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

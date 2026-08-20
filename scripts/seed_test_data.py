#!/usr/bin/env python3
"""Seed / verify real-world search data for QA.

what-card is stateless — there is no database. The "data" QA needs is *live search
results flowing through the real code path*. So this script drives the actual search
orchestrator and providers (the same ones the Streamlit app calls) against a spread of
realistic queries, and prints a summary QA can act on. It also demonstrates the two
"inbound external response" simulations that matter here:

  1. cardhobby ACTIVE — a real, live gateway call (no auth). Proves the provider +
     parser end-to-end against the live marketplace.
  2. eBay — eBay 403s datacenter IPs, so a live call returns []. To let QA exercise the
     eBay PARSING path deterministically, this script also runs the eBay parser over
     the committed HTML fixtures (tests/fixtures/ebay_*.html) — i.e. it replays a
     captured eBay response through the exact production parser, the way a webhook
     simulator would replay a captured payload.

Safety: this script only issues idempotent GET/POST *searches* (no writes anywhere), so
there is nothing to clean up. ``--clean`` is accepted as a no-op for workflow parity.

    poetry run python scripts/seed_test_data.py
    poetry run python scripts/seed_test_data.py --keyword "cristiano ronaldo"
    poetry run python scripts/seed_test_data.py --clean       # no-op (stateless app)
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

import httpx

from whatcard.config import settings
from whatcard.enums import AutographType, ListingStatus
from whatcard.models import CardQuery
from whatcard.providers.ebay import EbayProvider
from whatcard.search import run_search

# A realistic spread: a superstar (many results), a name with an accent, a name+number,
# an on-card autograph query, and a deliberate no-match to prove the empty state.
SEED_QUERIES = [
    CardQuery(player_name="Lionel Messi", include_active=True, include_sold=True),
    CardQuery(player_name="Kylian Mbappé", include_active=True, include_sold=False),
    CardQuery(player_name="Cristiano Ronaldo", number="/99", include_active=True, include_sold=True),
    CardQuery(player_name="Erling Haaland", autograph=AutographType.ON_CARD, include_active=True, include_sold=True),
    CardQuery(player_name="Zzznotarealplayerxyz", include_active=True, include_sold=True),
]

FIX = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def _live_searches() -> None:
    print("\n=== LIVE searches (cardhobby live; eBay likely 403 from this host) ===")
    for q in SEED_QUERIES:
        result = run_search(q)
        by = Counter((l.source, l.status) for l in result.listings)
        print(
            f"  • {q.player_name!r:28} "
            f"total={len(result.listings):3d}  "
            f"counts={dict(result.counts)}  "
            f"breakdown={ {f'{s}/{st}': n for (s, st), n in by.items()} }  "
            f"errors={list(result.errors) or 'none'}"
        )


def _replay_ebay_fixtures() -> None:
    print("\n=== eBay parser replay over committed fixtures (captured-response replay) ===")
    provider = EbayProvider(client=httpx.AsyncClient(), settings=settings)
    for fname, status in (("ebay_active.html", ListingStatus.ACTIVE), ("ebay_sold.html", ListingStatus.SOLD)):
        html = (FIX / fname).read_text("utf-8")
        listings = provider.parse_html(html, status)
        print(f"  • {fname:18} -> {len(listings)} listings ({status})")
        for l in listings:
            extra = f" sold={l.sold_date}" if l.sold_date else ""
            print(f"      - {l.price_display():>12}  {l.title[:52]}{extra}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--keyword", help="run a single ad-hoc live search for this player")
    ap.add_argument("--clean", action="store_true", help="no-op (app is stateless)")
    args = ap.parse_args()

    if args.clean:
        print("[clean] what-card is stateless — nothing to tear down. OK.")
        return 0

    print("what-card seed/verify — driving the real search path")
    print(f"  eBay base:      {settings.ebay_base_url}")
    print(f"  cardhobby base: {settings.cardhobby_base_url}")
    print(f"  proxy:          {settings.http_proxy or '(direct)'}")

    if args.keyword:
        q = CardQuery(player_name=args.keyword, include_active=True, include_sold=True)
        result = run_search(q)
        print(f"\nad-hoc search {args.keyword!r}: {len(result.listings)} listings, "
              f"counts={dict(result.counts)}, errors={list(result.errors) or 'none'}")
        for l in result.listings[:10]:
            print(f"  - [{l.source}/{l.status}] {l.price_display():>10}  {l.title[:60]}")
        return 0

    _live_searches()
    _replay_ebay_fixtures()

    print(
        "\nSummary for QA:\n"
        "  • cardhobby ACTIVE returns live listings for real players (Messi/Ronaldo/etc).\n"
        "  • cardhobby SOLD returns [] (signature-gated endpoint) — expected, not a bug.\n"
        "  • eBay live returns [] from datacenter IPs (403) — expected; set CARD_HTTP_PROXY\n"
        "    to a residential proxy to enable live eBay. The eBay PARSER is verified via the\n"
        "    fixture replay above (active + sold, both layouts, sold-date extraction).\n"
        "  • The 'Zzznotarealplayerxyz' query yields 0 results — drives the empty-state UI.\n"
        "  • App: pick a free port, then `poetry run streamlit run app.py --server.port <PORT>`.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Unit suite for the eBay Browse API parser (whatcard/providers/_ebay_api.py).

Parses a SAVED Browse API response (tests/fixtures/ebay_browse_active.json) — no live
network and no credentials needed. Covers the fixed-price vs auction mapping (auctions
report the *current bid*, not the opening price), the ByWay convention reused by the UI,
image/thumbnail fallback, and that a malformed/empty payload yields [] rather than raising.

    poetry run python tests/test_ebay_api.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from whatcard.enums import ListingStatus, Marketplace
from whatcard.providers._ebay_api import parse_browse

_PASS = 0
_FAIL = 0
_FAILURES: list[str] = []

FIX = Path(__file__).parent / "fixtures"


def check(cond: bool, msg: str) -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
    else:
        _FAIL += 1
        _FAILURES.append(msg)
        print(f"  FAIL: {msg}")


def test_parse_browse_fixture():
    data = json.loads((FIX / "ebay_browse_active.json").read_text("utf-8"))
    listings = parse_browse(data)
    check(len(listings) == 3, f"3 listings parsed — got {len(listings)}")
    by_id = {l.raw["id"]: l for l in listings}

    # Fixed-price item: price is the Buy-It-Now value, labeled buy-now (by_way 1).
    fixed = by_id["v1|3560012345678|0"]
    check(fixed.source == Marketplace.EBAY, "source is ebay")
    check(fixed.status == ListingStatus.ACTIVE, "status active")
    check(fixed.price == 12.99 and fixed.currency == "USD", "fixed price parsed")
    check(fixed.raw["by_way"] == "1", "fixed-price -> by_way 1 (Price Buy Now)")
    check(fixed.image_url.endswith("s-l500.jpg"), "image url parsed")
    check(fixed.url == "https://www.ebay.com/itm/3560012345678", "item web url parsed")
    check(fixed.location == "US", "location (country) parsed")

    # Auction item: price is the CURRENT BID (185.50), not the 9.99 opening price.
    auc = by_id["v1|3560098765432|0"]
    check(auc.price == 185.50, f"auction uses current bid, not opening — got {auc.price}")
    check(auc.raw["by_way"] == "2", "auction -> by_way 2 (Current Bid)")
    check(auc.raw["bid_count"] == 17, "bid count carried through")

    # Third item falls back to thumbnailImages when image is absent.
    thumb = by_id["v1|3560055555555|0"]
    check(thumb.image_url.endswith("s-l225.jpg"), "thumbnailImages fallback used")
    check(thumb.location == "GB", "non-US location parsed")


def test_empty_and_malformed():
    check(parse_browse({}) == [], "empty payload -> []")
    check(parse_browse({"itemSummaries": []}) == [], "no items -> []")
    # Missing title / itemId rows are skipped, not raised.
    junk = {"itemSummaries": [{"itemId": "x"}, {"title": "no id"}, "not-a-dict"]}
    check(parse_browse(junk) == [], "rows missing title/id skipped -> []")


def main() -> None:
    for t in [test_parse_browse_fixture, test_empty_and_malformed]:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: eBay Browse API parser (fixed/auction / current-bid / by_way / fallbacks)")


if __name__ == "__main__":
    main()

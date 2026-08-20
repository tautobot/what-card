"""Unit suite for the eBay provider parser (whatcard/providers/ebay.py).

Parses SAVED HTML fixtures (tests/fixtures/ebay_active.html / ebay_sold.html) — no live
network (eBay 403s datacenter IPs, so a live capture isn't reproducible in CI). The
fixtures exercise both the modern .s-card__* and legacy .s-item__* layouts, the empty
"Shop on eBay" template row, currency detection, price ranges, and sold-date parsing.
Also covers the contract that a blocked/empty page yields [] rather than raising.

    poetry run python tests/test_ebay_provider.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx

from whatcard.config import settings
from whatcard.enums import ListingStatus, Marketplace
from whatcard.providers.ebay import EbayProvider, _parse_price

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


def _provider() -> EbayProvider:
    return EbayProvider(client=httpx.AsyncClient(), settings=settings)


def test_parse_price():
    check(_parse_price("$249.99") == (249.99, "USD"), "USD parsed")
    check(_parse_price("£85.50") == (85.5, "GBP"), "GBP parsed")
    check(_parse_price("$1,200.00 to $1,500.00") == (1200.0, "USD"), "range takes low end")
    check(_parse_price("US $5.50") == (5.5, "USD"), "US $ detected")
    check(_parse_price(None) == (None, None), "None -> (None, None)")
    check(_parse_price("Best offer") == (None, None), "no digits -> (None, None)")


def test_parse_active_fixture():
    html = (FIX / "ebay_active.html").read_text("utf-8")
    listings = _provider().parse_html(html, ListingStatus.ACTIVE)
    # 3 real items — the empty "Shop on eBay" template row must be skipped.
    check(len(listings) == 3, f"active fixture yields 3 (template skipped) — got {len(listings)}")
    titles = [l.title for l in listings]
    check(not any("Shop on eBay" in t for t in titles), "empty template row skipped")
    modern = listings[0]
    check(modern.source == Marketplace.EBAY, "source is ebay")
    check(modern.title.startswith("2023 Topps Chrome"), "modern .s-card title parsed")
    check(modern.price == 249.99 and modern.currency == "USD", "modern price+currency")
    check(modern.image_url.endswith("s-l500.jpg"), "modern image uses data-src")
    check(modern.url == "https://www.ebay.com/itm/2001", "modern link href parsed")
    check(modern.location == "from United States", "modern location parsed")
    # Legacy .s-item item with a GBP price.
    gbp = [l for l in listings if l.currency == "GBP"]
    check(len(gbp) == 1 and gbp[0].price == 85.5, "legacy .s-item GBP price parsed")


def test_parse_sold_fixture():
    html = (FIX / "ebay_sold.html").read_text("utf-8")
    listings = _provider().parse_html(html, ListingStatus.SOLD)
    check(len(listings) == 2, f"sold fixture yields 2 — got {len(listings)}")
    for l in listings:
        check(l.status == ListingStatus.SOLD, "status sold")
    dates = sorted(l.sold_date for l in listings)
    check(dates == ["Aug 3, 2026", "Jul 15, 2026"], f"sold dates parsed (got {dates})")


def test_empty_and_block_html():
    p = _provider()
    check(p.parse_html("<html><body></body></html>", ListingStatus.ACTIVE) == [],
          "no result items -> []")
    # A 403 block page has no listing markup — must degrade to [].
    block = "<html><head><title>Error Page | eBay</title></head><body>Something went wrong</body></html>"
    check(p.parse_html(block, ListingStatus.ACTIVE) == [], "block page -> [] (no raise)")


def test_url_building():
    p = _provider()
    active = p._build_url("messi card", ListingStatus.ACTIVE)
    sold = p._build_url("messi card", ListingStatus.SOLD)
    check("_nkw=messi+card" in active, "keyword url-encoded")
    check("LH_BIN=1" in active, "active biases to Buy-It-Now")
    check("LH_Sold=1" in sold and "LH_Complete=1" in sold, "sold uses Sold+Complete params")


def main() -> None:
    tests = [
        test_parse_price,
        test_parse_active_fixture,
        test_parse_sold_fixture,
        test_empty_and_block_html,
        test_url_building,
    ]
    for t in tests:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: eBay parser (modern/legacy layouts / template-skip / sold-date / block)")


if __name__ == "__main__":
    main()

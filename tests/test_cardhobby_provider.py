"""Unit suite for the cardhobby provider parser (whatcard/providers/cardhobby.py).

Parses a SAVED gateway-JSON fixture (tests/fixtures/cardhobby_active.json) — no live
network. Also covers the graceful-degradation paths the base-provider contract
requires: a signature-rejected response (result==0) and a None response must both
yield [] rather than raise.

    poetry run python tests/test_cardhobby_provider.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from whatcard.config import settings
from whatcard.enums import ListingStatus, Marketplace
from whatcard.providers.cardhobby import CardHobbyProvider, _to_float

_PASS = 0
_FAIL = 0
_FAILURES: list[str] = []

FIXTURE = Path(__file__).parent / "fixtures" / "cardhobby_active.json"


def check(cond: bool, msg: str) -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
    else:
        _FAIL += 1
        _FAILURES.append(msg)
        print(f"  FAIL: {msg}")


def _provider() -> CardHobbyProvider:
    # A never-used client — parsing does not touch the network.
    return CardHobbyProvider(client=httpx.AsyncClient(), settings=settings)


def test_to_float():
    check(_to_float("1.00") == 1.0, "'1.00' -> 1.0")
    check(_to_float("1,234.50") == 1234.5, "comma-thousands parsed")
    check(_to_float(None) is None, "None -> None")
    check(_to_float("abc") is None, "non-numeric -> None")


def test_parse_active_fixture():
    data = json.loads(FIXTURE.read_text("utf-8"))
    listings = _provider().parse_response(data, ListingStatus.ACTIVE)
    check(len(listings) == 5, f"fixture yields 5 listings (got {len(listings)})")
    first = listings[0]
    check(first.source == Marketplace.CARDHOBBY, "source is cardhobby")
    check(first.status == ListingStatus.ACTIVE, "status active")
    check(first.title != "", "title populated")
    check(first.price is not None, "price populated")
    check(first.currency == "USD", "prefers USD (gateway pre-converts)")
    check(first.url.startswith("https://") and "productDetail?id=" in first.url,
          "detail URL built with item id")
    check(first.image_url and first.image_url.startswith("https://images.cardhobby.com"),
          "image_url points at the cardhobby CDN")
    check(first.raw.get("price_cny") is not None, "raw keeps original CNY price")


def test_rejected_response_returns_empty():
    # The sold index rejects unsigned requests with result==0 / "illegal request".
    rejected = {"data": None, "msg": "非法请求!", "result": 0}
    listings = _provider().parse_response(rejected, ListingStatus.SOLD)
    check(listings == [], "result==0 rejection -> [] (graceful, no raise)")


def test_none_response_returns_empty():
    check(_provider().parse_response(None, ListingStatus.ACTIVE) == [], "None -> []")


def test_missing_item_fields_skipped():
    # An item with no ID or no title must be skipped, not crash the batch.
    payload = {
        "result": 1,
        "data": {
            "PagedMarketItemList": [
                {"ID": None, "Title": "no id"},
                {"ID": 5, "Title": ""},
                {"ID": 7, "Title": "Good One", "USD_Price": "2.50"},
            ]
        },
    }
    listings = _provider().parse_response(payload, ListingStatus.ACTIVE)
    check(len(listings) == 1, f"only the valid item survives (got {len(listings)})")
    check(listings[0].title == "Good One", "valid item parsed")
    check(listings[0].price == 2.5, "USD price parsed")


def main() -> None:
    tests = [
        test_to_float,
        test_parse_active_fixture,
        test_rejected_response_returns_empty,
        test_none_response_returns_empty,
        test_missing_item_fields_skipped,
    ]
    for t in tests:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: cardhobby parser (fixture / rejection / None / bad-item)")


if __name__ == "__main__":
    main()

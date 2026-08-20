"""Unit suite for the cardhobby provider (whatcard/providers/cardhobby.py) + its
signing (_cardhobby_sign) and relevance filter (_relevance).

Parses SAVED gateway-JSON fixtures — no live network. Covers:
  * the request signature (deterministic MD5 over the alpha-sorted param set + salt),
  * active + sold parsing from real captured responses,
  * the relevance filter dropping off-target (basketball / Marvel) cards while keeping
    the searched player — including a Chinese-only-name card,
  * graceful degradation (result==0 rejection, None response) → [] not raise.

    poetry run python tests/test_cardhobby_provider.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from whatcard.config import settings
from whatcard.enums import ListingStatus, Marketplace
from whatcard.providers._cardhobby_sign import build_signed_params, sign
from whatcard.providers._relevance import filter_relevant, title_matches_player
from whatcard.providers.cardhobby import CardHobbyProvider, _to_float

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


def _provider() -> CardHobbyProvider:
    return CardHobbyProvider(client=httpx.AsyncClient(), settings=settings)


# ── signing ──────────────────────────────────────────────────────────────────
def test_sign_is_deterministic_and_md5_shaped():
    p = {"PageIndex": 1, "PageSize": 20, "SearchJson": "", "Sort": "EffectiveTimeStamp",
         "SortType": "asc", "Lag": "en", "SearchKey": "messi"}
    a1 = sign(p)
    a2 = sign(dict(reversed(list(p.items()))))  # order-independent (alpha-sorted inside)
    check(a1 == a2, "sign() is key-order independent (params are alpha-sorted)")
    check(len(a1) == 32 and all(c in "0123456789abcdef" for c in a1), "sign() is a 32-hex md5")


def test_build_signed_params_includes_searchkey():
    body, auth = build_signed_params("messi", 1, 5)
    check(body["SearchKey"] == "messi", "SearchKey set in body")
    check(body["PageSize"] == 5 and body["PageIndex"] == 1, "paging set")
    check(auth == sign(body), "auth matches sign(body)")
    body2, _ = build_signed_params(None, 1, 5)
    check("SearchKey" not in body2, "no SearchKey when key is None (unfiltered catalog)")


# ── relevance filter ─────────────────────────────────────────────────────────
def test_relevance_matches_latin_surname():
    check(title_matches_player("2026 Panini Lionel Messi base", "Lionel Messi"), "surname match")
    check(title_matches_player("Topps Kylian Mbappe PSG", "Kylian Mbappe"), "mbappe surname (accent-folded)")
    check(not title_matches_player("Zion Williamson NBA rookie", "Lionel Messi"), "basketball card rejected")
    check(not title_matches_player("Marvel Disney base", "Lionel Messi"), "marvel card rejected")


def test_relevance_matches_chinese_alias():
    check(title_matches_player("2024 Topps 梅西 欧冠 折射", "Lionel Messi"), "chinese-only Messi (梅西) matches")
    check(title_matches_player("姆巴佩 base", "Kylian Mbappe"), "chinese-only Mbappe (姆巴佩) matches")


def test_relevance_filter_on_mixed_fixture():
    # cardhobby_mixed.json has 6 items: 3 Messi (incl. one Chinese-only-name) + Zion +
    # Marvel + Anthony Davis. Only the 3 Messi cards should survive.
    data = json.loads((FIX / "cardhobby_mixed.json").read_text("utf-8"))
    parsed = _provider().parse_response(data, ListingStatus.ACTIVE)
    check(len(parsed) == 6, f"fixture parses all 6 raw items (got {len(parsed)})")
    kept = filter_relevant(parsed, "Lionel Messi")
    check(len(kept) == 3, f"relevance keeps exactly the 3 Messi cards (got {len(kept)})")
    titles = " || ".join(l.title for l in kept)
    check("Zion" not in titles and "Marvel" not in titles and "Davis" not in titles,
          "basketball/Marvel noise dropped")
    check(any("梅西" in l.title and "Lionel" not in l.title for l in kept),
          "the Chinese-only-name Messi card is kept")


# ── parsing ──────────────────────────────────────────────────────────────────
def test_to_float():
    check(_to_float("1.00") == 1.0, "'1.00' -> 1.0")
    check(_to_float("1,234.50") == 1234.5, "comma-thousands parsed")
    check(_to_float(None) is None, "None -> None")
    check(_to_float("abc") is None, "non-numeric -> None")


def test_parse_active_fixture():
    data = json.loads((FIX / "cardhobby_active.json").read_text("utf-8"))
    listings = _provider().parse_response(data, ListingStatus.ACTIVE)
    check(len(listings) >= 1, "active fixture yields listings")
    first = listings[0]
    check(first.source == Marketplace.CARDHOBBY, "source is cardhobby")
    check(first.status == ListingStatus.ACTIVE, "status active")
    check("Messi" in first.title or "梅西" in first.title, "active fixture is real Messi data")
    check(first.currency == "USD" and first.price is not None, "USD price populated")
    check("/#/carddetails/" in (first.url or ""), "detail URL built")
    check(first.sold_date is None, "active listing has no sold_date")


def test_parse_sold_fixture():
    data = json.loads((FIX / "cardhobby_sold.json").read_text("utf-8"))
    listings = _provider().parse_response(data, ListingStatus.SOLD)
    check(len(listings) >= 1, "sold fixture yields listings")
    for l in listings:
        check(l.status == ListingStatus.SOLD, "status sold")
        check(l.sold_date is not None, "sold listing carries sold_date (from LastOnTime)")


def test_rejected_response_returns_empty():
    rejected = {"data": None, "msg": "非法请求!", "result": 0}
    check(_provider().parse_response(rejected, ListingStatus.SOLD) == [], "result==0 -> []")


def test_none_response_returns_empty():
    check(_provider().parse_response(None, ListingStatus.ACTIVE) == [], "None -> []")


def test_missing_item_fields_skipped():
    payload = {"result": 1, "data": {"PagedMarketItemList": [
        {"ID": None, "Title": "no id"},
        {"ID": 5, "Title": ""},
        {"ID": 7, "Title": "Good One", "USD_Price": "2.50"},
    ]}}
    listings = _provider().parse_response(payload, ListingStatus.ACTIVE)
    check(len(listings) == 1 and listings[0].title == "Good One", "only the valid item survives")


def main() -> None:
    tests = [
        test_sign_is_deterministic_and_md5_shaped,
        test_build_signed_params_includes_searchkey,
        test_relevance_matches_latin_surname,
        test_relevance_matches_chinese_alias,
        test_relevance_filter_on_mixed_fixture,
        test_to_float,
        test_parse_active_fixture,
        test_parse_sold_fixture,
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
    print("OK: cardhobby signing + relevance + active/sold parsing + graceful degradation")


if __name__ == "__main__":
    main()

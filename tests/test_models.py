"""Unit suite for the normalized domain models (whatcard/models.py).

Plain-script convention (matches ls-1x). Covers CardQuery validation/normalization +
keyword building, and CardListing price display.

    poetry run python tests/test_models.py
"""

from __future__ import annotations

import sys

from pydantic import ValidationError

from whatcard.enums import AutographType, ListingStatus
from whatcard.models import CardListing, CardQuery

_PASS = 0
_FAIL = 0
_FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
    else:
        _FAIL += 1
        _FAILURES.append(msg)
        print(f"  FAIL: {msg}")


def test_player_name_trimmed():
    q = CardQuery(player_name="  Lionel Messi  ")
    check(q.player_name == "Lionel Messi", "player_name is trimmed")


def test_blank_player_name_rejected():
    try:
        CardQuery(player_name="   ")
        check(False, "blank player_name should raise ValidationError")
    except ValidationError:
        check(True, "blank player_name raises ValidationError")


def test_blank_number_becomes_none():
    check(CardQuery(player_name="x", number="   ").number is None, "blank number -> None")
    check(CardQuery(player_name="x", number="/99").number == "/99", "number kept")
    check(CardQuery(player_name="x", number=10).number == "10", "int number -> str")


def test_autograph_validation():
    check(CardQuery(player_name="x", autograph="oncard").autograph == "oncard", "oncard ok")
    check(CardQuery(player_name="x", autograph="STICKER").autograph == "sticker", "sticker lowercased")
    check(CardQuery(player_name="x", autograph="").autograph == AutographType.ANY, "'' -> Any")
    try:
        CardQuery(player_name="x", autograph="onsticker")
        check(False, "invalid autograph should raise")
    except ValidationError:
        check(True, "invalid autograph raises ValidationError")


def test_keyword_builds_from_parts():
    q = CardQuery(player_name="Lionel Messi", number="/99", autograph="oncard")
    check(q.keyword() == "Lionel Messi /99 on-card auto", f"keyword oncard (got {q.keyword()!r})")
    q2 = CardQuery(player_name="Messi", autograph="sticker")
    check(q2.keyword() == "Messi sticker auto", f"keyword sticker (got {q2.keyword()!r})")
    q3 = CardQuery(player_name="Messi")
    check(q3.keyword() == "Messi", "keyword bare name only")


def test_default_filters_on():
    q = CardQuery(player_name="x")
    check(q.include_active is True and q.include_sold is True, "both filters default True")


def test_listing_price_display():
    check(
        CardListing(source="ebay", title="t", price=199.99, currency="USD").price_display()
        == "$199.99",
        "USD price display uses $",
    )
    check(
        CardListing(source="cardhobby", title="t", price=1.0, currency="CNY").price_display()
        == "¥1.00",
        "CNY price display uses ¥",
    )
    check(
        CardListing(source="ebay", title="t", price=None).price_display() == "—",
        "None price -> em dash (never raises)",
    )
    check(
        CardListing(source="x", title="t", price=5.5, currency="ZZZ").price_display()
        == "5.50 ZZZ",
        "unknown currency falls back to code suffix",
    )


def test_listing_defaults():
    l = CardListing(source="ebay", title="t")
    check(l.status == ListingStatus.ACTIVE, "listing defaults to active")
    check(l.raw == {}, "listing raw defaults to empty dict")


def main() -> None:
    tests = [
        test_player_name_trimmed,
        test_blank_player_name_rejected,
        test_blank_number_becomes_none,
        test_autograph_validation,
        test_keyword_builds_from_parts,
        test_default_filters_on,
        test_listing_price_display,
        test_listing_defaults,
    ]
    for t in tests:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: CardQuery validation/keyword + CardListing display")


if __name__ == "__main__":
    main()

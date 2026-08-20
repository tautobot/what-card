"""Integration suite for the search orchestrator (whatcard/search.py).

Verifies the fan-out contract: results from all providers are merged, and one provider
raising does NOT sink the others — it's recorded in ``errors`` and treated as empty.
Uses stub providers (monkeypatched build_providers) so there's no live network.

    poetry run python tests/test_search.py
"""

from __future__ import annotations

import asyncio
import sys

import whatcard.search as search_mod
from whatcard.enums import ListingStatus
from whatcard.models import CardListing, CardQuery
from whatcard.providers.base import BaseProvider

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


class _GoodProvider(BaseProvider):
    source_name = "good"

    async def search(self, query: CardQuery) -> list[CardListing]:
        return [
            CardListing(source="good", title="A", price=1.0, status=ListingStatus.ACTIVE),
            CardListing(source="good", title="B", price=2.0, status=ListingStatus.SOLD),
        ]


class _EmptyProvider(BaseProvider):
    source_name = "empty"

    async def search(self, query: CardQuery) -> list[CardListing]:
        return []


class _RaisingProvider(BaseProvider):
    source_name = "boom"

    async def search(self, query: CardQuery) -> list[CardListing]:
        raise RuntimeError("simulated provider crash")


def _install(providers):
    search_mod.build_providers = lambda settings, client: providers


def test_merges_all_providers():
    _install([_GoodProvider(), _EmptyProvider()])
    result = asyncio.run(search_mod.search(CardQuery(player_name="messi")))
    check(len(result.listings) == 2, f"merges provider results (got {len(result.listings)})")
    check(result.counts == {"good": 2, "empty": 0}, f"per-source counts (got {result.counts})")
    check(result.errors == {}, "no errors when all providers succeed")


def test_one_provider_raising_does_not_sink_others():
    _install([_GoodProvider(), _RaisingProvider()])
    result = asyncio.run(search_mod.search(CardQuery(player_name="messi")))
    check(len(result.listings) == 2, "good provider's results survive a sibling crash")
    check("boom" in result.errors, "crashing provider recorded in errors")
    check(result.counts.get("boom") == 0, "crashing provider counts as 0")
    check("simulated provider crash" in result.errors["boom"], "error message captured")


def test_run_search_sync_wrapper():
    _install([_GoodProvider()])
    result = search_mod.run_search(CardQuery(player_name="messi"))
    check(len(result.listings) == 2, "sync run_search wrapper returns merged results")


def main() -> None:
    tests = [
        test_merges_all_providers,
        test_one_provider_raising_does_not_sink_others,
        test_run_search_sync_wrapper,
    ]
    for t in tests:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: search orchestrator (merge / resilient-fan-out / sync-wrapper)")


if __name__ == "__main__":
    main()

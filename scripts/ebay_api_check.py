"""Smoke-test the eBay Browse API integration with your configured keyset.

    poetry run python scripts/ebay_api_check.py "lionel messi"

Reads CARD_EBAY_CLIENT_ID / CARD_EBAY_CLIENT_SECRET (+ CARD_EBAY_API_BASE /
CARD_EBAY_MARKETPLACE_ID) from your .env / environment, mints an OAuth application token,
and runs one item_summary/search — printing the normalized listings.

Sandbox keys (CARD_EBAY_API_BASE=https://api.sandbox.ebay.com) have only test inventory,
so a real query may return few/no items; a successful token + HTTP 200 still confirms the
wiring. Use a PRODUCTION keyset for real data.
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from whatcard.config import settings
from whatcard.providers import _ebay_api


async def main(keyword: str) -> int:
    if not (settings.ebay_client_id and settings.ebay_client_secret):
        print(
            "No keyset configured. Set CARD_EBAY_CLIENT_ID and CARD_EBAY_CLIENT_SECRET in "
            ".env (and CARD_EBAY_API_BASE=https://api.sandbox.ebay.com for sandbox keys)."
        )
        return 2
    api_base = settings.ebay_api_base.rstrip("/")
    print(f"API base    : {api_base}")
    print(f"Marketplace : {settings.ebay_marketplace_id}")
    async with httpx.AsyncClient(follow_redirects=True, proxy=settings.http_proxy or None) as client:
        token = await _ebay_api._get_app_token(
            client, api_base, settings.ebay_client_id, settings.ebay_client_secret,
            settings.http_timeout,
        )
        if not token:
            print(
                "OAuth FAILED — check the keyset / API base (see logged reason above). "
                "Sandbox keys require CARD_EBAY_API_BASE=https://api.sandbox.ebay.com."
            )
            return 1
        print(f"OAuth OK    — token {token[:12]}… ({len(token)} chars)")
        listings = await _ebay_api.search_active(
            client,
            api_base=api_base,
            marketplace_id=settings.ebay_marketplace_id,
            client_id=settings.ebay_client_id,
            client_secret=settings.ebay_client_secret,
            keyword=keyword,
            limit=10,
            timeout=settings.http_timeout,
        )
    if listings is None:
        print("Search FAILED (see logged reason above).")
        return 1
    print(f"Search OK   — {len(listings)} active listing(s) for {keyword!r}:")
    for listing in listings[:10]:
        bid = " (auction)" if listing.raw.get("by_way") == "2" else ""
        print(f"  {listing.price_display():>10}{bid}  {listing.title[:70]}")
        print(f"             {listing.url}")
    if not listings:
        print(
            "(0 items — expected on sandbox, which has only test inventory. The token + "
            "HTTP 200 confirm the integration works; use a PRODUCTION keyset for real data.)"
        )
    return 0


if __name__ == "__main__":
    kw = sys.argv[1] if len(sys.argv) > 1 else "lionel messi"
    raise SystemExit(asyncio.run(main(kw)))

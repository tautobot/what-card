"""eBay Browse API client — the official route for ACTIVE listings.

Flow: an OAuth **client-credentials** (application) token → Browse API
``/buy/browse/v1/item_summary/search``. Requires a PRODUCTION keyset from
developer.ebay.com, supplied via settings:

  CARD_EBAY_CLIENT_ID      eBay "App ID"  / OAuth Client ID
  CARD_EBAY_CLIENT_SECRET  eBay "Cert ID" / OAuth Client Secret

Notes / limitations:
  * Browse returns **active** listings only. Sold/completed comps are not available
    here (the Finding API is retired; Marketplace Insights is access-restricted), so
    the provider keeps using the HTML scraper for sold.
  * The application token (~2 h TTL) is cached in-process and reused across searches.
  * ``search_active`` returns ``None`` on any error (so the caller can fall back to the
    scraper) and ``[]`` when the API succeeded but matched nothing.
"""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx
import structlog

from whatcard.enums import ListingStatus, Marketplace
from whatcard.models import CardListing

logger = structlog.get_logger()

_OAUTH_PATH = "/identity/v1/oauth2/token"
_SEARCH_PATH = "/buy/browse/v1/item_summary/search"
_SCOPE = "https://api.ebay.com/oauth/api_scope"  # public-data scope (same for sandbox)

# In-process application-token cache: client_id -> (token, expiry_epoch_seconds).
# Survives Streamlit reruns (module stays imported); independent of the httpx client,
# which search.py recreates per request.
_token_cache: dict[str, tuple[str, float]] = {}


def _to_float(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


async def _get_app_token(
    client: httpx.AsyncClient, api_base: str, client_id: str, client_secret: str, timeout: float
) -> str | None:
    """Return a cached-or-freshly-minted application access token, or None on failure."""
    cached = _token_cache.get(client_id)
    if cached and cached[1] > time.time():
        return cached[0]
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    try:
        resp = await client.post(
            f"{api_base}{_OAUTH_PATH}",
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials", "scope": _SCOPE},
            timeout=timeout,
        )
    except Exception:
        logger.exception("ebay_oauth_error")
        return None
    if resp.status_code != 200:
        # 400/401 here usually means a bad/typo'd keyset or a sandbox key against prod.
        logger.warning("ebay_oauth_rejected", status=resp.status_code, body=resp.text[:300])
        return None
    data = resp.json()
    token = data.get("access_token")
    if not token:
        logger.warning("ebay_oauth_no_token", body=str(data)[:200])
        return None
    # Refresh ~2 min early to avoid using a token that expires mid-request.
    ttl = max(int(data.get("expires_in", 7200)) - 120, 60)
    _token_cache[client_id] = (token, time.time() + ttl)
    return token


async def search_active(
    client: httpx.AsyncClient,
    *,
    api_base: str,
    marketplace_id: str,
    client_id: str,
    client_secret: str,
    keyword: str,
    limit: int,
    timeout: float,
) -> list[CardListing] | None:
    """ACTIVE listings for ``keyword`` via Browse API.

    Returns ``None`` on error (caller may fall back to the scraper); ``[]`` on a
    successful-but-empty search.
    """
    token = await _get_app_token(client, api_base, client_id, client_secret, timeout)
    if not token:
        return None
    try:
        resp = await client.get(
            f"{api_base}{_SEARCH_PATH}",
            headers={
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
                "Content-Type": "application/json",
            },
            params={"q": keyword, "limit": min(int(limit), 200)},
            timeout=timeout,
        )
    except Exception:
        logger.exception("ebay_api_error", keyword=keyword)
        return None
    if resp.status_code == 401:
        # Token stale/revoked — drop it so the next call re-mints, then fall back now.
        _token_cache.pop(client_id, None)
        logger.warning("ebay_api_unauthorized", body=resp.text[:300])
        return None
    if resp.status_code != 200:
        logger.warning("ebay_api_http_error", status=resp.status_code, body=resp.text[:300])
        return None
    try:
        return parse_browse(resp.json())
    except Exception:
        logger.exception("ebay_api_parse_error")
        return None


def parse_browse(payload: dict) -> list[CardListing]:
    """Parse a Browse API ``item_summary/search`` response into normalized listings.

    Split out so it can be unit-tested against a saved fixture (see
    ``tests/fixtures/ebay_browse_active.json``).
    """
    listings: list[CardListing] = []
    for it in (payload or {}).get("itemSummaries") or []:
        if isinstance(it, dict):
            listing = _parse_item(it)
            if listing:
                listings.append(listing)
    return listings


def _parse_item(it: dict) -> CardListing | None:
    title = (it.get("title") or "").strip()
    item_id = it.get("itemId")
    if not title or not item_id:
        return None
    buying = it.get("buyingOptions") or []
    is_auction = "AUCTION" in buying
    # For auctions the meaningful figure is the current bid; else the fixed/Buy-It-Now price.
    price_obj = it.get("currentBidPrice") if (is_auction and it.get("currentBidPrice")) else it.get("price")
    price_obj = price_obj or {}
    image = (it.get("image") or {}).get("imageUrl")
    if not image:
        thumbs = it.get("thumbnailImages") or []
        image = thumbs[0].get("imageUrl") if thumbs and isinstance(thumbs[0], dict) else None
    return CardListing(
        source=Marketplace.EBAY,
        title=title,
        price=_to_float(price_obj.get("value")),
        currency=price_obj.get("currency"),
        url=it.get("itemWebUrl"),
        image_url=image,
        status=ListingStatus.ACTIVE,
        location=(it.get("itemLocation") or {}).get("country"),
        # Reuse the UI's ByWay convention (2 = auction, 1 = buy-now) so eBay auctions show
        # "Current Bid" and fixed-price show "Price Buy Now", consistent with cardhobby.
        raw={
            "id": item_id,
            "by_way": "2" if is_auction else "1",
            "bid_count": it.get("bidCount"),
            "buying_options": buying,
            "condition": it.get("condition"),
        },
    )

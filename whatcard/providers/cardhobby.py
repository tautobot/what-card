"""cardhobby.com provider.

cardhobby.com is a Vue SPA whose search is served by a JSON gateway at
``gatewayapi.cardhobby.com``. We hit that gateway directly (no HTML scraping) — far more
stable than parsing a SPA's rendered DOM.

Endpoints (decoded from the SPA bundle, verified live 2026-08):

* ACTIVE / on-sale — ``POST /sale/api/SearchCommodity/SearchCommodity``  (Status == 1)
* SOLD / completed — ``POST /search/api/SearchCommodity/SearchCommodity`` (Status == -2)

**Both require a request signature** and the keyword must be passed as ``SearchKey`` in a
specific param set. This was the fix for the "wrong-player / non-football noise" bug: the
old code posted ``{"keyword": ...}`` unsigned, which the gateway *ignored* — returning its
entire ~400k catalog regardless of the keyword. With the real signed ``SearchKey`` request
(see :mod:`whatcard.providers._cardhobby_sign`), the server filters properly, e.g. "messi"
→ a few hundred real Messi cards. A client-side relevance filter
(:mod:`whatcard.providers._relevance`) runs on top as a safety net to drop any residual
off-target titles (cardhobby titles are mixed Latin + Chinese).

Response envelope: ``{"data": {...}, "msg": str, "result": int}``; ``result != 0`` means
success (the SPA checks ``if (0 != result)``). Listings live under
``data.PagedMarketItemList``; each item is mapped in ``_parse_item``. ``data.Total`` is the
server's total match count (used to report "N of M" honestly in the UI).
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog
from tenacity import retry, stop_after_attempt, wait_exponential

from whatcard.enums import ListingStatus, Marketplace
from whatcard.models import CardListing, CardQuery
from whatcard.providers._cardhobby_sign import build_signed_params
from whatcard.providers._relevance import filter_relevant
from whatcard.providers.base import BaseProvider

logger = structlog.get_logger()

# Item detail deep-link. The SPA uses hash routing keyed on the item ID; this URL
# lands a browser on the listing page (e.g. .../#/carddetails/116151597).
_DETAIL_URL_TMPL = "{base}/#/carddetails/{item_id}"


def _looks_like_freetext(player_name: str) -> bool:
    """Distinguish a bare player pick from a free-text query.

    A player chosen from the autocomplete dataset is a clean name — no digits, few
    tokens. A free-text query carries a year/set/league (e.g. "2022 Topps UEFA Lionel
    Messi") — digits or many tokens. For those we trust the server-side ``SearchKey``
    match and SKIP the strict surname filter, which assumes the last token is the
    player's surname and would wrongly drop results when the query ends in "…Topps".
    """
    if any(ch.isdigit() for ch in player_name):
        return True
    return len(player_name.split()) > 4


class CardHobbyProvider(BaseProvider):
    source_name = Marketplace.CARDHOBBY

    # Gateway host is independent of the SPA host and not a user tunable (it's an
    # implementation detail of cardhobby), so it lives here rather than in Settings.
    GATEWAY = "https://gatewayapi.cardhobby.com"
    ACTIVE_PATH = "/sale/api/SearchCommodity/SearchCommodity"     # Status == 1
    SOLD_PATH = "/search/api/SearchCommodity/SearchCommodity"     # Status == -2

    def __init__(self, client: httpx.AsyncClient, settings: Any) -> None:
        self.client = client
        self.settings = settings
        self.detail_base = settings.cardhobby_base_url.rstrip("/")
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Origin": self.detail_base,
            "Referer": f"{self.detail_base}/",
        }

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=4), reraise=True)
    async def _post(self, path: str, body: dict, authorization: str) -> dict | None:
        """POST a signed request to the gateway. Returns parsed JSON, or None on a
        non-200 / non-JSON response (logged with a body snippet so an IP block or
        block-page is diagnosable)."""
        url = f"{self.GATEWAY}{path}"
        headers = {**self.headers, "Authorization": authorization}
        resp = await self.client.post(
            url, json=body, headers=headers, timeout=self.settings.http_timeout
        )
        if resp.status_code != 200:
            logger.warning(
                "cardhobby_http_error",
                status=resp.status_code,
                url=url,
                content_type=resp.headers.get("content-type"),
                body=resp.text[:300],
            )
            return None
        try:
            return resp.json()
        except Exception:
            logger.warning(
                "cardhobby_json_error",
                url=url,
                content_type=resp.headers.get("content-type"),
                body=resp.text[:300],
            )
            raise

    async def search(self, query: CardQuery) -> list[CardListing]:
        results: list[CardListing] = []
        # cardhobby has no autograph facet in the search; the SearchKey is the free-text
        # keyword (name + number + autograph term). Relevance filtering, however, keys
        # off the bare PLAYER NAME so number/autograph terms don't dilute the surname
        # match.
        keyword = query.keyword()
        player = query.player_name
        # Strict surname relevance filtering only makes sense for a clean player name;
        # for a free-text query it would misfire, so trust the server-side keyword match.
        apply_relevance = not _looks_like_freetext(player)
        cap = self.settings.max_results_per_provider
        # Split the per-provider budget fairly across the requested indexes so, with
        # both toggles on, sold listings aren't starved by active filling the cap first.
        wanted = [
            (self.ACTIVE_PATH, ListingStatus.ACTIVE, query.include_active),
            (self.SOLD_PATH, ListingStatus.SOLD, query.include_sold),
        ]
        active_indexes = [(p, s) for p, s, on in wanted if on]
        if not active_indexes:
            return []
        per_index = min(max(cap // len(active_indexes), 1), 100)
        for path, status in active_indexes:
            results.extend(
                await self._search_index(
                    path, keyword, player, per_index, status, apply_relevance
                )
            )
        return results[:cap]

    async def _search_index(
        self,
        path: str,
        keyword: str,
        player: str,
        page_size: int,
        status: str,
        apply_relevance: bool = True,
    ) -> list[CardListing]:
        """Query one gateway index (active or sold), normalize, and relevance-filter.
        Never raises — honours the BaseProvider contract at this layer directly."""
        try:
            body, authorization = build_signed_params(
                keyword, page_index=1, page_size=page_size
            )
            data = await self._post(path, body, authorization)
            listings = self.parse_response(data, status)
        except Exception:
            logger.exception("cardhobby_fetch_error", path=path, keyword=keyword)
            return []
        # Free-text query: trust the server's keyword match, skip the surname filter.
        if not apply_relevance:
            return listings
        # Safety net: drop any listing whose title doesn't actually match the player,
        # even though the server already keyword-filtered.
        relevant = filter_relevant(listings, player)
        if len(relevant) != len(listings):
            logger.info(
                "cardhobby_relevance_filtered",
                status=status,
                player=player,
                parsed=len(listings),
                kept=len(relevant),
            )
        return relevant

    def parse_response(self, data: dict | None, status: str) -> list[CardListing]:
        """Parse a gateway response envelope into normalized listings.

        Split out from the network call so it can be unit-tested against a saved
        fixture. Handles the ``result == 0`` rejection (e.g. a bad/absent signature →
        "非法请求!" / illegal-request) by logging and returning ``[]`` — a signing
        regression must degrade gracefully, not crash.
        """
        if not data:
            return []
        # Envelope: result != 0 == success. A 0 with a message is a soft rejection —
        # now this means the SIGNATURE was wrong/missing (the salt or param set drifted).
        if data.get("result", 0) == 0:
            logger.warning(
                "cardhobby_rejected",
                msg=data.get("msg"),
                status=status,
                hint="signature rejected (salt/param-set may have changed); returning no rows",
            )
            return []
        payload = data.get("data") or {}
        items = payload.get("PagedMarketItemList") or []
        listings: list[CardListing] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                listing = self._parse_item(item, status)
                if listing:
                    listings.append(listing)
            except Exception:
                logger.exception("cardhobby_parse_error", item_id=item.get("ID"))
        return listings

    def _parse_item(self, item: dict, status: str) -> CardListing | None:
        item_id = item.get("ID")
        title = (item.get("Title") or "").strip()
        if not item_id or not title:
            return None
        # These are AUCTION cards. The bid amount lives in LowestPrice / USD_LowestPrice
        # (the current bid while active, the winning bid once sold), NOT in Price /
        # USD_Price — those are just the fixed 1-RMB opening price, which made every card
        # show the same ~$0.15/$0.14. PriceCount is the number of bids. Prefer the USD
        # figure (pre-converted by the gateway) for apples-to-apples comparison.
        price = _to_float(item.get("USD_LowestPrice"))
        currency = "USD"
        if price is None:
            price = _to_float(item.get("LowestPrice"))
            currency = "CNY"
        return CardListing(
            source=self.source_name,
            title=title,
            price=price,
            currency=currency,
            url=_DETAIL_URL_TMPL.format(base=self.detail_base, item_id=item_id),
            image_url=item.get("TitImg") or None,
            status=status,
            sold_date=item.get("LastOnTime") if status == ListingStatus.SOLD else None,
            location=item.get("SellSource") or None,
            raw={
                "id": item_id,
                "bid_cny": item.get("LowestPrice"),
                "bid_count": item.get("PriceCount"),
                "open_price_cny": item.get("Price"),  # 1-RMB opening price (not the bid)
                "seller": item.get("SellRealName"),
                "by_way": item.get("ByWay"),  # 2=auction (has bids), 1=fixed price / buy now
                "code": item.get("Code"),
            },
        )


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "").strip())
    except (ValueError, TypeError):
        return None
    return f

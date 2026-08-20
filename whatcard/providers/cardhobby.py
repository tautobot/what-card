"""cardhobby.com provider.

cardhobby.com is a Vue SPA whose search is served by a JSON gateway at
``gatewayapi.cardhobby.com``. We hit that gateway directly (no HTML scraping) — it is
far more stable than parsing a SPA's rendered DOM and it answers plain datacenter-IP
requests without auth for the *active/on-sale* index.

Endpoints (decoded from the SPA bundle, verified live 2026-08):

* ACTIVE / on-sale — ``POST /sale/api/SearchCommodity/SearchCommodity``
  body ``{"keyword","pageIndex","pageSize"}`` → 200 JSON, no auth. WORKS.
* SOLD — ``POST /search/api/SearchCommodity/SearchCommodity``
  Same body shape, but the gateway rejects an unsigned request with
  ``{"msg":"非法请求!","result":0}`` ("illegal request"): this index requires a
  request signature the SPA/app attaches. We attempt it and **degrade gracefully** —
  a rejected/blocked sold search logs a structured reason and returns ``[]`` rather
  than crashing. See the README "Provider notes" section.

Response envelope: ``{"data": {...}, "msg": str, "result": int}``; ``result != 0``
means success (the SPA checks ``if (0 != result)``). Listings live under
``data.PagedMarketItemList`` — each item's fields are mapped in ``_parse_item``.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog
from tenacity import retry, stop_after_attempt, wait_exponential

from whatcard.enums import ListingStatus, Marketplace
from whatcard.models import CardListing, CardQuery
from whatcard.providers.base import BaseProvider

logger = structlog.get_logger()

# Item detail deep-link. The SPA uses hash routing keyed on the item ID; this URL
# lands a browser on the listing page.
_DETAIL_URL_TMPL = "{base}/#/productDetail?id={item_id}"


class CardHobbyProvider(BaseProvider):
    source_name = Marketplace.CARDHOBBY

    # Gateway host is independent of the SPA host and not a user tunable (it's an
    # implementation detail of cardhobby), so it lives here rather than in Settings.
    GATEWAY = "https://gatewayapi.cardhobby.com"
    ACTIVE_PATH = "/sale/api/SearchCommodity/SearchCommodity"
    SOLD_PATH = "/search/api/SearchCommodity/SearchCommodity"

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
    async def _post(self, path: str, body: dict) -> dict | None:
        """POST to the gateway. Returns parsed JSON, or None on a non-200 / non-JSON
        response (logged with a body snippet so an IP block or block-page is
        diagnosable)."""
        url = f"{self.GATEWAY}{path}"
        resp = await self.client.post(
            url, json=body, headers=self.headers, timeout=self.settings.http_timeout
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
        # cardhobby has no autograph facet in the public search; fold the whole
        # keyword (name + number + autograph term) into the free-text keyword.
        keyword = query.keyword()
        page_size = min(self.settings.max_results_per_provider, 100)
        if query.include_active:
            results.extend(
                await self._search_index(
                    self.ACTIVE_PATH, keyword, page_size, ListingStatus.ACTIVE
                )
            )
        if query.include_sold:
            results.extend(
                await self._search_index(
                    self.SOLD_PATH, keyword, page_size, ListingStatus.SOLD
                )
            )
        return results[: self.settings.max_results_per_provider]

    async def _search_index(
        self, path: str, keyword: str, page_size: int, status: str
    ) -> list[CardListing]:
        """Query one gateway index (active or sold) and normalize. Never raises.

        The parse is inside the try/except too so this layer independently honours the
        BaseProvider "never raises" contract rather than leaning on the orchestrator's
        gather safety net.
        """
        try:
            data = await self._post(
                path, {"keyword": keyword, "pageIndex": 1, "pageSize": page_size}
            )
            return self.parse_response(data, status)
        except Exception:
            logger.exception("cardhobby_fetch_error", path=path, keyword=keyword)
            return []

    def parse_response(self, data: dict | None, status: str) -> list[CardListing]:
        """Parse a gateway response envelope into normalized listings.

        Split out from the network call so it can be unit-tested against a saved
        fixture. Handles the ``result == 0`` rejection (e.g. the signed-only sold
        index returning "illegal request") by logging and returning ``[]``.
        """
        if not data:
            return []
        # Envelope: result != 0 == success. A 0 with a message is a soft rejection
        # (e.g. the sold index's "非法请求!" / illegal-request signature gate).
        if data.get("result", 0) == 0:
            logger.warning(
                "cardhobby_rejected",
                msg=data.get("msg"),
                status=status,
                hint="the sold index requires a request signature; returning no rows",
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
        # Prefer USD (pre-converted by the gateway) so cross-marketplace comparison in
        # the UI is apples-to-apples; keep RMB in raw for reference.
        price = _to_float(item.get("USD_Price"))
        currency = "USD"
        if price is None:
            price = _to_float(item.get("Price"))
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
                "price_cny": item.get("Price"),
                "seller": item.get("SellRealName"),
                "by_way": item.get("ByWay"),  # 1=auction, 2=fixed price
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

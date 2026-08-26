"""eBay (ebay.com) provider — official Browse API for active listings, HTML scraper otherwise.

Two data paths:

* **Active listings** — if a Browse API keyset is configured (``CARD_EBAY_CLIENT_ID`` /
  ``CARD_EBAY_CLIENT_SECRET``), they come from the official Browse API
  (:mod:`whatcard.providers._ebay_api`), which works from datacenter IPs. Without a
  keyset (or if the API errors) they fall back to the HTML scraper below.
* **Sold listings** — always scraped: sold/completed comps aren't offered by the Browse
  API (Finding API retired; Marketplace Insights is access-restricted).

eBay search results are **server-rendered HTML** (no JS needed to see listings), so the
scraper fetches the public ``/sch/i.html`` search page with httpx and parses it with
selectolax.

Two important realities (verified 2026-08, see README "Provider notes"):

1. **eBay changed its result markup.** The modern grid uses ``.s-card__*`` classes;
   older pages use ``.s-item__*``. The parser tries the new selectors first and falls
   back to the legacy ones, per field, so it survives either layout.

2. **eBay blocks datacenter IPs** with an HTTP 403 error page (IP reputation, not a JS
   challenge — a better User-Agent does not fix it). From a residential IP a
   browser-UA GET returns real HTML. From a blocked host (e.g. Streamlit Community
   Cloud) set ``CARD_HTTP_PROXY`` to a residential/allowed-region proxy. Either way,
   a block degrades to an empty result with a logged reason — never a crash.

URL params (all confirmed live):
  ``_nkw``     keyword         ``_ipg``  items per page (we cap via settings)
  ``LH_Sold=1&LH_Complete=1``  sold/completed comps
  ``LH_BIN=1`` Buy-It-Now (used to bias the active query toward in-stock listings)
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

import httpx
import structlog
from selectolax.parser import HTMLParser, Node
from tenacity import retry, stop_after_attempt, wait_exponential

from whatcard.enums import ListingStatus, Marketplace
from whatcard.models import CardListing, CardQuery
from whatcard.providers import _ebay_api
from whatcard.providers.base import BaseProvider

logger = structlog.get_logger()

# "Sold  Aug 3, 2026" / "Sold Aug 3, 2026" in a listing caption.
_SOLD_DATE = re.compile(r"Sold\s+([A-Za-z]{3,}\.?\s+\d{1,2},\s+\d{4})")
# A price cell like "$12.99", "$10.00 to $20.00", "US $5.50".
_PRICE = re.compile(r"([\d,]+\.\d{2}|[\d,]+)")

# Per-field selector fallbacks: modern (.s-card__*) first, then legacy (.s-item__*).
_SEL_ITEMS = ["li.s-item", "li.s-card", "div.s-item", "div.s-card"]
_SEL_TITLE = [".s-card__title span", ".s-card__title", ".s-item__title span", ".s-item__title"]
_SEL_PRICE = [".s-card__price", ".s-item__price"]
_SEL_LINK = ["a.s-card__link", "a.su-link", "a.s-item__link"]
_SEL_IMG = [".s-card__image img", ".s-item__image img", "img"]
_SEL_LOCATION = [".s-card__location", ".s-item__location", ".s-item__itemLocation"]
_SEL_CAPTION = [".s-card__caption", ".s-item__caption", ".s-item__title--tag"]

_CURRENCY_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY"}


def _first_text(node: Node, selectors: list[str]) -> str | None:
    for sel in selectors:
        found = node.css_first(sel)
        if found is not None:
            text = found.text(strip=True)
            if text:
                return text
    return None


def _first_attr(node: Node, selectors: list[str], attr: str) -> str | None:
    for sel in selectors:
        found = node.css_first(sel)
        if found is not None:
            val = found.attributes.get(attr)
            if val:
                return val
    return None


def _parse_price(text: str | None) -> tuple[float | None, str | None]:
    """Extract a numeric price + currency from an eBay price cell. Ranges take the low
    end. Returns (None, None) when nothing parseable is present."""
    if not text:
        return None, None
    currency = None
    for sym, code in _CURRENCY_SYMBOLS.items():
        if sym in text:
            currency = code
            break
    if "USD" in text.upper() or "US $" in text:
        currency = "USD"
    m = _PRICE.search(text.replace(",", ""))
    if not m:
        return None, currency
    try:
        return float(m.group(1)), currency
    except ValueError:
        return None, currency


class EbayProvider(BaseProvider):
    source_name = Marketplace.EBAY

    def __init__(self, client: httpx.AsyncClient, settings: Any) -> None:
        self.client = client
        self.settings = settings
        self.base_url = settings.ebay_base_url.rstrip("/")
        # When a Browse API keyset is configured, active listings come from the official
        # API (below); otherwise they're scraped like sold listings.
        self.api_enabled = bool(
            getattr(settings, "ebay_client_id", None)
            and getattr(settings, "ebay_client_secret", None)
        )
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"{self.base_url}/",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
        }

    def _build_url(self, keyword: str, status: str) -> str:
        params: dict[str, str | int] = {
            "_nkw": keyword,
            "_ipg": min(self.settings.max_results_per_provider, 240),
        }
        if status == ListingStatus.SOLD:
            params["LH_Sold"] = 1
            params["LH_Complete"] = 1
        else:
            # Bias the active query toward in-stock, fixed-price listings.
            params["LH_BIN"] = 1
        return f"{self.base_url}/sch/i.html?{urllib.parse.urlencode(params)}"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=4), reraise=True)
    async def _get_html(self, url: str) -> str | None:
        resp = await self.client.get(
            url, headers=self.headers, timeout=self.settings.http_timeout
        )
        if resp.status_code != 200:
            # 403 here is the datacenter-IP block; include a snippet so it's obvious in
            # the logs (vs. a transient error) and the proxy note in the README applies.
            logger.warning(
                "ebay_http_error",
                status=resp.status_code,
                url=url,
                content_type=resp.headers.get("content-type"),
                body=resp.text[:300],
            )
            return None
        return resp.text

    async def search(self, query: CardQuery) -> list[CardListing]:
        results: list[CardListing] = []
        keyword = query.keyword()
        if query.include_active:
            results.extend(await self._search_active(keyword))
        if query.include_sold:
            # Sold comps aren't available via the Browse API — always scraped.
            results.extend(await self._search_status(keyword, ListingStatus.SOLD))
        return results[: self.settings.max_results_per_provider]

    async def _search_active(self, keyword: str) -> list[CardListing]:
        """Active listings: the official Browse API when a keyset is configured (falling
        back to the HTML scraper on API error), otherwise the scraper. Never raises."""
        if self.api_enabled:
            api = await _ebay_api.search_active(
                self.client,
                api_base=self.settings.ebay_api_base.rstrip("/"),
                marketplace_id=self.settings.ebay_marketplace_id,
                client_id=self.settings.ebay_client_id,
                client_secret=self.settings.ebay_client_secret,
                keyword=keyword,
                limit=self.settings.max_results_per_provider,
                timeout=self.settings.http_timeout,
            )
            if api is not None:
                return api  # [] = API succeeded but matched nothing; a list = results
            logger.warning("ebay_api_unavailable_fallback_scraper", keyword=keyword)
        return await self._search_status(keyword, ListingStatus.ACTIVE)

    async def _search_status(self, keyword: str, status: str) -> list[CardListing]:
        """Fetch + parse one eBay result page for a status. Never raises.

        The parse is inside the try/except too so this layer independently honours the
        BaseProvider "never raises" contract (rather than leaning on the orchestrator's
        gather safety net) — e.g. if selectolax ever chokes on a malformed page.
        """
        url = self._build_url(keyword, status)
        try:
            html = await self._get_html(url)
            if not html:
                return []
            return self.parse_html(html, status)
        except Exception:
            logger.exception("ebay_fetch_error", url=url)
            return []

    def parse_html(self, html: str, status: str) -> list[CardListing]:
        """Parse an eBay search-results HTML page into normalized listings.

        Separated from the network call so it can be unit-tested against a saved
        fixture. Resilient to the .s-card__* / .s-item__* layout split and to the
        empty "Shop on eBay" template row eBay injects as the first result.
        """
        tree = HTMLParser(html)
        items: list[Node] = []
        for sel in _SEL_ITEMS:
            items = tree.css(sel)
            if items:
                break
        listings: list[CardListing] = []
        for node in items:
            try:
                listing = self._parse_item(node, status)
                if listing:
                    listings.append(listing)
            except Exception:
                logger.exception("ebay_parse_error")
        return listings

    def _parse_item(self, node: Node, status: str) -> CardListing | None:
        title = _first_text(node, _SEL_TITLE)
        # eBay's first result row is often an empty template / "Shop on eBay"
        # placeholder — skip anything without a real title.
        if not title or title.lower() in {"shop on ebay", "new listing"}:
            return None
        price_text = _first_text(node, _SEL_PRICE)
        price, currency = _parse_price(price_text)
        url = _first_attr(node, _SEL_LINK, "href")
        # Lazy-loaded images put the real URL in data-src; fall back to src.
        image_url = _first_attr(node, _SEL_IMG, "data-src") or _first_attr(
            node, _SEL_IMG, "src"
        )
        location = _first_text(node, _SEL_LOCATION)

        sold_date = None
        if status == ListingStatus.SOLD:
            caption = _first_text(node, _SEL_CAPTION) or ""
            m = _SOLD_DATE.search(caption)
            if m:
                sold_date = m.group(1)

        return CardListing(
            source=self.source_name,
            title=title,
            price=price,
            currency=currency,
            url=url,
            image_url=image_url,
            status=status,
            sold_date=sold_date,
            location=location,
            raw={"price_text": price_text},
        )

"""Search orchestrator — fan out a CardQuery to all providers concurrently.

Owns the shared ``httpx.AsyncClient`` (with the optional outbound proxy from
``settings.http_proxy`` applied) and gathers each provider's normalized listings. One
provider failing or timing out must not sink the others — ``asyncio.gather`` is run
with ``return_exceptions=True`` and any exception is logged and treated as an empty
result. This mirrors ls-1x's discipline of a resilient multi-provider fan-out.

Exposes:
  * :func:`search` — async entry point used by tests / async callers.
  * :func:`run_search` — a sync wrapper the Streamlit UI calls (Streamlit is sync).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx
import structlog

from whatcard.config import Settings, settings as default_settings
from whatcard.models import CardListing, CardQuery
from whatcard.providers import build_providers

logger = structlog.get_logger()


@dataclass
class SearchResult:
    """Aggregate result of a fan-out search.

    ``listings`` is the merged, normalized set. ``errors`` maps a provider
    ``source_name`` to a human string when that provider failed outright (so the UI can
    surface a clean "provider unavailable" note instead of silently showing fewer
    sources).
    """

    listings: list[CardListing] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)


async def search(query: CardQuery, settings: Settings | None = None) -> SearchResult:
    settings = settings or default_settings
    proxy = settings.http_proxy or None
    # httpx uses ``proxy=`` (a single URL) for an all-traffic outbound proxy.
    async with httpx.AsyncClient(follow_redirects=True, proxy=proxy) as client:
        providers = build_providers(settings, client)
        coros = [p.search(query) for p in providers]
        settled = await asyncio.gather(*coros, return_exceptions=True)

    result = SearchResult()
    for provider, outcome in zip(providers, settled):
        name = provider.source_name
        if isinstance(outcome, Exception):
            logger.error("provider_failed", provider=name, error=str(outcome))
            result.errors[name] = str(outcome)
            result.counts[name] = 0
            continue
        result.listings.extend(outcome)
        result.counts[name] = len(outcome)
    logger.info(
        "search_complete",
        keyword=query.keyword(),
        total=len(result.listings),
        counts=result.counts,
        errors=list(result.errors),
    )
    return result


def run_search(query: CardQuery, settings: Settings | None = None) -> SearchResult:
    """Synchronous wrapper for Streamlit (which runs sync).

    Uses ``asyncio.run`` — safe here because Streamlit script runs are synchronous and
    have no ambient running loop.
    """
    return asyncio.run(search(query, settings))

"""Provider factory.

Mirrors ls-1x's ``horus/providers/__init__.py`` — a ``build_providers`` that wires
each concrete provider with the shared ``httpx.AsyncClient`` and app settings. The
search orchestrator (``whatcard.search``) calls this to fan out a query.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from whatcard.providers.base import BaseProvider

if TYPE_CHECKING:
    import httpx

    from whatcard.config import Settings


def build_providers(settings: "Settings", client: "httpx.AsyncClient") -> list[BaseProvider]:
    from whatcard.providers.cardhobby import CardHobbyProvider
    from whatcard.providers.ebay import EbayProvider

    return [
        EbayProvider(client=client, settings=settings),
        CardHobbyProvider(client=client, settings=settings),
    ]

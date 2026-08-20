"""Provider abstraction.

Mirrors ls-1x's ``horus/providers/base.py``: an abstract base with a single async
entry point per provider and a ``source_name`` class attribute. Each concrete
provider takes the shared ``httpx.AsyncClient`` and the app ``Settings``, translates a
:class:`~whatcard.models.CardQuery` into its own request shape, and returns a
normalized ``list[CardListing]``.

Contract every provider MUST honour (same discipline as ls-1x's bookmaker providers):
``search`` NEVER raises on a network error or a parse miss — it logs a structured
warning and returns ``[]``. A marketplace changing its HTML must degrade to an empty
result, never a stack trace in the UI.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from whatcard.models import CardListing, CardQuery


class BaseProvider(ABC):
    source_name: str = ""

    @abstractmethod
    async def search(self, query: CardQuery) -> list[CardListing]:
        """Return normalized listings for ``query``. Must never raise — return []."""
        ...

    async def close(self) -> None:  # pragma: no cover - shared client closed externally
        ...

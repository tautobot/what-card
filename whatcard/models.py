"""Pydantic models for the card-search domain.

Two shapes flow through the app, mirroring ls-1x's single-``MatchData`` convention
(one normalized model per boundary):

* :class:`CardQuery` — the structured search the UI builds and hands to providers.
* :class:`CardListing` — the normalized listing every provider returns, regardless
  of the wildly different HTML/JSON each marketplace speaks.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from whatcard.enums import AutographType, ListingStatus


class CardQuery(BaseModel):
    """A structured card search.

    Built once by the UI and passed to every provider. Providers translate this into
    their own URL/query shape. ``include_active`` / ``include_sold`` map to the two
    user-facing filter toggles ("in-stock / active" and "recent sold").
    """

    player_name: str
    number: str | None = None  # jersey no. or serial like "/99"; free text, may be blank
    autograph: str = AutographType.ANY  # "", "oncard", or "sticker"

    include_active: bool = True   # currently-available listings
    include_sold: bool = True     # completed / sold listings

    @field_validator("player_name")
    @classmethod
    def _player_name_not_blank(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("player_name must not be blank")
        return v

    @field_validator("number", mode="before")
    @classmethod
    def _blank_number_to_none(cls, v: Any) -> Any:
        if v is None:
            return None
        v = str(v).strip()
        return v or None

    @field_validator("autograph")
    @classmethod
    def _validate_autograph(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if not AutographType.has_value(v):
            raise ValueError(
                f"autograph must be one of {AutographType.all()!r}, got {v!r}"
            )
        return v

    def keyword(self) -> str:
        """Build the free-text keyword string sent to a marketplace search box.

        Combines the player name, an optional card number, and the autograph term of
        art (``on-card`` / ``sticker auto``) into a single query. This is the shared
        keyword every provider starts from before applying site-specific filters.
        """
        parts: list[str] = [self.player_name.strip()]
        if self.number:
            parts.append(self.number.strip())
        if self.autograph == AutographType.ON_CARD:
            parts.append("on-card auto")
        elif self.autograph == AutographType.STICKER:
            parts.append("sticker auto")
        return " ".join(p for p in parts if p)


class CardListing(BaseModel):
    """A single normalized card listing from any marketplace.

    Every provider maps its raw result into exactly this shape so the UI can render a
    heterogeneous result set uniformly and group/filter by ``source`` and ``status``.
    """

    source: str            # Marketplace value, e.g. "ebay" / "cardhobby"
    title: str
    price: float | None = None
    currency: str | None = None       # ISO-ish code, e.g. "USD", "CNY"
    url: str | None = None
    image_url: str | None = None
    status: str = ListingStatus.ACTIVE  # "active" | "sold"
    sold_date: str | None = None       # human/ISO string when status == "sold"
    location: str | None = None
    # Original scraped fragment, kept for debugging / future field extraction.
    raw: dict[str, Any] = Field(default_factory=dict)

    def price_display(self) -> str:
        """A compact, currency-aware price string for the UI (never raises)."""
        if self.price is None:
            return "—"
        cur = self.currency or ""
        sym = {"USD": "$", "CNY": "¥", "EUR": "€", "GBP": "£"}.get(cur, "")
        if sym:
            return f"{sym}{self.price:,.2f}"
        return f"{self.price:,.2f} {cur}".strip()

"""Enumerations for the card-search domain.

The ``BaseEnum`` + ``EnumDirectValueMeta`` helper is ported from ls-1x's
``horus/enums.py`` — it makes ``AutographType.ON_CARD`` evaluate to its *value*
(``"oncard"``) rather than the member, which keeps comparisons and string building
terse throughout the providers and UI.
"""

from enum import Enum, EnumMeta


class EnumDirectValueMeta(EnumMeta):
    def __getattribute__(cls, name):
        value = super().__getattribute__(name)
        if isinstance(value, cls):
            value = value.value
        return value


class BaseEnum(Enum, metaclass=EnumDirectValueMeta):
    @classmethod
    def all(cls, except_list=None):
        if except_list is None:
            except_list = []
        return [c.value for c in cls if c.value not in except_list]

    @classmethod
    def keys(cls):
        return [k.name for k in cls]

    @classmethod
    def has_value(cls, value):
        return value in cls._value2member_map_


class AutographType(BaseEnum):
    """Autograph style filter. The two card-market terms of art plus an 'any' escape
    hatch so the field is genuinely optional in the UI."""

    ANY = ""          # "not specified" — do not constrain the search
    ON_CARD = "oncard"  # signed directly on the card
    STICKER = "sticker"  # signed on a sticker affixed to the card


class ListingStatus(BaseEnum):
    """Whether a normalized listing is a live/active listing or a completed sale."""

    ACTIVE = "active"
    SOLD = "sold"


class Marketplace(BaseEnum):
    """Source marketplaces. Values double as the ``source`` field on a listing and as
    stable keys for grouping/filtering in the UI."""

    EBAY = "ebay"
    CARDHOBBY = "cardhobby"

"""cardhobby gateway request signing.

Reverse-engineered from the cardhobby SPA bundle (``app.*.js``, ``request`` interceptor
``Authorization`` / ``FormToAuth``), verified live 2026-08. Without this signature the
gateway's keyword search silently ignores ``SearchKey`` and returns its whole catalog —
which is exactly the "wrong-player / non-football noise" bug. WITH it, the server
filters properly (e.g. "messi" → a few hundred real Messi cards, not ~400k of catalog).

Algorithm (from the bundle):

    params = {PageIndex, PageSize, SearchJson, Sort, SortType, Lag}   # + SearchKey if set
    sorted = alphabetical by key (localeCompare)
    qs     = "k1=v1&k2=v2&..."          # NO url-encoding (bundle passes {encode:false})
    auth   = md5(qs + "&" + SECRET)     # SECRET is the bundle's hardcoded salt

The resulting hex digest goes in the ``Authorization`` request header; the same params
object is the JSON body.
"""

from __future__ import annotations

import hashlib

# Hardcoded salt from the SPA bundle's Authorization signer
# (…k()(i+"&85125d62f592750977abaed12eca5898")). This is a public client-side constant,
# not a credential/secret of ours — it ships in cardhobby's own JS to every browser.
_SALT = "85125d62f592750977abaed12eca5898"

# The exact param set the bundle signs, in the order it builds them (order doesn't
# matter — they're alpha-sorted before signing — but these are the defaults the SPA
# sends for a plain keyword search).
DEFAULT_PARAMS: dict[str, object] = {
    "PageIndex": 1,
    "PageSize": 20,
    "SearchJson": "",
    "Sort": "EffectiveTimeStamp",
    "SortType": "asc",
    "Lag": "en",
}


def build_signed_params(
    search_key: str | None, page_index: int = 1, page_size: int = 20
) -> tuple[dict, str]:
    """Return ``(body, authorization)`` for a cardhobby gateway search.

    ``body`` is the JSON to POST; ``authorization`` is the value for the
    ``Authorization`` header. ``search_key`` empty/None means an unfiltered catalog
    query (mirrors the SPA when the box is blank).
    """
    params: dict[str, object] = dict(DEFAULT_PARAMS)
    params["PageIndex"] = page_index
    params["PageSize"] = page_size
    if search_key:
        params["SearchKey"] = search_key
    return params, sign(params)


def sign(params: dict) -> str:
    """MD5(alpha-sorted 'k=v&...' + '&' + SALT), matching the bundle's signer."""
    qs = "&".join(f"{k}={params[k]}" for k in sorted(params.keys()))
    return hashlib.md5((qs + "&" + _SALT).encode("utf-8")).hexdigest()

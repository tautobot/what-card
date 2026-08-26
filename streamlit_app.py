"""what-card — Streamlit UI for searching football (soccer) trading cards.

Single-page app: a search form (player-name autocomplete + optional card number +
optional autograph type + recent-sold / in-stock toggles) that fans out to the eBay
and cardhobby providers via ``whatcard.search`` and renders the normalized listings
grouped into Active / Sold tabs (each with a sensible default sort) and filterable by source.

Mirrors ls-1x's app conventions: ``st.set_page_config`` is the first Streamlit call,
dark theme is set in ``pyproject.toml`` ``[theme]``, and this file is kept byte-for-byte
identical to ``streamlit_app.py`` (the Streamlit Community Cloud entry point).
"""

import html as _html
import os
import re
from datetime import datetime
from urllib.parse import quote

import pandas as pd
import streamlit as st

# set_page_config MUST be the first Streamlit command.
st.set_page_config(
    page_title="what-card — Football Card Search",
    page_icon="🃏",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# On Streamlit Community Cloud, secrets live in the app's Settings → Secrets (encrypted,
# never committed). Bridge any CARD_* secret into os.environ BEFORE importing config so
# pydantic-settings reads them exactly like a local .env — this is how eBay API keys
# (CARD_EBAY_CLIENT_ID / _SECRET) and CARD_HTTP_PROXY reach the app in the cloud. No-op
# locally when no secrets file is present.
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, str) and _k.startswith("CARD_") and _k not in os.environ:
            os.environ[_k] = _v
except Exception:  # no secrets.toml / not on Cloud — fine, .env handles local runs
    pass

from whatcard.config import settings  # noqa: E402
from whatcard.enums import AutographType, ListingStatus, Marketplace  # noqa: E402
from whatcard.models import CardListing, CardQuery  # noqa: E402
from whatcard.players.loader import PlayerIndex, load_player_names  # noqa: E402
from whatcard.search import SearchResult, run_search  # noqa: E402

# streamlit-searchbox gives a real typeahead (dynamic suggestions per keystroke via a
# callback). If it isn't installed for some reason, fall back to a plain text input so
# the app still runs.
try:
    from streamlit_searchbox import st_searchbox

    _HAS_SEARCHBOX = True
except Exception:  # pragma: no cover - defensive import guard
    _HAS_SEARCHBOX = False


# ── Cached resources ─────────────────────────────────────────────────────────
@st.cache_resource(show_spinner=False)
def get_index() -> PlayerIndex:
    """Load the ~88k-name player dataset once per server process (survives reruns)."""
    return PlayerIndex(load_player_names())


@st.cache_data(show_spinner=False, ttl=300)
def _search_cached(player_name, number, autograph, include_active, include_sold):
    """Run a search, cached by its parameters (5-min TTL).

    Caching means the many reruns Streamlit triggers (changing the source filter, the
    grid/table view, drilling into a card and back) reuse results instead of re-hitting
    the marketplaces every time.
    """
    query = CardQuery(
        player_name=player_name,
        number=number,
        autograph=autograph,
        include_active=include_active,
        include_sold=include_sold,
    )
    return run_search(query)


_TAGS_CSS = """
<style>
.wc-tags { display:flex; flex-wrap:wrap; gap:6px; margin:2px 0 10px; align-items:center; }
.wc-tags-lbl { font-size:0.78rem; opacity:0.65; margin-right:2px; }
.wc-tag { display:inline-block; max-width:240px; overflow:hidden; text-overflow:ellipsis;
          white-space:nowrap; vertical-align:bottom; font-size:0.78rem; line-height:1.5;
          padding:1px 10px; border-radius:999px; text-decoration:none; color:inherit;
          border:1px solid rgba(128,128,128,0.4); background:rgba(128,128,128,0.08); }
.wc-tag:hover { background:rgba(128,128,128,0.20); }
.wc-tag-clear { opacity:0.6; }
</style>
"""


# Recent searches are persisted in the URL (?r=a|b|c), NOT session_state: clicking a
# card/chip is an <a> navigation that fully reloads the page and wipes session_state,
# but query params survive. Links carry ?r= forward so history accumulates across clicks.
_RECENTS_MAX = 8

# Set each run to the "&r=..." fragment that card links append (so a card click keeps the
# recents list). Read by _card_html at render time; empty until a search resolves.
_LINK_R = ""


def _short_term(term: str) -> str:
    """Normalize a search term for the Recent list: strip, de-pipe, clip long titles."""
    term = re.sub(r"\s+", " ", (term or "").replace("|", " ")).strip()
    if len(term) <= 60:
        return term
    return term[:60].rsplit(" ", 1)[0] or term[:60]


def _get_recents() -> list:
    """Recent search terms from ?r= (most-recent-first, deduped, capped)."""
    out: list = []
    for s in (st.query_params.get("r") or "").split("|"):
        s = s.strip()
        if s and s.lower() not in [x.lower() for x in out]:
            out.append(s)
    return out[:_RECENTS_MAX]


def _encode_r(terms: list) -> str:
    """Build the ``r=…`` query fragment for the given recent terms."""
    return "r=" + quote("|".join(terms[:_RECENTS_MAX]), safe="")


def _render_recent_tags(recents: list) -> None:
    """Prior searches as clickable chips below the search box; a chip re-runs via ?q=."""
    if not recents:
        return
    rq = _encode_r(recents)  # each chip carries the recents list forward
    chips = "".join(
        f'<a class="wc-tag" href="?q={quote(t, safe="")}&{rq}" target="_self" '
        f'title="{_html.escape(t)}">{_html.escape(t)}</a>'
        for t in recents
    )
    clear = '<a class="wc-tag wc-tag-clear" href="?" target="_self" title="Clear recent searches">✕ clear</a>'
    st.markdown(
        _TAGS_CSS
        + f'<div class="wc-tags"><span class="wc-tags-lbl">Recent:</span>{chips}{clear}</div>',
        unsafe_allow_html=True,
    )


def suggest_players(search_term: str) -> list:
    """Autocomplete callback for st_searchbox.

    Returns dataset matches for the typed prefix (capped at
    ``settings.autocomplete_limit``, never the whole list) PLUS the raw typed text as an
    always-available first option — so the user can search FREE TEXT (player + set +
    league + year, e.g. "2022 Topps UEFA Lionel Messi") instead of being forced to pick a
    dataset name. Options are ``(label, value)`` pairs; st_searchbox returns the value.
    """
    term = (search_term or "").strip()
    if not term:
        return []
    matches = get_index().search(term, limit=settings.autocomplete_limit)
    options = [(m, m) for m in matches]
    # Offer the exact typed text first, unless it's already an exact dataset match.
    if term.lower() not in [m.lower() for m in matches]:
        options.insert(0, (f"🔍 Search “{term}”", term))
    return options


# ── Header ───────────────────────────────────────────────────────────────────
st.title("🃏 what-card")
st.caption(
    "Search football (soccer) trading cards across eBay and cardhobby. "
    "Pick a player from the suggestions, or type free text like "
    "“2022 Topps UEFA Lionel Messi”, add optional filters, and search."
)

index = get_index()
if len(index) == 0:
    st.warning(
        "Player dataset is empty — autocomplete is disabled. You can still type a name "
        "freely. See the README to (re)build `whatcard/players/players.txt`."
    )
else:
    st.caption(f"Autocomplete backed by **{len(index):,}** football players.")


# ── Search form ──────────────────────────────────────────────────────────────
# Player name lives OUTSIDE st.form: st_searchbox needs to rerun per keystroke to show
# live suggestions, which a form (submit-only) would suppress. The selected name is
# held in session_state and read when the form is submitted.
st.subheader("Search")

if _HAS_SEARCHBOX and len(index) > 0:
    # default_use_searchterm=True → if the user types free text and doesn't pick a
    # suggestion, the typed text itself is used as the value (free-text search).
    selected_player = st_searchbox(
        suggest_players,
        placeholder="Player name, or free text e.g. 2022 Topps UEFA Lionel Messi",
        label="Player name or free-text search",
        key="player_searchbox",
        rerun_on_update=True,
        default_use_searchterm=True,
    )
else:
    selected_player = st.text_input(
        "Player name or free-text search",
        placeholder="e.g. 2022 Topps UEFA Lionel Messi",
        key="player_text",
    )

# Recent searches as quick-click chips, right below the search box (from ?r=; the ✕ chip
# clears them by dropping all query params). The list grows as searches run (see bottom).
_render_recent_tags(_get_recents())

with st.form("card_search_form"):
    col_num, col_auto = st.columns(2)
    with col_num:
        number = st.text_input(
            "Number (optional)",
            placeholder="e.g. 10, /99, /25",
            help="Jersey number or card serial like /99. Free text — leave blank for any.",
        )
    with col_auto:
        # Blank first entry means "Any" so the field is genuinely optional.
        autograph_label = st.selectbox(
            "Autograph (optional)",
            options=["Any", "On-card", "Sticker"],
            index=0,
            help="Filter by autograph style. 'Any' does not constrain the search.",
        )

    col_active, col_sold = st.columns(2)
    with col_active:
        include_active = st.toggle(
            "In-stock / active",
            value=True,
            help="Include currently-available (active) listings.",
        )
    with col_sold:
        include_sold = st.toggle(
            "Recent sold",
            value=True,
            help="Include completed / sold listings (sold-comp history).",
        )

    submitted = st.form_submit_button("🔎 Search", use_container_width=True)


_AUTOGRAPH_MAP = {
    "Any": AutographType.ANY,
    "On-card": AutographType.ON_CARD,
    "Sticker": AutographType.STICKER,
}


# ── Rendering helpers ────────────────────────────────────────────────────────
def _status_badge(status: str) -> str:
    return "🔴 Sold" if status == ListingStatus.SOLD else "🟢 Active"


# Compact, responsive card grid. Rendered as a real CSS grid (not st.columns) so the
# column count reflows fluidly with viewport width: auto-fill + minmax packs ~8 cards
# across a wide desktop and drops to 1–2 on mobile with no horizontal page scroll.
# Titles/URLs are HTML-escaped (they carry quotes, CJK, and &) so the markup can't break.
_GRID_CSS = """
<style>
.wc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 8px;
  /* Cap at 8 columns even on ultra-wide screens: 8*140 + 7*8 gaps = 1176px. Combined
     with the 140px min this lands exactly 8 across at full width and reflows down. */
  max-width: 1176px;
}
.wc-card {
  border: 1px solid rgba(128,128,128,0.35);
  border-radius: 8px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  overflow: hidden;
  background: rgba(128,128,128,0.06);
}
.wc-card img {
  width: 100%;
  height: auto;
  aspect-ratio: 3 / 4;
  object-fit: cover;
  border-radius: 4px;
  display: block;
}
.wc-title {
  font-size: 0.72rem;
  line-height: 1.15;
  font-weight: 600;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 1.9em;
}
/* Image + title are a link that drills into "all listings like this card". */
.wc-drill { display: block; text-decoration: none; color: inherit; cursor: pointer; }
.wc-drill:hover .wc-title { text-decoration: underline; }
.wc-drill:hover img { opacity: 0.9; }
.wc-meta { font-size: 0.72rem; opacity: 0.9; }
/* The bid/buy-now amount, called out on its own line at 2x the meta size and colored
   by status: green for active listings, red for sold. */
.wc-amount { font-size: 1.44rem; font-weight: 700; line-height: 1.15; margin: 2px 0; }
.wc-amount.active { color: #16a34a; }
.wc-amount.sold { color: #dc2626; }
.wc-link { font-size: 0.72rem; }
.wc-link a { text-decoration: none; }
</style>
"""


# Vendor / auction tags in cardhobby titles (【…】, (…), （…）, […]) are noise for a
# keyword search, so strip them when a card is used as a drill-down query.
_BRACKET_NOISE = re.compile(r"[【\[（(][^】\]）)]*[】\]）)]")


def _drill_query(title: str) -> str:
    """The keyword a card drills into.

    Cardhobby titles are ``<year> <brand> <set> <player-latin> <CJK translation +
    edition/serial + fluff>``. The leading Latin/number run is the canonical product name
    (e.g. "2026 DAKA FC Barcelona Lionel Messi"); the CJK tail carries the edition/serial
    (编号25-B, #123, /99…) that would narrow a re-search down to the single clicked card.
    Prefer that head when it's substantial; otherwise fall back to the de-bracketed title.
    """
    t = re.sub(r"\s+", " ", _BRACKET_NOISE.sub(" ", title or "")).strip()
    m = re.match(r"[A-Za-z0-9][A-Za-z0-9\s.'&/-]*", t)
    head = re.sub(r"\s+", " ", m.group(0)).strip() if m else ""
    return head if len(head.split()) >= 3 else t


def _card_html(listing: CardListing) -> str:
    title = _html.escape(listing.title or "")
    price = _html.escape(listing.price_display())
    is_sold = listing.status == ListingStatus.SOLD
    badge = "🔴 Sold" if is_sold else "🟢 Active"
    raw = listing.raw if isinstance(listing.raw, dict) else {}
    # cardhobby ByWay: 2 = auction (bid), 1 = fixed price / buy now. Label the amount
    # accordingly: Current/Winning Bid for auctions, Price Buy Now for fixed-price.
    is_auction = str(raw.get("by_way")) == "2"
    if is_auction:
        label = "Winning Bid" if is_sold else "Current Bid"
    else:
        label = "Price Buy Now"
    # First line: status + what the amount represents (+ bid count / sold date).
    info = [f'<div class="wc-meta">{badge} · {label}']
    try:
        n_bids = int(raw.get("bid_count"))
    except (TypeError, ValueError):
        n_bids = None
    if is_auction and n_bids:  # bid count only makes sense for auctions
        info.append(f' · {n_bids} bid{"s" if n_bids != 1 else ""}')
    if listing.sold_date:
        info.append(f" · {_html.escape(str(listing.sold_date))[:10]}")
    info.append("</div>")
    # The amount on its own line: 2x font, green (active) / red (sold).
    amount_cls = "sold" if is_sold else "active"
    meta = "".join(info) + f'<div class="wc-amount {amount_cls}">{price}</div>'
    img = ""
    if listing.image_url:
        img = f'<img src="{_html.escape(listing.image_url, quote=True)}" loading="lazy" alt="">'
    link = ""
    if listing.url:
        url = _html.escape(listing.url, quote=True)
        src = _html.escape(listing.source)
        link = f'<div class="wc-link"><a href="{url}" target="_blank" rel="noopener">View on {src} ↗</a></div>'
    # Clicking the image/title drills into a fresh search for this card (via ?q=), keeping
    # the recents list (_LINK_R) so history accumulates across the page reload.
    drill = quote(_drill_query(listing.title), safe="")
    href = f"?q={drill}" + (f"&{_LINK_R}" if _LINK_R else "")
    return (
        '<div class="wc-card">'
        f'<a class="wc-drill" href="{href}" target="_self" '
        'title="See all listings like this card">'
        f"{img}"
        f'<div class="wc-title">{title}</div>'
        "</a>"
        f"{meta}"
        f"{link}"
        "</div>"
    )


def render_listings(listings: list[CardListing]) -> None:
    """Render listings as a compact, responsive CSS-grid of cards (up to ~8/row)."""
    if not listings:
        st.info("No listings in this group.")
        return
    cards = "".join(_card_html(l) for l in listings)
    st.markdown(_GRID_CSS + f'<div class="wc-grid">{cards}</div>', unsafe_allow_html=True)


# Sold-date strings arrive in several shapes across marketplaces (cardhobby ISO
# "2025-08-17 19:01:00"; eBay "Sep 5, 2024"), so parse best-effort into a real datetime
# to sort the Sold tab by genuine recency. Missing/unparseable dates sort oldest.
_SOLD_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
    "%b %d, %Y",
    "%d %b %Y",
    "%m/%d/%Y",
)


def _sold_sort_key(listing: CardListing) -> datetime:
    raw = listing.sold_date
    if not raw:
        return datetime.min
    s = str(raw).strip()
    if s.lower().startswith("sold "):  # eBay prefixes "Sold "
        s = s[5:].strip()
    for cand in (s, s[:19], s[:10]):
        for fmt in _SOLD_DATE_FORMATS:
            try:
                return datetime.strptime(cand, fmt)
            except ValueError:
                continue
    return datetime.min


def _render_table(listings: list[CardListing]) -> None:
    df = pd.DataFrame(
        [
            {
                "source": l.source,
                "status": l.status,
                "title": l.title,
                "price": l.price,
                "currency": l.currency,
                "sold_date": l.sold_date,
                "location": l.location,
                "url": l.url,
            }
            for l in listings
        ]
    )
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "url": st.column_config.LinkColumn("url", display_text="open"),
            "price": st.column_config.NumberColumn("price", format="%.2f"),
        },
    )


def _render_group(listings: list[CardListing], view: str) -> None:
    if not listings:
        st.info("No cards in this group.")
        return
    if view == "Table":
        _render_table(listings)
    else:
        render_listings(listings)


def render_results(result: SearchResult, query: CardQuery) -> None:
    # Surface provider-level failures cleanly (never a stack trace).
    for source, err in result.errors.items():
        st.warning(
            f"**{source}** is unavailable right now (returned no results). "
            f"This is often a datacenter-IP block — see the README proxy note. "
            f"Detail: {err[:160]}"
        )
    # eBay silently returns 0 from blocked hosts (no exception). Call that out too so an
    # empty eBay column isn't mistaken for "no matches".
    if result.counts.get(Marketplace.EBAY, 0) == 0 and Marketplace.EBAY not in result.errors:
        st.info(
            "eBay returned no listings. From datacenter IPs (e.g. Streamlit Cloud) eBay "
            "blocks scraping with a 403 — set `CARD_HTTP_PROXY` to a residential proxy "
            "to enable it. See the README."
        )

    total = len(result.listings)
    if total == 0:
        st.error(
            "No cards found for this search. Try a different player, drop the number, "
            "or toggle the sold/active filters."
        )
        return

    st.success(
        f"Found **{total}** listings for **{query.player_name}** "
        f"(eBay: {result.counts.get(Marketplace.EBAY, 0)}, "
        f"cardhobby: {result.counts.get(Marketplace.CARDHOBBY, 0)})."
    )

    # Optional client-side source filter + a table/grid toggle.
    sources_present = sorted({l.source for l in result.listings})
    fcol1, fcol2 = st.columns([2, 1])
    with fcol1:
        chosen_sources = st.multiselect(
            "Filter by source",
            options=sources_present,
            default=sources_present,
        )
    with fcol2:
        view = st.radio("View", ["Grid", "Table"], horizontal=True, label_visibility="collapsed")

    filtered = [l for l in result.listings if l.source in chosen_sources]

    # Primary grouping is by STATUS: separate Active / Sold tabs, each with its own
    # default sort — Active by lowest price, Sold by most recent sold date.
    active = [l for l in filtered if l.status != ListingStatus.SOLD]
    sold = [l for l in filtered if l.status == ListingStatus.SOLD]
    active.sort(key=lambda l: (l.price is None, l.price if l.price is not None else 0.0))
    sold.sort(key=_sold_sort_key, reverse=True)

    groups = []
    if active:
        groups.append(("🟢 Active", active, "Sorted by lowest price."))
    if sold:
        groups.append(("🔴 Sold", sold, "Sorted by most recent sold date."))
    if not groups:
        st.info("No cards match the selected sources.")
        return

    tabs = st.tabs([f"{name} ({len(items)})" for name, items, _ in groups])
    for tab, (name, items, sort_note) in zip(tabs, groups):
        with tab:
            st.caption(sort_note)
            _render_group(items, view)


def _run_and_render(name, number, autograph, inc_active, inc_sold, *, quick: bool) -> None:
    """Build + run a search and render it. ``quick`` (a card/tag click via ?q=) shows a
    context banner; use the Recent chips above to jump back to an earlier search."""
    if not name:
        st.error("Please enter a player name or search text before searching.")
        return
    if not (inc_active or inc_sold):
        st.error("Enable at least one of **In-stock / active** or **Recent sold**.")
        return
    try:
        query = CardQuery(
            player_name=name,
            number=number,
            autograph=autograph,
            include_active=inc_active,
            include_sold=inc_sold,
        )
    except ValueError as exc:
        st.error(f"Invalid search: {exc}")
        return
    if quick:
        st.markdown(
            f"🔎 Quick search — **{_html.escape(query.player_name)}** "
            "&nbsp;·&nbsp; <span style='opacity:0.6'>use Recent above to jump back</span>",
            unsafe_allow_html=True,
        )
    with st.spinner(f"Searching eBay + cardhobby for “{query.player_name}”…"):
        result = _search_cached(
            query.player_name, query.number, query.autograph,
            query.include_active, query.include_sold,
        )
    render_results(result, query)


# ── Resolve the active search ────────────────────────────────────────────────
# Priority: a clicked card/chip (?q=) wins; else the last form search (session_state,
# so filter/view reruns keep it — note it's lost on the full reload an <a> click causes,
# which is fine: after a card click you're browsing via quick-searches + Recent chips).
drill_q = (st.query_params.get("q") or "").strip()

if submitted and (selected_player or "").strip():
    st.session_state["form_search"] = {
        "name": selected_player.strip(),
        "number": number,
        "autograph": _AUTOGRAPH_MAP[autograph_label],
        "active": include_active,
        "sold": include_sold,
    }
    if "q" in st.query_params:  # a fresh form search supersedes any drill-down
        del st.query_params["q"]
    drill_q = ""

_active_term = None
if drill_q:
    _active_term = drill_q
elif st.session_state.get("form_search"):
    _active_term = st.session_state["form_search"]["name"]

# Record the active term in the URL recents (so it survives reloads + card clicks) and
# expose the forward "&r=" fragment card links use. Only write when it changed (writing
# query_params is a no-op reload guard — avoids any chance of a rerun loop).
if _active_term:
    _new_recents = []
    for t in [_short_term(_active_term), *_get_recents()]:
        if t and t.lower() not in [x.lower() for x in _new_recents]:
            _new_recents.append(t)
    _new_recents = _new_recents[:_RECENTS_MAX]
    _LINK_R = _encode_r(_new_recents)
    if st.query_params.get("r") != "|".join(_new_recents):
        st.query_params["r"] = "|".join(_new_recents)

if drill_q:
    # A card/chip click is a fresh free-text search on that term (active + sold, no
    # number/autograph filter).
    _run_and_render(drill_q, None, AutographType.ANY, True, True, quick=True)
elif st.session_state.get("form_search"):
    fs = st.session_state["form_search"]
    _run_and_render(fs["name"], fs["number"], fs["autograph"], fs["active"], fs["sold"], quick=False)
else:
    st.info("Enter a player name and press **Search** to see listings.")

"""what-card — Streamlit UI for searching football (soccer) trading cards.

Single-page app: a search form (player-name autocomplete + optional card number +
optional autograph type + recent-sold / in-stock toggles) that fans out to the eBay
and cardhobby providers via ``whatcard.search`` and renders the normalized listings
grouped/filterable by source.

Mirrors ls-1x's app conventions: ``st.set_page_config`` is the first Streamlit call,
dark theme is set in ``pyproject.toml`` ``[theme]``, and this file is kept byte-for-byte
identical to ``streamlit_app.py`` (the Streamlit Community Cloud entry point).
"""

import pandas as pd
import streamlit as st

# set_page_config MUST be the first Streamlit command.
st.set_page_config(
    page_title="what-card — Football Card Search",
    page_icon="🃏",
    layout="wide",
    initial_sidebar_state="collapsed",
)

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


def suggest_players(search_term: str) -> list[str]:
    """Autocomplete callback for st_searchbox — top-N matches for the typed prefix.

    Never renders the whole list; caps at ``settings.autocomplete_limit`` suggestions.
    """
    if not search_term:
        return []
    return get_index().search(search_term, limit=settings.autocomplete_limit)


# ── Header ───────────────────────────────────────────────────────────────────
st.title("🃏 what-card")
st.caption(
    "Search football (soccer) trading cards across eBay and cardhobby. "
    "Type a player name for suggestions, add optional filters, and search."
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
    selected_player = st_searchbox(
        suggest_players,
        placeholder="Start typing a player name… e.g. Messi",
        label="Player name",
        key="player_searchbox",
        rerun_on_update=True,
    )
else:
    selected_player = st.text_input(
        "Player name",
        placeholder="e.g. Lionel Messi",
        key="player_text",
    )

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


def render_listings(listings: list[CardListing]) -> None:
    """Render a set of listings as a responsive grid of cards with thumbnails."""
    if not listings:
        st.info("No listings in this group.")
        return
    cols_per_row = 3
    for i in range(0, len(listings), cols_per_row):
        row = listings[i : i + cols_per_row]
        cols = st.columns(cols_per_row)
        for col, listing in zip(cols, row):
            with col:
                with st.container(border=True):
                    if listing.image_url:
                        st.image(listing.image_url, use_container_width=True)
                    st.markdown(f"**{listing.title[:110]}**")
                    meta = f"{_status_badge(listing.status)} · **{listing.price_display()}**"
                    if listing.sold_date:
                        meta += f" · sold {listing.sold_date}"
                    st.caption(meta)
                    if listing.location:
                        st.caption(f"📍 {listing.location}")
                    if listing.url:
                        st.markdown(f"[View on {listing.source} ↗]({listing.url})")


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

    if view == "Table":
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
                for l in filtered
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
        return

    # Grid view, grouped by source in tabs.
    tabs = st.tabs([f"{s} ({sum(1 for l in filtered if l.source == s)})" for s in chosen_sources] or ["Results"])
    for tab, source in zip(tabs, chosen_sources):
        with tab:
            group = [l for l in filtered if l.source == source]
            # Within a source, show active first then sold.
            group.sort(key=lambda l: (l.status == ListingStatus.SOLD,))
            render_listings(group)


# ── Run search on submit ─────────────────────────────────────────────────────
if submitted:
    player_name = (selected_player or "").strip()
    if not player_name:
        st.error("Please enter a player name before searching.")
    elif not (include_active or include_sold):
        st.error("Enable at least one of **In-stock / active** or **Recent sold**.")
    else:
        try:
            query = CardQuery(
                player_name=player_name,
                number=number,
                autograph=_AUTOGRAPH_MAP[autograph_label],
                include_active=include_active,
                include_sold=include_sold,
            )
        except ValueError as exc:
            st.error(f"Invalid search: {exc}")
        else:
            with st.spinner(f"Searching eBay + cardhobby for “{player_name}”…"):
                result = run_search(query)
            render_results(result, query)
else:
    st.info("Enter a player name and press **Search** to see listings.")

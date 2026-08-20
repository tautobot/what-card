# CLAUDE.md

Guidance for working in the **what-card** repository.

## Project Overview

A single-page **Streamlit** app to search **football (soccer) trading cards** across
marketplaces (**eBay** + **cardhobby**). Player-name autocomplete (~88k names), optional
card number + autograph filters, and active/sold toggles. Results are normalized and
rendered in a grouped grid/table. Stateless — no database, no user accounts.

Conventions mirror the reference project `../ls-1x` (Poetry, `package-mode = false`,
pydantic-settings + structlog, a `providers/` abstraction, byte-identical
`app.py`/`streamlit_app.py`).

## Tech Stack

- **Python** `^3.11` (built/verified on 3.11.9)
- **Poetry** (`package-mode = false`) — install poetry into the 3.11 env, then
  `poetry env use "$(pyenv which python)"`
- **Streamlit** (UI) + **streamlit-searchbox** (typeahead)
- **httpx** (async HTTP) + **selectolax** (fast HTML parsing) + **tenacity** (retries)
- **pydantic v2** + **pydantic-settings** (models + config) + **structlog** (logging)
- **pandas** (table view)

## Commands

```bash
poetry install                                             # deps
poetry run streamlit run app.py --server.port <PORT>       # run (pick a FREE port)
poetry run python tests/run_all.py                         # full test suite (CI gate)
poetry run python scripts/build_player_dataset.py          # rebuild players.txt (offline)
poetry run python scripts/seed_test_data.py                # QA seed/verify (real searches)
poetry run python -m pyflakes whatcard app.py              # lint (unused/undefined)
poetry run python -m compileall -q whatcard app.py         # syntax gate
```

Dev server: **always pick a unique free port in 3010–3099** (multiple worktrees run
concurrently; default 8501 clashes).

## Architecture

Vertical slice per search:

```
CardQuery (UI form) → search.run_search → asyncio.gather over providers
  → EbayProvider.search / CardHobbyProvider.search → list[CardListing] (normalized)
  → merged SearchResult → grid/table render in app.py
```

- **`whatcard/config.py`** — `Settings` (pydantic-settings, `CARD_*` env, `.env`) +
  `configure_logging()` (structlog: JSON, or console on `CARD_LOG_LEVEL=DEBUG`) + `logger`.
- **`whatcard/models.py`** — `CardQuery` (validates/normalizes input, builds the search
  keyword) and `CardListing` (the one normalized shape every provider returns).
- **`whatcard/enums.py`** — `AutographType` (`""`/`oncard`/`sticker`), `ListingStatus`
  (`active`/`sold`), `Marketplace` (`ebay`/`cardhobby`). Ported `BaseEnum` helper.
- **`whatcard/providers/base.py`** — `BaseProvider` ABC. **Contract: `search()` must never
  raise — log + return `[]` on any failure.**
- **`whatcard/providers/ebay.py`** — public-search HTML scraper. Resilient to eBay's
  `.s-card__*` (modern) and `.s-item__*` (legacy) layouts. `parse_html()` is split out for
  fixture testing.
- **`whatcard/providers/cardhobby.py`** — JSON-gateway client (`gatewayapi.cardhobby.com`).
  `parse_response()` split out for fixture testing.
- **`whatcard/players/loader.py`** — `PlayerIndex`: load-once, accent-fold, prefix/substring
  match capped at top-N. Wrapped by `st.cache_resource` in `app.py`.
- **`whatcard/search.py`** — concurrent fan-out; one provider failing is recorded in
  `SearchResult.errors`, never sinks the others.

## Conventions

- **Providers never raise.** Fetch/parse failures → structured `logger.warning`/`.exception`
  + return `[]`. Include a response-body snippet in warnings so a block page (403/451/HTML)
  is diagnosable from logs. Follow this for any new provider.
- **Parsers are split from network calls** (`parse_html` / `parse_response`) so they can be
  unit-tested against a **saved fixture** in `tests/fixtures/` — tests must not hit the live
  network.
- **Tests are plain scripts** (a `check()` helper, non-zero exit on failure) — no pytest.
  Add new modules to `tests/run_all.py`.
- **`app.py` and `streamlit_app.py` are byte-identical.** Change one, `cp app.py
  streamlit_app.py`. `st.set_page_config(...)` must be the first Streamlit call.
- **The player dataset is built offline**, never fetched at request time. To scale, point
  `CARD_PLAYER_DATASET_PATH` at a bigger file — no code change.
- **Never commit secrets.** `.env` is gitignored; only `.env_template` (placeholders) is
  tracked. All config has working defaults.
- **Do not commit/push** unless the user asks (see PIPELINE.md refusal rule).

## Environment Variables

See the `.env` table in `README.md`. All prefixed `CARD_`, all with defaults. Key ones:
`CARD_HTTP_PROXY` (for datacenter-IP blocks), `CARD_PLAYER_DATASET_PATH` (scale
autocomplete), `CARD_LOG_LEVEL` (`DEBUG` for readable logs).

## Known limitations (real, documented)

- **eBay 403s datacenter IPs** (incl. Streamlit Cloud) — returns `[]` there; needs a
  residential IP or `CARD_HTTP_PROXY`. Parser verified via fixtures regardless.
- **cardhobby sold listings are disabled** — the sold endpoint is signature-gated; we
  degrade to `[]`. Only active/on-sale listings return.
- **cardhobby keyword relevance is loose** — some queries return the broad catalog rather
  than exact matches (marketplace-side behavior).
- **Player dataset is ~88k, not "millions"** — largest reliably-fetchable no-auth source;
  scale via the Wikidata path or a custom file (README).

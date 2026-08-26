# what-card

A single-page **Streamlit** app for searching **football (soccer) trading cards** across
marketplaces. Type a player name (autocomplete backed by ~88k real players), add an
optional card number and autograph type, toggle **in-stock / active** and **recent sold**
filters, and search **eBay** and **cardhobby** at once. Results are normalized into one
shape and rendered in a grouped, filterable grid (or a table).

> Architecture and conventions mirror the reference project `ls-1x`: a Poetry project
> (`package-mode = false`), a `whatcard/` package with `config.py` (pydantic-settings +
> structlog), `models.py`, `enums.py`, a `providers/` abstraction (`base.py` + one module
> per site), a `players/` autocomplete loader, and a `search.py` orchestrator that fans out
> to providers concurrently. `app.py` and `streamlit_app.py` are byte-identical (the
> Streamlit Community Cloud entry-point convention).

---

## Quick start

```bash
# 1. Python 3.11 (this repo targets ^3.11; 3.11.9 is used here)
pyenv install 3.11.9        # if not already installed
pyenv local 3.11.9

# 2. Poetry
pip install poetry

# 3. Config (all values have working defaults — an empty .env runs fine)
cp .env_template .env

# 4. Install
poetry env use "$(pyenv which python)"   # point Poetry at 3.11.9
poetry install

# 5. Run (pick a free port to avoid clashes across worktrees)
poetry run streamlit run app.py --server.port 8501
```

Open http://localhost:8501, type a player name, and search.

---

## Configuration (`.env`)

All settings are prefixed `CARD_` and loaded by `whatcard/config.py`. Every one has a
working default; override only when a host changes or you need a proxy.

| Env var | Default | Purpose |
|---|---|---|
| `CARD_EBAY_BASE_URL` | `https://www.ebay.com` | eBay public-search base URL (scraper) |
| `CARD_EBAY_CLIENT_ID` | _(unset)_ | eBay Browse API "App ID" / Client ID — enables the official API for **active** listings |
| `CARD_EBAY_CLIENT_SECRET` | _(unset)_ | eBay Browse API "Cert ID" / Client Secret |
| `CARD_EBAY_API_BASE` | `https://api.ebay.com` | eBay API host (`https://api.sandbox.ebay.com` for sandbox keys) |
| `CARD_EBAY_MARKETPLACE_ID` | `EBAY_US` | eBay marketplace for the Browse API |
| `CARD_CARDHOBBY_BASE_URL` | `https://www.cardhobby.com` | cardhobby SPA host (used to build item deep-links) |
| `CARD_HTTP_TIMEOUT` | `15.0` | Per-request timeout (seconds) |
| `CARD_MAX_RESULTS_PER_PROVIDER` | `60` | Cap on listings kept per provider per search |
| `CARD_HTTP_PROXY` | _(unset)_ | Outbound proxy for provider requests (see datacenter-IP note) |
| `CARD_PLAYER_DATASET_PATH` | _(unset → bundled)_ | Path to a larger player-name file to scale autocomplete |
| `CARD_AUTOCOMPLETE_LIMIT` | `20` | Max typeahead suggestions per keystroke |
| `CARD_LOG_LEVEL` | `INFO` | `DEBUG` => human-readable structlog console output; else JSON |

**Locally:** put these in `.env` (gitignored — never committed).
**On Streamlit Community Cloud:** put them in the app's **Settings → Secrets** (encrypted,
not in the repo) as TOML, e.g.:

```toml
CARD_EBAY_CLIENT_ID = "your-prod-app-id"
CARD_EBAY_CLIENT_SECRET = "your-prod-cert-id"
# CARD_HTTP_PROXY = "http://user:pass@host:port"
```

`app.py` bridges any `CARD_*` secret into `os.environ` before config loads, so Cloud
secrets are read exactly like a local `.env` — no code or `.env` file committed with keys.

---

## Player autocomplete data

The typeahead is backed by a bundled, newline-delimited name file at
**`whatcard/players/players.txt`** — loaded once and cached (`st.cache_resource`), then
matched with case-/accent-insensitive prefix+substring search capped at the top 20. The
whole list is **never** rendered in a widget.

### What ships

| Source | Rows shipped | Notes |
|---|---|---|
| **Transfermarkt mirror** (`salimt/football-datasets` → `player_profiles.csv`) | **87,687** distinct names | Single static CSV, no auth, fetched in ~4s at build time. `player_name` column, trailing ` (id)` suffix stripped, deduped, sorted. This is what's in `players.txt`. |

The brief's aspiration was "millions of players." We shipped the **largest source that is
reliably fetchable without auth in seconds** (~88k) rather than fabricate a giant list, and
made scaling a one-line config change (below). The loader is dataset-agnostic — point it at
a bigger file and it just works.

### Rebuilding / scaling the dataset

The bundled file is produced by an **offline, build-time** script (never called at
request time):

```bash
# Rebuild the shipped ~88k list from the Transfermarkt mirror:
poetry run python scripts/build_player_dataset.py

# Scale to ~390k names via Wikidata SPARQL (occupation = association football player).
# Slow (several minutes) and occasionally flaky — runs offline with retry/backoff:
poetry run python scripts/build_player_dataset.py --source wikidata

# Union both sources, deduped:
poetry run python scripts/build_player_dataset.py --source both

# Or point the app at your own millions-row file without rebuilding anything:
echo 'CARD_PLAYER_DATASET_PATH=/path/to/players.txt' >> .env
```

**Wikidata scale note:** the public SPARQL endpoint has a ~60s query cap and can 502 on
heavy queries, so we paginate with `LIMIT/OFFSET` (10k/page), use the label-service query
form, retry with backoff, and drop rows whose label is a bare Q-ID. It is a *build-time
batch job to grow the bundled file*, never a request-time dependency.

---

## Providers & limitations (be honest)

Both providers normalize to a common `CardListing`:
`{ source, title, price, currency, url, image_url, status (sold|active), sold_date, location }`.
A provider that fails or hits changed markup **returns `[]` with a logged reason — it never
crashes the UI.**

### cardhobby (`whatcard/providers/cardhobby.py`)

cardhobby.com is a Vue SPA; its search is served by a JSON gateway at
`gatewayapi.cardhobby.com`. We call that gateway directly (no HTML scraping):

- **Active / on-sale — works.** `POST /sale/api/SearchCommodity/SearchCommodity` with
  `{"keyword","pageIndex","pageSize"}` returns JSON with no auth, **from datacenter IPs**.
  This is the primary working data source. Prices come pre-converted to USD.
- **Sold — not enabled.** The sold index (`POST /search/api/...`) requires a request
  signature the SPA/app attaches; an unsigned call is rejected with
  `{"msg":"非法请求!","result":0}` ("illegal request"). We attempt it and degrade to `[]`
  with a logged reason. Enabling it requires reversing the bundle's signing (a follow-up).
- **Loose keyword matching.** For some inputs the gateway ignores the keyword and returns
  its full catalog (e.g. Latin gibberish returns the same total as a real name). So a
  cardhobby result set may include cards unrelated to the exact query — this is a
  marketplace-side relevance behavior, not a parsing bug.

### eBay (`whatcard/providers/ebay.py`, `_ebay_api.py`)

eBay has **two data paths**:

**1. Browse API (official — recommended, for active listings).** Set a **production**
keyset from [developer.ebay.com](https://developer.ebay.com) via `CARD_EBAY_CLIENT_ID`
(App ID) and `CARD_EBAY_CLIENT_SECRET` (Cert ID). `whatcard/providers/_ebay_api.py` then
mints an OAuth **client-credentials** application token (cached ~2 h) and calls
`buy/browse/v1/item_summary/search`. This works **from datacenter IPs** (Streamlit Cloud
included) — no proxy needed. eBay auctions map to "Current Bid", fixed-price to "Price Buy
Now" (reusing the same status logic as cardhobby).

- **Sold comps are not available via the Browse API** (the old Finding API is retired;
  Marketplace Insights is access-restricted), so **sold listings always use the scraper
  below** — which still needs a residential IP / proxy on a blocked host.
- To get a keyset: create an eBay Developer account → **Application Keys** → copy the
  **Production** App ID + Cert ID. No user login/consent is needed for public search.
- Quick check once you have keys: `poetry run python scripts/ebay_api_check.py "lionel messi"`.

**2. HTML scraper (fallback / no keyset / sold).** eBay search pages are server-rendered
HTML; we fetch `/sch/i.html` and parse with selectolax, resilient across eBay's two
layouts (`.s-card__*` modern, `.s-item__*` legacy), with sold-date via a `Sold Mon D, YYYY`
regex. Params: `_nkw`, `LH_Sold=1&LH_Complete=1` (sold), `LH_BIN=1` (active/BIN).

- **The scraper is blocked from datacenter IPs** — a plain request from a cloud host
  returns **HTTP 403** (IP-reputation, not a JS challenge; a better User-Agent doesn't fix
  it). From a **residential IP**, or via a residential proxy in `CARD_HTTP_PROXY`, it
  returns real HTML and parses normally. The parser is verified against saved fixtures
  (`tests/fixtures/ebay_*.html`); the Browse API parser against `ebay_browse_active.json`.

**So:** with a Browse API keyset you get **active** listings anywhere; **sold** still needs
a residential IP/proxy. Without a keyset, both need a residential IP/proxy.

### Datacenter-IP / proxy caveat (both providers)

Marketplaces commonly block datacenter IP ranges. If a provider returns nothing on a
server host, set an outbound proxy in an allowed region:

```
CARD_HTTP_PROXY=http://user:pass@host:port
```

On Streamlit Community Cloud, add it under **Settings → Secrets**.

---

## Tests

Plain-script test suite (no pytest required), matching `ls-1x`'s convention. Providers are
tested against **saved fixtures** — tests never hit the live network, and every provider's
network-failure path is asserted to return `[]` (not raise).

```bash
poetry run python tests/run_all.py        # run everything (CI gate)

# or individually:
poetry run python tests/test_models.py
poetry run python tests/test_players.py
poetry run python tests/test_cardhobby_provider.py   # parses tests/fixtures/cardhobby_active.json
poetry run python tests/test_ebay_provider.py        # parses tests/fixtures/ebay_*.html
poetry run python tests/test_search.py               # orchestrator fan-out resilience
```

### Seed / verify data for QA

```bash
poetry run python scripts/seed_test_data.py          # drives real searches + eBay fixture replay
poetry run python scripts/seed_test_data.py --keyword "cristiano ronaldo"
poetry run python scripts/seed_test_data.py --clean  # no-op (app is stateless)
```

---

## Project layout

```
app.py / streamlit_app.py     Streamlit UI (byte-identical; Community-Cloud convention)
whatcard/
  config.py                   Settings (pydantic-settings, CARD_* env) + structlog
  custom_logger.py            Coloured stdlib logging formatter (parity with ls-1x)
  enums.py                    AutographType / ListingStatus / Marketplace
  models.py                   CardQuery (search input) + CardListing (normalized output)
  search.py                   Concurrent provider fan-out + merge (SearchResult)
  players/
    loader.py                 PlayerIndex: load-once + fold + prefix/substring match
    players.txt               Bundled ~88k player names (built by scripts/)
  providers/
    base.py                   BaseProvider ABC (search() must never raise)
    ebay.py                   eBay public-search HTML scraper (selectolax)
    cardhobby.py              cardhobby JSON-gateway client
scripts/
  build_player_dataset.py     Offline dataset builder (transfermarkt / wikidata)
  seed_test_data.py           QA seed/verify (drives the real search path)
tests/
  fixtures/                   Saved HTML/JSON captured from each marketplace
  test_*.py, run_all.py       Plain-script unit + integration suite
```

---

## Deploying headless (VM / GCP)

Same pattern as `ls-1x`:

```bash
nohup poetry run streamlit run app.py --server.port 8501 --server.address 0.0.0.0 \
  --server.headless true > app.log 2>&1 &
```

Open the port in your firewall (e.g. GCP VPC firewall rule for TCP 8501), optionally front
it with Nginx + Let's Encrypt for a domain + HTTPS.

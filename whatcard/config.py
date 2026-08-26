"""Settings + logging for what-card.

Mirrors ls-1x's ``horus/json_sync/settings.py`` convention: a pydantic-settings
``BaseSettings`` loaded from ``.env`` with an env prefix, plus a ``configure_logging``
that sets up structlog (JSON by default, human-readable console when
``CARD_LOG_LEVEL=DEBUG``). All values have sensible defaults so the app runs with an
empty ``.env`` — override only when a marketplace host changes or an outbound proxy
is required.
"""

from __future__ import annotations

import logging
import os

import structlog
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env early so os.environ-based lookups (e.g. the player dataset path) and the
# pydantic Settings below both see the same file.
load_dotenv()

CODE_HOME = os.path.abspath(os.path.dirname(__file__) + "/..")


class Settings(BaseSettings):
    """what-card runtime settings.

    Env vars are prefixed ``CARD_`` to keep them self-contained and avoid colliding
    with anything else on the host. Unset values fall back to the defaults below.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="CARD_",
        extra="ignore",
    )

    # ── eBay provider ────────────────────────────────────────────────────────
    # Public search endpoint (no API key). Active vs sold is toggled via query
    # params appended at request time (LH_Sold / LH_Complete / LH_BIN), not here.
    ebay_base_url: str = "https://www.ebay.com"

    # ── eBay Browse API (optional — official route for ACTIVE listings) ───────
    # Provide a PRODUCTION keyset from developer.ebay.com and eBay active listings
    # come from the Browse API (OAuth client-credentials) instead of the HTML scraper
    # (which datacenter IPs get 403'd from). SOLD comps are NOT available via this API
    # (Finding API retired; Marketplace Insights is access-restricted), so sold still
    # uses the scraper. Leave either empty => scraper-only, unchanged behaviour.
    ebay_client_id: str | None = None       # eBay "App ID" / OAuth Client ID
    ebay_client_secret: str | None = None   # eBay "Cert ID" / OAuth Client Secret
    # API host + marketplace. Sandbox host: https://api.sandbox.ebay.com.
    ebay_api_base: str = "https://api.ebay.com"
    ebay_marketplace_id: str = "EBAY_US"

    # ── cardhobby provider ───────────────────────────────────────────────────
    cardhobby_base_url: str = "https://www.cardhobby.com"

    # ── HTTP behaviour ───────────────────────────────────────────────────────
    http_timeout: float = 15.0
    # Max listings to keep per provider per search (keeps the UI responsive and the
    # payload small — marketplace pages can return hundreds of rows).
    max_results_per_provider: int = 60

    # Optional outbound proxy for provider requests. Marketplaces (especially
    # cardhobby, a China-hosted site) frequently block datacenter IP ranges — e.g.
    # Streamlit Community Cloud. From a blocked host set CARD_HTTP_PROXY to a proxy
    # in an allowed region, e.g. "http://user:pass@host:port". Empty => direct.
    http_proxy: str | None = None

    # ── Player autocomplete dataset ──────────────────────────────────────────
    # Path to a newline- or CSV-delimited player-name dataset. Leave empty to use
    # the bundled dataset at whatcard/players/players.txt. Point this at a larger
    # file (millions of names) to scale the autocomplete without code changes.
    player_dataset_path: str | None = None
    # Max autocomplete suggestions rendered per keystroke.
    autocomplete_limit: int = 20

    # ── Logging ──────────────────────────────────────────────────────────────
    log_level: str = "INFO"


settings = Settings()


def configure_logging() -> None:
    """Configure structlog — JSON by default, console renderer on DEBUG.

    Ported from ls-1x's ``json_sync.settings.configure_logging``. ``format_exc_info``
    is included so a provider failure logs a real traceback (not just
    ``"exc_info": true``), which is what makes a marketplace block page diagnosable
    from the logs.
    """
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            (
                structlog.dev.ConsoleRenderer()
                if settings.log_level.upper() == "DEBUG"
                else structlog.processors.JSONRenderer()
            ),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper(), logging.INFO)
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


# Configure once on import so any module that grabs ``structlog.get_logger()`` gets a
# ready pipeline. Streamlit re-imports are cheap thanks to cache_logger_on_first_use.
configure_logging()

logger = structlog.get_logger()

"""Load and search the football-player-name dataset for autocomplete.

Design goals:

* **Load once.** The name list (currently ~88k names, scalable to hundreds of
  thousands / millions via a bigger file) is read from disk exactly once and held in
  memory. In the Streamlit app this is wrapped by ``st.cache_resource`` (see
  ``app.py``) so it survives reruns; the module also memoizes at import scope so
  non-Streamlit callers (tests, scripts) don't re-read the file.
* **Never render the whole list in a widget.** The UI only ever sees the top-N
  suggestions for the current typed prefix (default 20). Matching is done here.
* **Cheap matching.** Case-/accent-insensitive. Prefix matches rank above interior
  substring matches; ties break on the shorter, then alphabetically. This keeps the
  typeahead responsive even on a large list because it's a single linear scan over
  pre-normalized keys with an early cap once enough prefix hits are found.

Dataset source is resolved in this order:
  1. ``CARD_PLAYER_DATASET_PATH`` env / ``settings.player_dataset_path`` (scale hook —
     point at a millions-row file with no code change),
  2. the bundled ``whatcard/players/players.txt``.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import structlog

from whatcard.config import settings

logger = structlog.get_logger()

_BUNDLED = Path(__file__).resolve().parent / "players.txt"


def _fold(s: str) -> str:
    """Casefold + strip diacritics so 'Ozil' matches 'Özil' and 'MESSI' matches
    'Messi'. NFKD decomposition drops combining marks (category 'Mn')."""
    decomposed = unicodedata.normalize("NFKD", s)
    without_marks = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    return without_marks.casefold().strip()


def _dataset_path() -> Path:
    configured = settings.player_dataset_path
    if configured:
        p = Path(configured).expanduser()
        if p.exists():
            return p
        logger.warning(
            "player_dataset_path_missing",
            configured=str(p),
            fallback=str(_BUNDLED),
        )
    return _BUNDLED


def load_player_names(path: Path | None = None) -> list[str]:
    """Read the raw player names from disk (one per line). Blank/dup-safe.

    Never raises on a missing/unreadable file — logs and returns ``[]`` so the app
    degrades to a plain text input rather than crashing.
    """
    p = path or _dataset_path()
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        logger.exception("player_dataset_read_error", path=str(p))
        return []
    seen: set[str] = set()
    names: list[str] = []
    for line in text.splitlines():
        name = line.strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    logger.info("player_dataset_loaded", path=str(p), count=len(names))
    return names


class PlayerIndex:
    """An in-memory, searchable index of player names.

    Holds the original display strings plus their folded (case/accent-insensitive)
    keys so matching is a single pass with no per-keystroke re-normalization.
    """

    def __init__(self, names: list[str]) -> None:
        self.names = names
        # Parallel list of folded keys, index-aligned with ``names``.
        self._keys = [_fold(n) for n in names]

    def __len__(self) -> int:
        return len(self.names)

    def search(self, query: str, limit: int | None = None) -> list[str]:
        """Return up to ``limit`` player names matching ``query``.

        Ranking: prefix matches (the query is a prefix of the name) rank above
        interior-substring matches; within each bucket, shorter names rank first, then
        alphabetically (casefold). An empty/whitespace query returns ``[]`` — the UI
        shows nothing until the user types, which also avoids dumping the whole list.

        Correctness note: we scan the **entire** name list (a single pass over ~88k
        pre-folded keys — a few ms). An earlier version broke out of the scan once it
        had "enough" prefix hits in file order, then sorted — but because the dataset is
        alphabetically ordered, that dropped legitimately top-ranked names that sort
        early by (len, name) yet appear late in file order (e.g. "aaron" would omit
        "Aaron Ramsey"). A full scan with an explicit sort is both correct and fast.
        """
        limit = limit or settings.autocomplete_limit
        q = _fold(query)
        if not q:
            return []
        prefix: list[str] = []
        contains: list[str] = []
        for name, key in zip(self.names, self._keys):
            pos = key.find(q)
            if pos == 0:
                prefix.append(name)
            elif pos > 0:
                contains.append(name)
        prefix.sort(key=lambda n: (len(n), n.casefold()))
        contains.sort(key=lambda n: (len(n), n.casefold()))
        return (prefix + contains)[:limit]


# Module-scope memo so tests / non-Streamlit callers load the file once. The Streamlit
# app layers st.cache_resource on top of get_player_index for cross-rerun caching.
_INDEX: PlayerIndex | None = None


def get_player_index() -> PlayerIndex:
    global _INDEX
    if _INDEX is None:
        _INDEX = PlayerIndex(load_player_names())
    return _INDEX

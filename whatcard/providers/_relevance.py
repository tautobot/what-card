"""Client-side relevance filter for marketplace listings.

A safety net on top of server-side keyword search. The cardhobby gateway, even when
correctly signed, does loose/tokenized matching and can still let through some
off-target cards (and its sold index is broad). This filter keeps only listings whose
title actually mentions the searched player — matching the player's Latin name tokens
(surname at minimum, case/accent-insensitive) OR a known Chinese rendering for a handful
of superstars (cardhobby titles are mixed Latin + Chinese).

Deliberately small: a builtin alias map for the biggest names, plus a general
token-overlap rule that works for everyone else. Not an attempt at full NLP.
"""

from __future__ import annotations

import re
import unicodedata

# Chinese renderings for a handful of superstars (many cardhobby titles use only the
# Chinese name). Keys are lowercased Latin full names; values are the CJK strings to
# look for verbatim in a title. Intentionally short — extend as needed.
_CN_ALIASES: dict[str, tuple[str, ...]] = {
    "lionel messi": ("梅西",),
    "messi": ("梅西",),
    "cristiano ronaldo": ("C罗", "罗纳尔多", "克里斯蒂亚诺"),
    "ronaldo": ("罗纳尔多", "C罗"),
    "kylian mbappe": ("姆巴佩",),
    "mbappe": ("姆巴佩",),
    "erling haaland": ("哈兰德",),
    "haaland": ("哈兰德",),
    "neymar": ("内马尔",),
    "vinicius junior": ("维尼修斯",),
    "vinicius": ("维尼修斯",),
    "jude bellingham": ("贝林厄姆", "贝林汉姆"),
    "bellingham": ("贝林厄姆", "贝林汉姆"),
    "harry kane": ("凯恩",),
    "mohamed salah": ("萨拉赫",),
    "salah": ("萨拉赫",),
    "endrick": ("恩德里克",),
}

# Latin-name tokens too short/common to be a reliable surname match on their own.
_STOPWORDS = {"de", "da", "van", "der", "el", "al", "dos", "di", "le", "la", "jr", "junior", "st"}
_NON_ALNUM = re.compile(r"[^\w\s]", re.UNICODE)


def _fold(s: str) -> str:
    """Casefold + strip diacritics (Ö→o, é→e) for accent-insensitive matching."""
    decomposed = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").casefold()


def _latin_tokens(name: str) -> list[str]:
    folded = _NON_ALNUM.sub(" ", _fold(name))
    return [t for t in folded.split() if len(t) >= 3 and t not in _STOPWORDS]


def title_matches_player(title: str, player_name: str) -> bool:
    """True if ``title`` plausibly refers to ``player_name``.

    Rule: the title must contain the player's SURNAME (last significant Latin token)
    case/accent-insensitively, OR contain a known Chinese alias for the player. If the
    player name yields no usable Latin token (e.g. a single very short name), fall back
    to requiring ANY name token — never match everything.
    """
    if not title or not player_name:
        return False
    folded_title = _fold(title)

    # Chinese-alias hit (checked on the raw title — CJK isn't affected by folding).
    key = _fold(player_name).strip()
    for alias in _CN_ALIASES.get(key, ()):  # exact full-name key
        if alias in title:
            return True

    tokens = _latin_tokens(player_name)
    if not tokens:
        # Degenerate name (all short/stopwords): match any non-trivial fragment.
        frag = _fold(player_name).strip()
        return bool(frag) and frag in folded_title

    # Primary signal: the surname (last token) appears in the title.
    surname = tokens[-1]
    if surname in folded_title:
        return True
    # Secondary: for multi-token names, a first-name + any-other-token co-occurrence
    # guards against a surname that's also a common word.
    hits = sum(1 for t in tokens if t in folded_title)
    return hits >= 2


def filter_relevant(listings, player_name: str):
    """Return only listings whose title matches the player. ``listings`` are objects
    with a ``.title`` attribute (CardListing) — kept generic for testability."""
    return [l for l in listings if title_matches_player(getattr(l, "title", ""), player_name)]

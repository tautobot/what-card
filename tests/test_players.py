"""Unit suite for the player-autocomplete loader + matcher (whatcard/players).

Plain-script convention (matches ls-1x): run standalone, exits non-zero on any
failure. Uses a small in-memory name list plus a temp file — never depends on the
bundled ~88k dataset so it's deterministic.

    poetry run python tests/test_players.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from whatcard.players.loader import PlayerIndex, _fold, load_player_names

_PASS = 0
_FAIL = 0
_FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
    else:
        _FAIL += 1
        _FAILURES.append(msg)
        print(f"  FAIL: {msg}")


SAMPLE = [
    "Lionel Messi",
    "Mesut Özil",
    "Messias",
    "Cristiano Ronaldo",
    "Ronaldinho",
    "Kylian Mbappé",
    "Zinedine Zidane",
    "Neymar",
]


def test_fold_casefold_and_accents():
    check(_fold("MESSI") == "messi", "fold lowercases")
    check(_fold("Özil") == "ozil", "fold strips diacritics (Özil -> ozil)")
    check(_fold("Mbappé") == "mbappe", "fold strips accent (é -> e)")
    check(_fold("  Neymar  ") == "neymar", "fold trims whitespace")


def test_prefix_ranks_before_substring():
    idx = PlayerIndex(SAMPLE)
    res = idx.search("mess", limit=10)
    # "Messias" and "Messi" both prefix-match; the interior-substring case is none here.
    check("Lionel Messi" in res, "prefix search finds 'Lionel Messi'")
    check("Messias" in res, "prefix search finds 'Messias'")
    # Prefix match "Messias" (starts with mess) must rank above "Lionel Messi"
    # (interior match) — shorter prefix hit first.
    check(
        res.index("Messias") < res.index("Lionel Messi"),
        "prefix hit ranks above interior-substring hit",
    )


def test_accent_insensitive_search():
    idx = PlayerIndex(SAMPLE)
    check("Mesut Özil" in idx.search("ozil", 5), "search 'ozil' matches 'Mesut Özil'")
    check("Kylian Mbappé" in idx.search("mbappe", 5), "search 'mbappe' matches 'Mbappé'")


def test_empty_query_returns_nothing():
    idx = PlayerIndex(SAMPLE)
    check(idx.search("") == [], "empty query returns [] (never dumps the whole list)")
    check(idx.search("   ") == [], "whitespace query returns []")


def test_no_match_returns_empty():
    idx = PlayerIndex(SAMPLE)
    check(idx.search("zzznotaplayer") == [], "no-match query returns []")


def test_limit_is_respected():
    names = [f"Player{i}" for i in range(100)]
    idx = PlayerIndex(names)
    res = idx.search("player", limit=7)
    check(len(res) == 7, f"limit=7 returns 7 (got {len(res)})")


def test_full_scan_does_not_drop_top_ranked_late_name():
    # Regression for the early-exit bug the reviewer caught. The old heuristic broke out
    # of the scan once it had (limit*4) prefix hits AND (limit) substring hits in FILE
    # order, then sorted — so a SHORT, top-ranked-by-(len,name) prefix match appearing
    # LATE in file order was never scanned and silently dropped from the top-N.
    #
    # Reproduce that exact shape for limit=20 (old break: prefix>=80 AND contains>=20):
    #   - 80 long prefix matches ("Query LongnameNNN") early in file order,
    #   - 25 substring matches ("Zzz Query NN" — query appears interior) to arm the break,
    #   - then the short top-ranked prefix match ("Query A") LAST.
    long_prefix = sorted(f"Query Longsurname{i:03d}" for i in range(80))
    substrings = sorted(f"Zzz Query surname{i:02d}" for i in range(25))
    short_late = "Query A"  # shortest prefix match -> must rank #1
    names = long_prefix + substrings + [short_late]
    idx = PlayerIndex(names)
    res = idx.search("query", limit=20)
    check(short_late in res, "short top-ranked prefix match late in file order is NOT dropped")
    check(res[0] == short_late, "shortest prefix match ranks first despite late file position")
    # And a prefix match must always rank above an interior-substring match.
    check(
        all(not r.startswith("Zzz") for r in res),
        "prefix matches fill the top-N ahead of interior-substring matches",
    )


def test_load_player_names_dedupes_and_trims():
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("Messi\n  Messi  \n\nRonaldo\nMessi\n")
        path = Path(f.name)
    try:
        names = load_player_names(path)
        check(names == ["Messi", "Ronaldo"], f"loader dedupes+trims (got {names})")
    finally:
        os.unlink(path)


def test_load_missing_file_returns_empty_not_raise():
    names = load_player_names(Path("/nonexistent/players/does_not_exist.txt"))
    check(names == [], "missing dataset file returns [] (never raises)")


def test_index_len():
    idx = PlayerIndex(SAMPLE)
    check(len(idx) == len(SAMPLE), "index length matches input")


def main() -> None:
    tests = [
        test_fold_casefold_and_accents,
        test_prefix_ranks_before_substring,
        test_accent_insensitive_search,
        test_empty_query_returns_nothing,
        test_no_match_returns_empty,
        test_limit_is_respected,
        test_load_player_names_dedupes_and_trims,
        test_load_missing_file_returns_empty_not_raise,
        test_index_len,
    ]
    for t in tests:
        print(f"- {t.__name__}")
        t()
    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        for f in _FAILURES:
            print(f"  x {f}")
        sys.exit(1)
    print("OK: player loader + matcher (fold / prefix-rank / limit / graceful-missing)")


if __name__ == "__main__":
    main()

"""Run every test module in tests/ (plain-script convention, no pytest).

    poetry run python tests/run_all.py

Exits non-zero if any module fails, so it doubles as the CI quality gate.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TESTS = [
    "test_models.py",
    "test_players.py",
    "test_cardhobby_provider.py",
    "test_ebay_provider.py",
    "test_ebay_api.py",
    "test_search.py",
]


def main() -> int:
    here = Path(__file__).parent
    failed: list[str] = []
    for name in TESTS:
        print(f"\n{'=' * 60}\nRUN {name}\n{'=' * 60}")
        proc = subprocess.run([sys.executable, str(here / name)])
        if proc.returncode != 0:
            failed.append(name)
    print(f"\n{'#' * 60}")
    if failed:
        print(f"FAILED modules: {', '.join(failed)}")
        return 1
    print(f"ALL {len(TESTS)} TEST MODULES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

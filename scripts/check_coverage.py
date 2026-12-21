"""Enforce the coverage thresholds from SPEC section 8.

Usage: python scripts/check_coverage.py coverage.json
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

PACKAGE = "custom_components/waveshare_eth_relay/"
STRICT_MODULES = ["protocol.py", "guard.py", "interlock.py", "watchdog.py", "mode_writes.py"]
STRICT_MIN = 95.0
TOTAL_MIN = 85.0


def main(path: str) -> int:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    files = {name.replace("\\", "/"): info for name, info in data["files"].items()}
    failed = False
    for module in STRICT_MODULES:
        info = files.get(PACKAGE + module)
        if info is None:
            print(f"{module}: not present yet (skipped)")
            continue
        pct = info["summary"]["percent_covered"]
        ok = pct >= STRICT_MIN
        failed |= not ok
        print(f"{module}: {pct:.1f}% (min {STRICT_MIN}%) {'OK' if ok else 'FAIL'}")
    total = data["totals"]["percent_covered"]
    ok = total >= TOTAL_MIN
    failed |= not ok
    print(f"total: {total:.1f}% (min {TOTAL_MIN}%) {'OK' if ok else 'FAIL'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

#!/usr/bin/env python
"""Write down who is on each taxi squad right now (halfmen/taxilog.py).

Runs daily beside the ADP refresh. If Sleeper is down or its answer looks wrong,
nothing is written and it exits 1:
    python scripts/snapshot_taxi.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from halfmen import taxilog  # noqa: E402


def main() -> int:
    try:
        print("Taxi squads recorded: " + taxilog.record())
    except Exception as exc:
        print("::warning::Taxi squads not recorded today: %s: %s" % (type(exc).__name__, exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

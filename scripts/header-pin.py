"""Write the one-activity header pin (tests/header_pin.py, tests/test_header_single_pin.py).

The pin is what "unchanged" means for a lone island: regenerating it needs the orchestrator's sign-off.

    uv run --frozen python scripts/header-pin.py --out <file>   # write the digests somewhere to compare
    uv run --frozen python scripts/header-pin.py --write        # overwrite tests/fixtures/header/single-pin.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.header_pin import PIN_PATH, static_pins, trace_pins  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", type=Path, help="write the digests to this file")
    target.add_argument("--write", action="store_true", help="overwrite the pinned digests")
    args = parser.parse_args(argv)
    pin = {"static": static_pins(), "trace": asyncio.run(trace_pins())}
    path = PIN_PATH if args.write else args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pin, indent=1, sort_keys=True) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

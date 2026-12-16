"""Write the one-activity header pin (tests/header_pin.py, tests/test_header_single_pin.py).

The pin is what "unchanged" means for a lone island: regenerating it needs the orchestrator's sign-off.

    uv run --frozen python scripts/header-pin.py --out <file>   # write the digests somewhere to compare
    uv run --frozen python scripts/header-pin.py --write        # overwrite tests/fixtures/header/single-pin.json

    uv run --frozen python scripts/header-pin.py --bottom --out <file>   # the bottom-position pin, plus <file>.png
    uv run --frozen python scripts/header-pin.py --bottom --write        # write tests/fixtures/header/bottom-pin.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.header_pin import BOTTOM_PIN_PATH, PIN_PATH, STATIC_TIMES, bottom_frame, bottom_pins, static_pins, trace_pins  # noqa: E402


def write_bottom(out: Path | None, write: bool) -> int:
    path = BOTTOM_PIN_PATH if write else out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"static": bottom_pins()}, indent=1, sort_keys=True) + "\n")
    print(path)
    if not write:  # a picture to look at before anyone signs the pin off
        png = path.with_suffix(".png")
        bottom_frame("text", STATIC_TIMES[0]).save(png)
        print(png)
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", type=Path, help="write the digests to this file")
    target.add_argument("--write", action="store_true", help="overwrite the pinned digests")
    parser.add_argument("--bottom", action="store_true", help="pin the bottom-position header instead")
    args = parser.parse_args(argv)
    if args.bottom:
        return write_bottom(args.out, args.write)
    pin = {"static": static_pins(), "trace": asyncio.run(trace_pins())}
    path = PIN_PATH if args.write else args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pin, indent=1, sort_keys=True) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

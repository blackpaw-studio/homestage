"""Write the one-activity header pin (tests/header_pin.py, tests/test_header_single_pin.py).

The pin is what "unchanged" means for a lone island: regenerating it needs the orchestrator's sign-off.

    uv run --frozen python scripts/header-pin.py --out <file>   # write the digests somewhere to compare
    uv run --frozen python scripts/header-pin.py --write        # overwrite tests/fixtures/header/single-pin.json
    uv run --frozen python scripts/header-pin.py --trace-only --write   # only the motion sequences, when the motion curve
                                                                        # changed: refuses if a rest frame did

    uv run --frozen python scripts/header-pin.py --bottom --out <file>   # the bottom-position pin, plus <file>.png
    uv run --frozen python scripts/header-pin.py --bottom --write        # write tests/fixtures/header/bottom-pin.json

    uv run --frozen python scripts/header-pin.py --now-playing --out <file>   # the Now Playing island pin, plus pngs
    uv run --frozen python scripts/header-pin.py --now-playing --write        # write tests/fixtures/header/np-island-pin.json

    uv run --frozen python scripts/header-pin.py --calendar --out <file>   # the calendar chip pin, plus pngs
    uv run --frozen python scripts/header-pin.py --calendar --write        # write tests/fixtures/header/calendar-pin.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.header_pin import (  # noqa: E402
    BOTTOM_PIN_PATH, CALENDAR_KINDS, CALENDAR_PIN_PATH, CALENDAR_STATES, NP_PIN_PATH, calendar_frame, calendar_key, calendar_pins, NP_STATES, NP_TINT, NP_TINTED, PIN_PATH, STATIC_TIMES, bottom_frame, bottom_pins, np_frame, np_pins,
    static_pins, trace_pins,
)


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


def write_now_playing(out: Path | None, write: bool) -> int:
    path = NP_PIN_PATH if write else out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"static": np_pins()}, indent=1, sort_keys=True) + "\n")
    print(path)
    if not write:  # pictures to look at before anyone signs the pin off
        for state in NP_STATES:
            png = path.with_name(f"{path.stem}-{state}.png")
            np_frame(state).save(png)
            print(png)
        png = path.with_name(f"{path.stem}-{NP_TINTED}.png")
        np_frame(tint=NP_TINT).save(png)
        print(png)
    return 0


def write_calendar(out: Path | None, write: bool) -> int:
    path = CALENDAR_PIN_PATH if write else out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"static": calendar_pins()}, indent=1, sort_keys=True) + "\n")
    print(path)
    if not write:  # pictures to look at before anyone signs the pin off
        for kind in CALENDAR_KINDS:
            for state in CALENDAR_STATES:
                png = path.with_name(f"{path.stem}-{kind}-{state}.png")
                calendar_frame(state, kind).save(png)
                print(png)
    return 0


def write_trace_only(out: Path | None, write: bool) -> int:
    """Re-pin only the motion sequences. The static frames must be unchanged, and so must the first and last frame of
    every sequence (the rest frames before and after the motion): only the frames in between may move."""
    old = json.loads(PIN_PATH.read_text())
    if static_pins() != old["static"]:
        print("the static pins changed: this is not a motion-only change", file=sys.stderr)
        return 1
    trace = asyncio.run(trace_pins())
    moved = [key for key, seq in trace.items() if (seq[0], seq[-1]) != (old["trace"][key][0], old["trace"][key][-1])]
    if set(trace) != set(old["trace"]) or moved:
        print(f"a rest frame changed in: {moved or 'the set of sequences'}", file=sys.stderr)
        return 1
    path = PIN_PATH if write else out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"static": old["static"], "trace": trace}, indent=1, sort_keys=True) + "\n")
    print(path)
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", type=Path, help="write the digests to this file")
    target.add_argument("--write", action="store_true", help="overwrite the pinned digests")
    parser.add_argument("--bottom", action="store_true", help="pin the bottom-position header instead")
    parser.add_argument("--trace-only", action="store_true", help="re-pin only the motion sequences (rest frames must match)")
    parser.add_argument("--now-playing", action="store_true", help="pin the Now Playing island instead")
    parser.add_argument("--calendar", action="store_true", help="pin the calendar chip instead")
    args = parser.parse_args(argv)
    if args.calendar:
        return write_calendar(args.out, args.write)
    if args.now_playing:
        return write_now_playing(args.out, args.write)
    if args.bottom:
        return write_bottom(args.out, args.write)
    if args.trace_only:
        return write_trace_only(args.out, args.write)
    pin = {"static": static_pins(), "trace": asyncio.run(trace_pins())}
    path = PIN_PATH if args.write else args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pin, indent=1, sort_keys=True) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

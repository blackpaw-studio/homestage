"""The e2e fake backend (tests/e2e_server.py), re-addressed for README screenshots.

Differences from the e2e server, applied to its source at start-up so the two cannot drift:
  * every device address (192.168.1.x except the .10 host, which the config requires to be private
    and which no screenshot shows) becomes 198.51.100.x (RFC 5737 documentation space), so no
    private LAN address shows up in a public image;
  * a washer with a start and finish time, a cycle and a program joins the canned Home Assistant entities,
    for the progress-layout card source.

Takes the same arguments as `python -m tests.e2e_server`. Used by web/playwright.shots.config.ts.
"""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "tests" / "e2e_server.py"
ENTITIES_HEAD = "ENTITIES = (\n"
WASHER = (  # started 11:41 AM, done 12:23 PM on the server's frozen clock (2026-12-06 12:00 -05:00)
    '    Entity("sensor.washer_start", "Washer start", "2026-12-06T16:41:00+00:00"),\n'
    '    Entity("sensor.washer_finish", "Washer finish", "2026-12-06T17:23:00+00:00"),\n'
    '    Entity("sensor.washer_cycle", "Washer cycle", "Rinse"),\n'
    '    Entity("sensor.washer_program", "Washer program", "Cottons Eco"),\n'
)


def patched_source() -> str:
    text = re.sub(r"192\.168\.1\.(?!10\b)", "198.51.100.", SOURCE.read_text())
    if ENTITIES_HEAD not in text:
        raise SystemExit("tests/e2e_server.py no longer has an ENTITIES tuple; update this script")
    return text.replace(ENTITIES_HEAD, ENTITIES_HEAD + WASHER, 1)


def main() -> None:
    sys.path.insert(0, str(ROOT))
    module = types.ModuleType("readme_e2e_server")
    module.__file__ = str(SOURCE)
    sys.modules[module.__name__] = module
    exec(compile(patched_source(), str(SOURCE), "exec"), module.__dict__)  # noqa: S102 - our own repo file
    module.main()


if __name__ == "__main__":
    main()

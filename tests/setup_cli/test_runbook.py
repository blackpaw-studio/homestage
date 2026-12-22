"""INSTALL_AGENT.md is followed literally by a coding agent: its commands must be ones the CLI accepts.

Commands are read from code blocks and inline code; a `<placeholder>` is replaced by a sample value, so
a new placeholder needs an entry in SAMPLES.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from director.setup_cli.cli import parse

RUNBOOK = Path(__file__).resolve().parents[2] / "INSTALL_AGENT.md"
SAMPLES = {
    "bind-ip": "192.168.1.10",
    "homeview-ip": "192.168.1.50",
    "lat": "51.5",
    "lon": "-0.12",
    "tz": "Europe/London",
    "ha-url": "http://192.168.1.20:8123",
    "receiver-id": "AA:BB:CC:DD:EE:FF",
    "pin": "1234",
    "entity": "calendar.family",
}
EVERY_STEP = {
    "interfaces", "init", "ha check", "receivers scan", "pair start", "pair finish",
    "calendars list", "calendars set", "doctor", "service install",
}
CONTAINER_CONFIG = "/config/director.yaml"

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", re.DOTALL | re.MULTILINE)
_INLINE = re.compile(r"`([^`]+)`")
# The arguments end where the shell (or the quoting around an ssh command) takes over.
_SETUP = re.compile(r"(?<![\w./$-])setup[ \t]+([^'\"`;|&#\n]+)")
_PLACEHOLDER = re.compile(r"<([a-z-]+)>")


def _code_lines(markdown: str) -> list[str]:
    text = _COMMENT.sub("", markdown)
    blocks = _FENCE.findall(text)
    spans = _INLINE.findall(_FENCE.sub("", text))
    return [line for code in (*blocks, *spans) for line in code.replace("\\\n", " ").split("\n")]


def _commands() -> list[tuple[str, list[str]]]:
    """(the whole line, the arguments after `setup`) for each command in the runbook."""
    found = []
    for line in _code_lines(RUNBOOK.read_text()):
        for match in _SETUP.finditer(line):
            args = _PLACEHOLDER.sub(lambda m: SAMPLES[m[1]], match[1])
            found.append((line, shlex.split(args)))
    return found


def test_every_setup_command_parses():
    refused = []
    for line, argv in _commands():
        try:
            parse(argv)
        except SystemExit as exc:  # --help
            assert exc.code == 0, line
        except Exception as exc:
            refused.append(f"{line.strip()} -> {exc}")

    assert not refused, "\n".join(refused)


def test_every_install_step_has_a_command():
    """Also guards the extraction: a parse test over no commands would pass."""
    seen = {" ".join(argv[:2]) for _, argv in _commands()} | {argv[0] for _, argv in _commands()}

    assert EVERY_STEP - seen == set()


@pytest.mark.parametrize("line, argv", [c for c in _commands() if "compose exec" in c[0]])
def test_commands_in_the_container_name_its_config(line, argv):
    """The default --config is relative to /app there, where no config exists."""
    assert parse(argv).config == CONTAINER_CONFIG, line

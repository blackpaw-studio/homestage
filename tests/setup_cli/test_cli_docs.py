"""reference/setup-cli.md documents the whole `setup` CLI: each subcommand has a `## ` section headed by
its command, and names its own flags and arguments there. The flags every subcommand takes are documented
once, anywhere on the page."""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from director.setup_cli.cli import build_parser

PAGE = Path(__file__).resolve().parents[2] / "site/src/content/docs/reference/setup-cli.md"
COMMON = {"--json", "--config", "--env-file"}


def _subcommands(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
                 ) -> Iterator[tuple[str, argparse.ArgumentParser]]:
    groups = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not groups:
        yield " ".join(path), parser
        return
    for name, child in groups[0].choices.items():
        yield from _subcommands(child, (*path, name))


def _arguments(parser: argparse.ArgumentParser) -> set[str]:
    """Long flags and positional names, without --help."""
    return {
        name
        for action in parser._actions if not isinstance(action, argparse._HelpAction)
        for name in (action.option_strings or [action.metavar or action.dest])
    }


def _sections() -> dict[str, str]:
    """`## `setup x y`` heading -> the text up to the next `## ` heading."""
    parts = re.split(r"^## (.*)$", PAGE.read_text(), flags=re.MULTILINE)
    return {heading.strip().strip("`"): body for heading, body in zip(parts[1::2], parts[2::2])}


def _names(text: str, name: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


@pytest.mark.parametrize("command, parser", list(_subcommands(build_parser())), ids=lambda v: str(v)[:30])
def test_subcommand_and_its_arguments_are_documented(command: str, parser: argparse.ArgumentParser) -> None:
    section = _sections().get(f"setup {command}")

    assert section is not None, f"no `## `setup {command}`` section"
    missing = sorted(name for name in _arguments(parser) - COMMON if not _names(section, name))
    assert not missing, f"setup {command}: undocumented {missing}"


def test_common_flags_are_documented() -> None:
    page = PAGE.read_text()

    assert not [flag for flag in COMMON if not _names(page, flag)]

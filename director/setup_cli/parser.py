"""How command modules declare their subcommands.

A command with actions (`ha check`): `group = add_group(subparsers, NAME, help)`, then
`add_command(group, "check", help)`; `args.action` names the one chosen. A command without (`doctor`):
`add_command(subparsers, NAME, help)`. Both return a parser that already takes --json, --config and
--env-file, so add only the command's own flags. Never add a flag that takes a secret.
"""

from __future__ import annotations

import argparse
import re
from typing import Any, NoReturn

PROG = "director setup"
DEFAULT_CONFIG = "config/director.yaml"
DEFAULT_ENV_FILE = ".env"
# argparse quotes the offending value in these; it may be a token passed where no flag takes one.
_ECHOED = re.compile(r"(invalid choice|invalid \w+ value|ignored explicit argument):? .*?(?= \(choose from|$)",
                     re.DOTALL)


class UsageError(Exception):
    def __init__(self, message: str, prog: str) -> None:
        super().__init__(message)
        self.message, self.prog = message, prog


class SetupParser(argparse.ArgumentParser):
    """Raises instead of printing and exiting, so bad arguments keep the JSON contract."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **{"allow_abbrev": False, **kwargs})

    def error(self, message: str) -> NoReturn:
        raise UsageError(_ECHOED.sub(r"\1", message), self.prog)


def _common_flags() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    common.add_argument("--config", default=DEFAULT_CONFIG, help="director config (default %(default)s)")
    common.add_argument("--env-file", default=DEFAULT_ENV_FILE,
                        help="secrets file (default %(default)s, may be absent); existing variables win")
    return common


def add_command(subparsers: Any, name: str, help: str) -> argparse.ArgumentParser:
    return subparsers.add_parser(name, help=help, description=help, parents=[_common_flags()])


def add_group(subparsers: Any, name: str, help: str) -> Any:
    group = subparsers.add_parser(name, help=help, description=help)
    return group.add_subparsers(dest="action", required=True, metavar="ACTION")

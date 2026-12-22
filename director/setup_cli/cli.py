"""Parse `setup` arguments, run one command, emit its result.

`main(argv)` is the process entry point; `run_cli` is the same inside a running loop. Both take an injected
`Deps` (whose owner closes it); without one the real boundaries are built and closed here.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from collections.abc import Iterator, Sequence
from dataclasses import replace
from typing import TextIO

from director.config import ConfigError
from director.setup_cli.commands import calendars, doctor, ha, init, interfaces, pair, receivers, service
from director.setup_cli.deps import Deps, default_deps
from director.setup_cli.emit import MaskedStream, Masker, emit, secret_values
from director.setup_cli.env_file import EnvFileError, merge_env, read_env_file
from director.setup_cli.parser import DEFAULT_CONFIG, DEFAULT_ENV_FILE, PROG, SetupParser, UsageError
from director.setup_cli.result import EXIT_BUG, EXIT_USER, Result, SetupError

COMMANDS = {module.NAME: module for module in
            (init, interfaces, ha, receivers, pair, calendars, doctor, service)}


def build_parser() -> argparse.ArgumentParser:
    parser = SetupParser(prog=PROG, description="Install steps for HomeStage, made for a coding agent.")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="STEP")
    for module in COMMANDS.values():
        module.register(subparsers)
    return parser


def parse(argv: Sequence[str]) -> argparse.Namespace:
    """The arguments after `setup`. Raises UsageError; --help prints and raises SystemExit."""
    args, unknown = build_parser().parse_known_args(list(argv))
    if unknown:
        # Names only: the value beside an unknown flag may be a token someone tried to pass.
        flags = " ".join(arg.split("=", 1)[0] for arg in unknown if arg.startswith("-")) or "extra values"
        raise UsageError(f"unrecognized arguments: {flags}", f"{PROG} {_step(args).replace('.', ' ')}")
    return args


def _step(args: argparse.Namespace) -> str:
    return ".".join(filter(None, (args.command, getattr(args, "action", None))))


def _usage_result(exc: UsageError) -> tuple[str, Result]:
    command = exc.prog.removeprefix(PROG).split()
    fix = f"run `python -m director {' '.join(['setup', *command])} --help` and correct the arguments"
    return ".".join(command) or "setup", Result.failure(EXIT_USER, "bad_arguments", exc.message, fix)


@contextlib.contextmanager
def _guarded(err: TextIO) -> Iterator[None]:
    """While a command runs, stdout, stderr and logging all go to the masked `err`: stdout is for the result."""
    root = logging.getLogger()
    handlers, level = root.handlers, root.level
    handler = logging.StreamHandler(err)
    handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    root.handlers = [handler]
    root.setLevel(logging.WARNING)  # pyatv's DEBUG and INFO can include pairing material
    try:
        with contextlib.redirect_stdout(err), contextlib.redirect_stderr(err):
            yield
    finally:
        root.handlers = handlers
        root.setLevel(level)


async def _result(args: argparse.Namespace, deps: Deps) -> Result:
    try:
        result = await COMMANDS[args.command].run(args, deps)
        json.dumps(result.payload(_step(args)))  # data that cannot be written out is a bug like any other
        return result
    except SetupError as exc:
        return exc.result()
    except ConfigError as exc:
        return Result.failure(EXIT_USER, "invalid_config", str(exc),
                              f"correct what the message names (config: {args.config}) and run the step again")
    except Exception as exc:  # the type only: a message or traceback may quote a credential
        return Result.failure(EXIT_BUG, "internal_error", f"unexpected {type(exc).__name__}")


async def _dispatch(args: argparse.Namespace, deps: Deps, out: TextIO, err: TextIO) -> int:
    try:
        file_values = read_env_file(args.env_file)
    except EnvFileError as exc:
        file_values = {}
        result = Result.failure(EXIT_USER, "invalid_env_file", str(exc), f"correct {args.env_file} and retry")
    else:
        result = None
    environ = merge_env(file_values, deps.environ)
    masker = Masker(secret_values(environ, file_values, args.config))
    if result is None:
        with _guarded(MaskedStream(err, masker)):
            result = await _result(args, replace(deps, environ=environ))
    emit(result, _step(args), as_json=args.json, masker=masker, out=out, err=err)
    return result.exit_code


def _report_usage(exc: UsageError, argv: Sequence[str], environ: dict[str, str], out: TextIO,
                  err: TextIO) -> int:
    try:
        file_values = read_env_file(DEFAULT_ENV_FILE)
    except EnvFileError:
        file_values = {}
    masker = Masker(secret_values(merge_env(file_values, environ), file_values, DEFAULT_CONFIG))
    step, result = _usage_result(exc)
    emit(result, step, as_json="--json" in argv, masker=masker, out=out, err=err)
    return result.exit_code


async def run_cli(argv: Sequence[str], deps: Deps | None = None, *, stdout: TextIO | None = None,
                  stderr: TextIO | None = None) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        args = parse(argv)
    except UsageError as exc:
        return _report_usage(exc, argv, dict(os.environ if deps is None else deps.environ), out, err)
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    if deps is not None:
        return await _dispatch(args, deps, out, err)
    owned = default_deps(os.environ)
    try:
        return await _dispatch(args, owned, out, err)
    finally:
        await owned.ws_connect.close()
        await owned.http.close()


async def _stoppable(argv: Sequence[str], deps: Deps | None) -> int:
    """`run_cli`, cancelled by SIGTERM as asyncio already does for Ctrl-C, so a step's cleanup runs."""
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    return await run_cli(argv, deps)


def main(argv: Sequence[str], deps: Deps | None = None) -> int:
    try:
        return asyncio.run(_stoppable(argv, deps))
    except asyncio.CancelledError:  # only SIGTERM gets here: Ctrl-C leaves as KeyboardInterrupt
        return 128 + signal.SIGTERM

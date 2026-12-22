"""`python -m director setup <step>`: non-interactive, idempotent install steps for a coding agent.

Module map (the shared interface every step builds on):

- `cli`      parser, dispatch and the exit-code contract (`run_cli`, `parse`, `build_parser`)
- `parser`   how a command module declares its subcommands (`add_command`, `add_group`)
- `result`   what a command returns (`Result`) or raises (`UserError`, `UnreachableError`)
- `deps`     the injected boundaries (`Deps`); commands reach the outside world through nothing else
- `env_file` `.env` as data: read, merge under the environment, add missing keys
- `emit`     serialises a `Result` and masks secrets
- `commands` one module per command: `NAME`, `register(subparsers)`, `async run(args, deps) -> Result`

A step fills in its command module; `cli` needs no change.
"""

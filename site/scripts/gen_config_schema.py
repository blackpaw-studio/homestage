"""Render the director's config models as a Markdown field table for the docs site.

Run from the repo root (the `gen` npm script does): `python site/scripts/gen_config_schema.py --out <file>`.
`render_table` is pure and takes the model, so tests inject their own.
"""

from __future__ import annotations

import argparse
import types
import typing
from collections.abc import Iterator, Sequence
from pathlib import Path

from pydantic import BaseModel
from pydantic.fields import FieldInfo

HEADER = ("Name", "Type", "Default", "Description")
REQUIRED = "*required*"


def _escape(cell: str) -> str:
    """One table cell: no raw pipes, no line breaks."""
    return " ".join(cell.split()).replace("|", "\\|")


def _is_union(origin: object) -> bool:
    return origin is typing.Union or origin is types.UnionType


def _type_name(annotation: object) -> str:
    """A readable type: `int`, `Literal['a', 'b'] | None`, `dict[str, str]`."""
    if annotation is type(None):
        return "None"
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is None:
        return getattr(annotation, "__name__", str(annotation))
    if _is_union(origin):
        return " | ".join(_type_name(a) for a in args)
    if origin is typing.Literal:
        return f"Literal[{', '.join(repr(a) for a in args)}]"
    if origin is typing.Annotated:
        return _type_name(args[0])
    base = getattr(origin, "__name__", str(origin))
    if args == () or args == ((),):
        return base
    if base == "tuple" and len(args) == 2 and args[1] is Ellipsis:
        return f"tuple[{_type_name(args[0])}, ...]"
    return f"{base}[{', '.join(_type_name(a) for a in args)}]"


def _nested_models(annotation: object) -> list[type[BaseModel]]:
    """Models reachable directly through the annotation (so `Inner | None` yields Inner)."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [m for arg in typing.get_args(annotation) for m in _nested_models(arg)]


def _default(field: FieldInfo) -> str:
    if field.is_required():
        return REQUIRED
    try:
        value = field.get_default(call_default_factory=True)
    except TypeError:  # a factory that needs validated data: say so rather than guess
        return "`factory`"
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return f"`{value!r}`"


def _walk(model: type[BaseModel], prefix: str, seen: frozenset[type]) -> Iterator[tuple[str, FieldInfo]]:
    for name, field in model.model_fields.items():
        yield f"{prefix}{name}", field
        for nested in _nested_models(field.annotation):
            if nested not in seen:
                yield from _walk(nested, f"{prefix}{name}.", seen | {nested})


def render_table(model: type[BaseModel]) -> str:
    """Every field of `model`, nested models expanded under dotted names, as a Markdown table.

    A field with no description still gets a row, with an empty description cell.
    """
    lines = [
        "| " + " | ".join(HEADER) + " |",
        "| " + " | ".join("---" for _ in HEADER) + " |",
    ]
    for name, field in _walk(model, "", frozenset({model})):
        cells = (
            f"`{name}`",
            f"`{_escape(_type_name(field.annotation))}`",
            _escape(_default(field)),
            _escape(field.description or ""),
        )
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="Markdown file to write")
    args = parser.parse_args(argv)

    from director.config import Config

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_table(Config), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The docs site's config-schema table generator (site/scripts/gen_config_schema.py).

`site/` shadows the stdlib `site` module, so the script is loaded by path, never imported as a package.
"""

import importlib.util
from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

from director.config import Config

SCRIPT = Path(__file__).resolve().parent.parent / "site" / "scripts" / "gen_config_schema.py"


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("gen_config_schema", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Inner(BaseModel):
    port: int = Field(default=80, description="Listen port.")
    undocumented: str = "x"


class Fixture(BaseModel):
    model_config = ConfigDict(use_attribute_docstrings=True)

    name: str
    """The required name."""
    inner: Inner | None = None
    """The nested block."""
    mode: Literal["a", "b"] | None = None
    """Pick `a` or `b`."""
    tags: dict[str, str] = Field(default_factory=dict, description="Free-form tags.")
    bare: int = 3


def rows(table: str) -> list[list[str]]:
    """Body rows as cells, splitting on unescaped pipes only."""
    out = []
    for line in table.splitlines()[2:]:
        cells = [c.strip() for c in line.strip().strip("|").replace("\\|", "\0").split("|")]
        out.append([c.replace("\0", "|") for c in cells])
    return out


def test_every_field_appears_including_nested_and_undescribed(gen):
    names = [r[0] for r in rows(gen.render_table(Fixture))]

    assert names == ["`name`", "`inner`", "`inner.port`", "`inner.undocumented`", "`mode`", "`tags`", "`bare`"]


def test_descriptions_appear_and_missing_ones_stay_blank(gen):
    by_name = {r[0]: r for r in rows(gen.render_table(Fixture))}

    assert by_name["`name`"][3] == "The required name."
    assert by_name["`inner.port`"][3] == "Listen port."
    assert by_name["`bare`"][3] == ""


def test_pipes_in_types_are_escaped_so_every_row_has_four_cells(gen):
    table = gen.render_table(Fixture)

    assert all(len(r) == 4 for r in rows(table))
    mode = next(r for r in rows(table) if r[0] == "`mode`")
    assert "|" in mode[1]  # the union survived escaping


def test_defaults_required_and_factory(gen):
    by_name = {r[0]: r for r in rows(gen.render_table(Fixture))}

    assert by_name["`name`"][2] == "*required*"
    assert by_name["`bare`"][2] == "`3`"
    assert by_name["`tags`"][2] == "`{}`"
    assert by_name["`inner`"][2] == "`None`"


def test_real_config_lists_every_top_level_field(gen):
    names = {r[0].strip("`") for r in rows(gen.render_table(Config))}

    assert set(Config.model_fields) <= names
    assert "device.airplay_service.port" in names


def test_cli_writes_the_table(gen, tmp_path):
    out = tmp_path / "nested" / "schema.md"

    assert gen.main(["--out", str(out)]) == 0

    assert "`hls.bind_ip`" in out.read_text()

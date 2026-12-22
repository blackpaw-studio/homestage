"""scripts/release-notes.sh: the GitHub Release body is the tag's CHANGELOG.md section."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release-notes.sh"

CHANGELOG = """# Changelog

## [Unreleased]

- not yet

## [0.2.0] - 2027-01-02

### Added

- a thing

## [0.2.0-alpha.1] - 2027-01-01

- early thing

## [0.1.0] - 2026-12-09
"""


def notes(tmp_path: Path, tag: str) -> subprocess.CompletedProcess[str]:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG)
    return subprocess.run(["bash", str(SCRIPT), tag, str(changelog)], capture_output=True, text=True)


@pytest.mark.parametrize(("tag", "body"), [
    ("v0.2.0", "### Added\n\n- a thing"),
    ("v0.2.0-alpha.1", "- early thing"),
])
def test_prints_only_the_tags_section(tmp_path: Path, tag: str, body: str) -> None:
    result = notes(tmp_path, tag)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == body


@pytest.mark.parametrize("tag", ["v0.3.0", "v0.1.0", "v0.2", "v0.2.x", "0.2.0"])
def test_fails_without_a_section_or_a_release_tag(tmp_path: Path, tag: str) -> None:
    result = notes(tmp_path, tag)
    assert result.returncode != 0
    assert result.stdout == ""
